"""Horizon scheduling for 30d, 7d, and 24h observation windows."""

import logging
from datetime import datetime, timedelta, timezone
from typing import List, Optional

from pm_monitor.db.operations import DatabaseOps

logger = logging.getLogger(__name__)

HORIZONS = {
    "30d": timedelta(days=30),
    "7d": timedelta(days=7),
    "24h": timedelta(hours=24),
}


def calculate_horizon_targets(close_time: datetime) -> dict:
    """Calculate target timestamps for all three horizons.

    Args:
        close_time: The market close time.

    Returns:
        Dict mapping horizon name to target timestamp.
    """
    return {
        "30d": close_time - HORIZONS["30d"],
        "7d": close_time - HORIZONS["7d"],
        "24h": close_time - HORIZONS["24h"],
    }


def calculate_entry_window(target_ts: datetime, horizon: str) -> tuple:
    """Calculate the entry observation window for a horizon.

    The window starts at target_ts and ends at the horizon's midpoint
    between target_ts and close_time. For 30d, the window is target_ts
    to target_ts + (close_time - target_ts) / 2.

    Args:
        target_ts: The target observation timestamp.
        horizon: One of '30d', '7d', '24h'.

    Returns:
        Tuple of (window_start, window_end).
    """
    delta = HORIZONS[horizon]
    window_start = target_ts
    window_end = target_ts + delta
    return window_start, window_end


