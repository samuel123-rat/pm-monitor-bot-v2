#!/usr/bin/env python3
"""CLI entry point for the Standalone Prediction-Market Monitoring Bot.

Runs the main monitoring loop: market discovery, price polling, horizon
scheduling, observation recording, close-time detection, resolution
tracking, and alert delivery.

Usage:
    python -m pm_monitor.cli --init-db        # Initialize database schema
    python -m pm_monitor.cli --discover        # Run market discovery only
    python -m pm_monitor.cli --poll            # Run one price poll cycle
    python -m pm_monitor.cli --horizons        # Check and process due horizons
    python -m pm_monitor.cli --resolve         # Check and process unresolved observations
    python -m pm_monitor.cli --alerts          # Process pending alerts
    python -m pm_monitor.cli --all             # Run all stages (default)
    python -m pm_monitor.cli --status          # Show checkpoint/status summary
"""

import argparse
import logging
import signal
import sys
import time
from datetime import datetime, timezone
from typing import Optional

from pm_monitor.config import load_config
from pm_monitor.db import init_schema, verify_schema, DatabaseOps
from pm_monitor.utils.logger import setup_logging, get_logger
from pm_monitor.collectors.polymarket import PolymarketCollector
from pm_monitor.collectors.kalshi import KalshiCollector
from pm_monitor.core.horizon_scheduler import HorizonScheduler
from pm_monitor.core.close_time import detect_close_time_change
from pm_monitor.core.resolution import resolve_observation, check_unresolved_observations
from pm_monitor.alerts.telegram import TelegramSender
from pm_monitor.alerts.worker import AlertWorker

logger = logging.getLogger(__name__)


class MonitorBot:
    """Main monitoring bot orchestrator."""

    def __init__(self, db: DatabaseOps, api_config, telegram_config, bot_config):
        self.db = db
        self.api_config = api_config
        self.telegram_config = telegram_config
        self.bot_config = bot_config

        self.pm_collector = PolymarketCollector(api_config)
        self.kalshi_collector = KalshiCollector(api_config)
        self.scheduler = HorizonScheduler(db)
        self.telegram = TelegramSender(telegram_config)
        self.alert_worker = AlertWorker(db, self.telegram, max_attempts=bot_config.alert_max_attempts)

        self._running = False

    def run_discovery(self) -> int:
        """Discover and register open markets from all venues."""
        count = 0
        for collector in [self.pm_collector, self.kalshi_collector]:
            markets = collector.discover_markets(limit=self.bot_config.discovery_limit)
            for market in markets:
                existing = self.db.get_market_by_pm_id(market["pm_gamma_market_id"]) if \
                    market.get("pm_gamma_market_id") else \
                    self.db.get_market_by_kalshi_ticker(market["kalshi_ticker"]) if \
                    market.get("kalshi_ticker") else None

                if existing:
                    # Check for close-time change
                    new_close = market.get("close_time")
                    if new_close and existing.get("close_time_discovered") and new_close != existing["close_time_discovered"]:
                        detect_close_time_change(self.db, existing["id"], new_close, existing["close_time_discovered"])
                    continue

                result = self.db.insert_market(
                    venue=market["venue"],
                    pm_gamma_market_id=market.get("pm_gamma_market_id"),
                    pm_condition_id=market.get("pm_condition_id"),
                    pm_yes_token_id=market.get("pm_yes_token_id"),
                    pm_no_token_id=market.get("pm_no_token_id"),
                    pm_event_id=market.get("pm_event_id"),
                    kalshi_ticker=market.get("kalshi_ticker"),
                    kalshi_series_ticker=market.get("kalshi_series_ticker"),
                    title=market.get("title"),
                    category=market.get("category"),
                    question=market.get("question"),
                    close_time_discovered=market.get("close_time"),
                    close_time_current=market.get("close_time"),
                    volume=market.get("volume"),
                    volume_status=market.get("volume_status") or "pending_verification",
                    raw_json=market.get("raw_json"),
                )
                if result:
                    # Schedule horizons for the new market
                    self.scheduler.schedule_horizons(
                        market_id=result["id"],
                        close_time=market.get("close_time"),
                    )
                    count += 1

            # Update checkpoint
            self.db.upsert_checkpoint(
                venue=collector.venue,
                task="discovery",
                item_count=count,
            )

        logger.info("Discovery complete: %d new markets registered", count)
        return count

    def run_poll(self) -> int:
        """Poll prices for all open markets and record price series."""
        markets = self.db.get_open_markets()
        polled = 0

        for market in markets:
            market_id = market["id"]
            venue = market["venue"]

            # Select collector
            if venue == "polymarket":
                collector = self.pm_collector
                external_id = market["pm_gamma_market_id"]
            elif venue == "kalshi":
                collector = self.kalshi_collector
                external_id = market["kalshi_ticker"]
            else:
                continue

            if not external_id:
                continue

            try:
                price_data = collector.fetch_prices(external_id)
            except Exception as e:
                logger.error("Price poll failed for market %s: %s", market_id, e)
                continue

            if price_data is None:
                logger.warning("No price data for market %s", market_id)
                continue

            # Insert price series
            self.db.insert_price_series(
                market_id=market_id,
                ts=price_data["ts"],
                fidelity=price_data.get("fidelity", 60),
                pm_yes_history_price=price_data.get("yes_price"),
                no_price_implied=price_data.get("no_price"),
            )
            polled += 1

        logger.info("Price poll complete: %d markets polled", polled)
        self.db.upsert_checkpoint(
            venue="all",
            task="price_poll",
            item_count=polled,
        )
        return polled

    def run_horizons(self) -> int:
        """Process due horizons: record observations or mark missed."""
        due = self.scheduler.get_due_horizons()
        processed = 0

        for horizon in due:
            market_id = horizon["market_id"]
            horizon_type = horizon["horizon"]
            target_ts = horizon["target_ts"]

            market = self.db.get_market_by_id(market_id)
            if market is None:
                continue

            try:
                processed += self.scheduler.process_due_horizon(
                    market_id=market_id,
                    horizon=horizon_type,
                    target_ts=target_ts,
                    market=market,
                )
            except Exception as e:
                logger.error("Horizon processing failed for %s: %s", horizon_type, e)

        logger.info("Horizon processing complete: %d processed", processed)
        return processed

    def run_resolution(self) -> int:
        """Check for unresolved observations and retry resolution."""
        unresolved = check_unresolved_observations(self.db)
        logger.info("Resolution check: %d unresolved observations", len(unresolved))
        return len(unresolved)

    def run_alerts(self) -> int:
        """Process pending alerts via Telegram."""
        sent = self.alert_worker.process_once()
        logger.info("Alert processing complete: %d sent", sent)
        return sent

    def run_all(self) -> None:
        """Run all monitoring stages in sequence."""
        self._running = True
        logger.info("Monitoring bot started (interval: %ds)", self.bot_config.poll_interval)

        while self._running:
            try:
                self.run_discovery()
                self.run_poll()
                self.run_horizons()
                self.run_resolution()
                self.run_alerts()

                if self.bot_config.poll_interval > 0:
                    time.sleep(self.bot_config.poll_interval)
                else:
                    break
            except Exception as e:
                logger.error("Monitoring cycle error: %s", e, exc_info=True)
                if not self.bot_config.poll_interval or self._running:
                    time.sleep(5)

        logger.info("Monitoring bot stopped")

    def stop(self) -> None:
        """Stop the monitoring loop."""
        self._running = False