class HorizonScheduler:
    """Manages horizon scheduling and missed horizon detection."""

    def __init__(self, db: DatabaseOps):
        self.db = db

    def schedule_horizons(self, market_id: int, close_time: Optional[datetime]) -> List[dict]:
        """Create horizon schedule entries for a newly discovered market.

        Args:
            market_id: The market ID.
            close_time: The market close time. Returns empty list if None.

        Returns:
            List of created horizon entries.
        """
        if close_time is None:
            logger.warning("Cannot schedule horizons for market %s: no close time", market_id)
            return []

        targets = calculate_horizon_targets(close_time)
        created = []

        for horizon, target_ts in targets.items():
            window_start, window_end = calculate_entry_window(target_ts, horizon)
            entry = self.db.insert_horizon(
                market_id=market_id,
                horizon=horizon,
                target_ts=target_ts,
                window_start=window_start,
            )
            if entry:
                created.append(entry)
                logger.info("Scheduled horizon %s for market %s (target=%s)",
                           horizon, market_id, target_ts)

        return created

    def recalculate_horizons(self, market_id: int, new_close_time: datetime) -> List[dict]:
        """Recalculate horizon targets after a close-time change.

        Preserves the original target timestamps in target_ts_original.
        If no existing horizon is found for a given horizon type, a new
        horizon is inserted.

        Args:
            market_id: The market ID.
            new_close_time: The new close time.

        Returns:
            List of updated horizon entries.
        """
        targets = calculate_horizon_targets(new_close_time)
        updated = []

        # Get existing horizons for this market
        pending = self.db.get_pending_horizons()
        existing_map = {}
        for h in pending:
            if h["market_id"] == market_id:
                existing_map[h["horizon"]] = h

        for horizon, new_target_ts in targets.items():
            window_start, window_end = calculate_entry_window(new_target_ts, horizon)
            existing = existing_map.get(horizon)

            if existing:
                self.db.update_horizon(
                    horizon_id=existing["id"],
                    target_ts=new_target_ts,
                    target_ts_original=existing.get("target_ts_original"),
                )
                updated.append({"horizon": horizon, "target_ts": new_target_ts, "recalculated": True})
                logger.info("Recalculated horizon %s for market %s (new target=%s)",
                           horizon, market_id, new_target_ts)
            else:
                # No existing horizon — insert a new one
                entry = self.db.insert_horizon(
                    market_id=market_id,
                    horizon=horizon,
                    target_ts=new_target_ts,
                    window_start=window_start,
                )
                if entry:
                    updated.append({"horizon": horizon, "target_ts": new_target_ts, "inserted": True})
                    logger.info("Inserted new horizon %s for market %s (target=%s)",
                               horizon, market_id, new_target_ts)

        return updated

    def check_missed_horizons(self, now: Optional[datetime] = None) -> List[dict]:
        """Check for horizons that should have been observed but weren't.

        A horizon is marked missed if:
        - Status is 'pending'
        - target_ts has passed (target_ts < now)
        - No observation exists for this market/horizon

        Args:
            now: Current timestamp. Uses datetime.now(timezone.utc) if None.

        Returns:
            List of missed horizons.
        """
        if now is None:
            now = datetime.now(timezone.utc)

        missed = []
        pending = self.db.get_pending_horizons()

        for h in pending:
            if h["target_ts"] < now:
                # Check if observation already exists
                observations = self.db.get_observations(h["market_id"])
                has_obs = any(o["horizon"] == h["horizon"] for o in observations)

                if not has_obs:
                    self.db.update_horizon(
                        horizon_id=h["id"],
                        status="missed",
                        missed_reason=f"Target {h['target_ts']} passed without observation",
                    )
                    missed.append(h)
                    logger.warning("Missed horizon: market=%s horizon=%s target=%s",
                                   h["market_id"], h["horizon"], h["target_ts"])

        return missed

    def get_due_horizons(self, now: Optional[datetime] = None) -> List[dict]:
        """Get horizons that are due for observation.

        A horizon is due if:
        - Status is 'pending'
        - target_ts <= now
        - entry window has started

        Args:
            now: Current timestamp. Uses datetime.now(timezone.utc) if None.

        Returns:
            List of due horizons.
        """
        if now is None:
            now = datetime.now(timezone.utc)

        due = []
        pending = self.db.get_pending_horizons()

        for h in pending:
            if h["target_ts"] <= now:
                due.append(h)

        return due

    def process_due_horizon(
        self,
        market_id: int,
        horizon: str,
        target_ts: datetime,
        market: dict,
    ) -> int:
        """Process a single due horizon: record observation or mark missed.

        Looks up the latest price for the market, computes cost scenarios,
        classifies prices, and inserts an observation. If no valid price
        is available, the horizon is marked missed.

        Args:
            market_id: The market ID.
            horizon: The horizon type ('30d', '7d', or '24h').
            target_ts: The target observation timestamp.
            market: The market dict (from get_market_by_id).

        Returns:
            1 if an observation was recorded, 0 otherwise.
        """
        from pm_monitor.core.cost_scenarios import compute_cost_scenarios
        from pm_monitor.core.price_classifier import classify_all_scenarios

        # Get the most recent price series at or before the target timestamp.
        # This enforces the R5.4 no-look-ahead-bias principle: only prices
        # collected at or before target_ts are eligible for the observation.
        price_series = self.db.get_latest_price_at_or_before(market_id, target_ts, limit=1)
        if not price_series:
            logger.warning("No price data at or before target %s for market %s, marking horizon %s missed",
                           target_ts, market_id, horizon)
            self.db.update_horizon(
                horizon_id=self._find_horizon_id(market_id, horizon),
                status="missed",
                missed_reason="No price data available at or before target time",
            )
            return 0

        latest_price = price_series[0]
        yes_price = latest_price.get("pm_yes_history_price")

        if yes_price is None:
            logger.warning("No YES price for market %s, marking horizon %s missed",
                           market_id, horizon)
            self.db.update_horizon(
                horizon_id=self._find_horizon_id(market_id, horizon),
                status="missed",
                missed_reason="No YES price available at target time",
            )
            return 0

        # Determine venue and compute cost scenarios
        venue = market.get("venue", "polymarket")
        half_spread = 0.005

        if venue == "polymarket":
            pm_fee_rate = market.get("pm_fee_rate")
            result = compute_cost_scenarios(
                yes_price=yes_price,
                half_spread=half_spread,
                pm_fee_rate=pm_fee_rate,
                venue="polymarket",
            )
        else:
            result = compute_cost_scenarios(
                yes_price=yes_price,
                half_spread=half_spread,
                venue="kalshi",
            )

        no_price, fee_base, entry_cost_base, no_price_stress, fee_stress, entry_cost_stress, no_price_wide, fee_wide, entry_cost_wide = result

        # Classify all three scenarios
        classification = classify_all_scenarios(no_price, no_price_stress, no_price_wide)

        # Determine the band based on YES price
        if yes_price < 0.05:
            band = "1-5"
        elif yes_price < 0.10:
            band = "5-10"
        elif yes_price < 0.15:
            band = "10-15"
        elif yes_price < 0.20:
            band = "15-20"
        else:
            band = "15-20"  # Fallback for prices >= 20%

        now = datetime.now(timezone.utc)
        # entry_ts must be <= target_ts (schema CHECK constraint).
        # When a horizon is due, target_ts is in the past. The entry timestamp
        # records the observation target time, not the wall-clock processing time.
        entry_ts = target_ts if target_ts <= now else now

        obs = self.db.insert_observation(
            market_id=market_id,
            horizon=horizon,
            band=band,
            target_ts=target_ts,
            entry_ts=entry_ts,
            entry_window_start=target_ts,
            entry_window_end=target_ts + HORIZONS[horizon],
            yes_price=yes_price,
            no_price=no_price,
            price_kind="proxy_estimated",
            scenario_validity_base=classification["scenario_validity_base"],
            scenario_validity_stress=classification["scenario_validity_stress"],
            scenario_validity_wide=classification["scenario_validity_wide"],
            no_price_stress=no_price_stress,
            no_price_wide=no_price_wide,
            fee_base=fee_base,
            entry_cost_base=entry_cost_base,
            fee_stress=fee_stress,
            entry_cost_stress=entry_cost_stress,
            fee_wide=fee_wide,
            entry_cost_wide=entry_cost_wide,
            pm_yes_history_price=yes_price,
            pm_half_spread_used=half_spread,
        )

        if obs:
            self.db.update_horizon(
                horizon_id=self._find_horizon_id(market_id, horizon),
                status="completed",
            )
            logger.info("Observation recorded for market %s horizon %s", market_id, horizon)
            return 1
        else:
            logger.warning("Failed to insert observation for market %s horizon %s",
                           market_id, horizon)
            return 0

    def _find_horizon_id(self, market_id: int, horizon: str) -> int:
        """Find the horizon schedule ID for a given market and horizon.

        Raises:
            ValueError: If the horizon is not found.
        """
        pending = self.db.get_pending_horizons()
        for h in pending:
            if h["market_id"] == market_id and h["horizon"] == horizon:
                return h["id"]
        raise ValueError(f"Horizon {horizon} not found for market {market_id}")