def cmd_init_db(config, force: bool = False) -> None:
    """Initialize the database schema.

    By default this is safe: if the schema already exists, it is not
    dropped.  Pass ``force=True`` to drop and recreate (destructive).
    """
    logger.info("Initializing database schema...")
    init_schema(config.db, force=force)
    logger.info("Database schema initialization complete")
    result = verify_schema(config.db)
    logger.info(
        "Schema verification: %d tables, %d indexes, %d views",
        result["tables"], result["indexes"], result["views"],
    )


def cmd_status(db: DatabaseOps) -> None:
    """Show checkpoint and status summary."""
    for venue in ["polymarket", "kalshi"]:
        for task in ["discovery", "price_poll"]:
            cp = db.get_checkpoint(venue, task)
            if cp:
                logger.info("Checkpoint: %s/%s → cursor=%s, last_success=%s, count=%s",
                            venue, task, cp.get("cursor_value"),
                            cp.get("last_success_at"), cp.get("item_count"))

    open_markets = db.get_open_markets()
    logger.info("Open markets: %d", len(open_markets))

    pending = db.get_pending_alerts()
    logger.info("Pending alerts: %d", len(pending))

    pending_horizons = db.get_pending_horizons()
    logger.info("Pending horizons: %d", len(pending_horizons))


def main() -> int:
    parser = argparse.ArgumentParser(description="Standalone Prediction-Market Monitoring Bot")
    parser.add_argument("--init-db", action="store_true", help="Initialize database schema (safe by default)")
    parser.add_argument("--force", action="store_true", help="Destructive: drop and recreate schema (use with --init-db)")
    parser.add_argument("--discover", action="store_true", help="Run market discovery only")
    parser.add_argument("--poll", action="store_true", help="Run one price poll cycle")
    parser.add_argument("--horizons", action="store_true", help="Process due horizons")
    parser.add_argument("--resolve", action="store_true", help="Check unresolved observations")
    parser.add_argument("--alerts", action="store_true", help="Process pending alerts")
    parser.add_argument("--all", action="store_true", help="Run all stages (default)")
    parser.add_argument("--status", action="store_true", help="Show status summary")
    parser.add_argument("--log-level", default="INFO", help="Logging level (DEBUG, INFO, WARNING, ERROR)")
    args = parser.parse_args()

    config = load_config()
    setup_logging(args.log_level)

    if args.init_db:
        cmd_init_db(config, force=args.force)
        return 0

    db = DatabaseOps(config.db)

    # Handle individual commands
    if args.status:
        cmd_status(db)
        return 0

    bot = MonitorBot(db, config.api, config.telegram, config)

    # Signal handling for graceful shutdown
    def signal_handler(sig, frame):
        logger.info("Shutdown signal received")
        bot.stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    if args.discover:
        bot.run_discovery()
    elif args.poll:
        bot.run_poll()
    elif args.horizons:
        bot.run_horizons()
    elif args.resolve:
        bot.run_resolution()
    elif args.alerts:
        bot.run_alerts()
    else:
        # Default: run all
        bot.run_all()

    return 0


if __name__ == "__main__":
    sys.exit(main())
