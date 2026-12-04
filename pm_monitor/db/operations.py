"""Database operations for all schema entities.

All SQL uses %s placeholders (psycopg2 convention).
All row access uses RealDictCursor (dict-style access).
"""

import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from pm_monitor.db.connection import db_connection, get_dict_cursor
from pm_monitor.config import DatabaseConfig

logger = logging.getLogger(__name__)


class DatabaseOps:
    """All database CRUD operations for the monitoring bot."""

    def __init__(self, config: Optional[DatabaseConfig] = None):
        self._config = config

    def _get_conn(self):
        return db_connection(self._config)

    # ── MARKETS ─────────────────────────────────────────────────────

    def insert_market(
        self,
        venue: str,
        pm_gamma_market_id: Optional[str] = None,
        pm_condition_id: Optional[str] = None,
        pm_yes_token_id: Optional[str] = None,
        pm_no_token_id: Optional[str] = None,
        pm_event_id: Optional[str] = None,
        kalshi_ticker: Optional[str] = None,
        kalshi_series_ticker: Optional[str] = None,
        title: Optional[str] = None,
        category: Optional[str] = None,
        question: Optional[str] = None,
        close_time_discovered: Optional[datetime] = None,
        close_time_current: Optional[datetime] = None,
        pm_fee_rate: Optional[float] = None,
        kalshi_fee_multiplier: Optional[float] = 1.0,
        volume: Optional[float] = None,
        volume_status: Optional[str] = None,
        raw_json: Optional[Dict] = None,
    ) -> Optional[Dict]:
        """Insert a new market record.

        Returns the inserted row with id, or None on duplicate (partial unique index).
        """
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            try:
                cur.execute("""
                    INSERT INTO markets (
                        venue, pm_gamma_market_id, pm_condition_id,
                        pm_yes_token_id, pm_no_token_id, pm_event_id,
                        kalshi_ticker, kalshi_series_ticker,
                        title, category, question,
                        close_time_discovered, close_time_current,
                        pm_fee_rate, kalshi_fee_multiplier,
                        volume, volume_status, raw_json
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id, venue, pm_gamma_market_id, kalshi_ticker,
                               close_time_discovered, status
                """, (
                    venue, pm_gamma_market_id, pm_condition_id,
                    pm_yes_token_id, pm_no_token_id, pm_event_id,
                    kalshi_ticker, kalshi_series_ticker,
                    title, category, question,
                    close_time_discovered, close_time_current,
                    pm_fee_rate, kalshi_fee_multiplier,
                    volume, volume_status,
                    json.dumps(raw_json) if raw_json else None
                ))
                row = cur.fetchone()
                logger.info("Inserted market %s (id=%s)", venue, row["id"])
                return row
            except Exception as e:
                if "duplicate key" in str(e).lower():
                    logger.debug("Market already exists (duplicate): %s", e)
                    return None
                raise

    def get_market_by_pm_id(self, gamma_market_id: str) -> Optional[Dict]:
        """Get a market by Polymarket gamma market ID."""
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            cur.execute("""
                SELECT * FROM markets
                WHERE pm_gamma_market_id = %s AND venue = 'polymarket'
            """, (gamma_market_id,))
            return cur.fetchone()

    def get_market_by_kalshi_ticker(self, ticker: str) -> Optional[Dict]:
        """Get a market by Kalshi ticker."""
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            cur.execute("""
                SELECT * FROM markets
                WHERE kalshi_ticker = %s AND venue = 'kalshi'
            """, (ticker,))
            return cur.fetchone()

    def get_market_by_id(self, market_id: int) -> Optional[Dict]:
        """Get a market by its internal ID."""
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            cur.execute("SELECT * FROM markets WHERE id = %s", (market_id,))
            return cur.fetchone()

    def get_open_markets(self) -> List[Dict]:
        """Get all markets with status='open'."""
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            cur.execute("SELECT * FROM markets WHERE status = 'open' ORDER BY close_time_discovered")
            return cur.fetchall()

    def update_market(
        self,
        market_id: int,
        *,
        close_time_current: Optional[datetime] = None,
        close_time_changed: Optional[bool] = None,
        status: Optional[str] = None,
        outcome: Optional[str] = None,
        settlement_ts: Optional[datetime] = None,
        settlement_ts_is_proxy: Optional[bool] = None,
        cancellation_reason: Optional[str] = None,
        resolution_retry_count: Optional[int] = None,
        resolution_last_attempt_at: Optional[datetime] = None,
        resolution_retry_state: Optional[str] = None,
        volume: Optional[float] = None,
        volume_status: Optional[str] = None,
        updated_at: Optional[datetime] = None,
    ) -> None:
        """Update a market record. Only updates provided fields."""
        fields = []
        values = []
        for col, val in [
            ("close_time_current", close_time_current),
            ("close_time_changed", close_time_changed),
            ("status", status),
            ("outcome", outcome),
            ("settlement_ts", settlement_ts),
            ("settlement_ts_is_proxy", settlement_ts_is_proxy),
            ("cancellation_reason", cancellation_reason),
            ("resolution_retry_count", resolution_retry_count),
            ("resolution_last_attempt_at", resolution_last_attempt_at),
            ("resolution_retry_state", resolution_retry_state),
            ("volume", volume),
            ("volume_status", volume_status),
            ("updated_at", updated_at or datetime.now(timezone.utc)),
        ]:
            if val is not None:
                fields.append(f"{col} = %s")
                values.append(val)

        if not fields:
            return

        values.append(market_id)
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            cur.execute(f"UPDATE markets SET {', '.join(fields)} WHERE id = %s", values)

    # ── STATUS EVENTS ────────────────────────────────────────────────

    def insert_status_event(
        self,
        market_id: int,
        new_status: str,
        event_type: str,
        old_status: Optional[str] = None,
        reason: Optional[str] = None,
        details: Optional[Dict] = None,
    ) -> int:
        """Insert a status event record."""
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            cur.execute("""
                INSERT INTO status_events (market_id, old_status, new_status, event_type, reason, details)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id
            """, (market_id, old_status, new_status, event_type, reason,
                  json.dumps(details) if details else None))
            return cur.fetchone()["id"]

    # ── PRICE SERIES ─────────────────────────────────────────────────

    def insert_price_series(
        self,
        market_id: int,
        ts: datetime,
        fidelity: int,
        pm_yes_history_price: Optional[float] = None,
        kalshi_price_open: Optional[float] = None,
        kalshi_price_close: Optional[float] = None,
        kalshi_yes_bid_open: Optional[float] = None,
        kalshi_yes_bid_close: Optional[float] = None,
        kalshi_yes_ask_open: Optional[float] = None,
        kalshi_yes_ask_close: Optional[float] = None,
        kalshi_volume_fp: Optional[float] = None,
        no_price_implied: Optional[float] = None,
    ) -> Optional[Dict]:
        """Insert a price series record. Returns None on duplicate."""
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            try:
                cur.execute("""
                    INSERT INTO price_series (
                        market_id, ts, fidelity,
                        pm_yes_history_price,
                        kalshi_price_open, kalshi_price_close,
                        kalshi_yes_bid_open, kalshi_yes_bid_close,
                        kalshi_yes_ask_open, kalshi_yes_ask_close,
                        kalshi_volume_fp, no_price_implied
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id
                """, (
                    market_id, ts, fidelity,
                    pm_yes_history_price,
                    kalshi_price_open, kalshi_price_close,
                    kalshi_yes_bid_open, kalshi_yes_bid_close,
                    kalshi_yes_ask_open, kalshi_yes_ask_close,
                    kalshi_volume_fp, no_price_implied
                ))
                return cur.fetchone()
            except Exception as e:
                if "duplicate key" in str(e).lower():
                    return None
                raise

    def get_price_series(self, market_id: int, limit: int = 100) -> List[Dict]:
        """Get price series for a market, ordered by timestamp."""
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            cur.execute("""
                SELECT * FROM price_series
                WHERE market_id = %s
                ORDER BY ts DESC
                LIMIT %s
            """, (market_id, limit))
            return cur.fetchall()

    def get_latest_price_at_or_before(
        self, market_id: int, target_ts: datetime, limit: int = 1
    ) -> List[Dict]:
        """Get the most recent price series at or before the target timestamp.

        This enforces the R5.4 no-look-ahead-bias principle: only prices
        collected at or before the target timestamp are eligible for
        observation recording. A price collected after the target time
        is NOT used, preventing future data from being recorded as an
        observation at an earlier timestamp.

        Args:
            market_id: The market ID.
            target_ts: The observation target timestamp. Only prices
                with ts <= target_ts are returned.
            limit: Maximum number of rows to return.

        Returns:
            List of price series dicts, ordered by ts DESC.
        """
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            cur.execute("""
                SELECT * FROM price_series
                WHERE market_id = %s AND ts <= %s
                ORDER BY ts DESC
                LIMIT %s
            """, (market_id, target_ts, limit))
            return cur.fetchall()

    # ── HORIZON SCHEDULE ────────────────────────────────────────────

    def insert_horizon(
        self,
        market_id: int,
        horizon: str,
        target_ts: datetime,
        window_start: datetime,
        target_ts_original: Optional[datetime] = None,
    ) -> Optional[Dict]:
        """Insert a horizon schedule entry. Returns None on duplicate."""
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            try:
                cur.execute("""
                    INSERT INTO horizon_schedule (market_id, horizon, target_ts, target_ts_original, window_start)
                    VALUES (%s, %s, %s, %s, %s)
                    RETURNING id, market_id, horizon, target_ts, status
                """, (market_id, horizon, target_ts, target_ts_original or target_ts, window_start))
                return cur.fetchone()
            except Exception as e:
                if "duplicate key" in str(e).lower():
                    return None
                raise

    def get_pending_horizons(self) -> List[Dict]:
        """Get all pending horizons (status='pending' or 'in_progress')."""
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            cur.execute("""
                SELECT h.*, m.venue, m.kalshi_ticker, m.pm_gamma_market_id, m.close_time_current
                FROM horizon_schedule h
                JOIN markets m ON h.market_id = m.id
                WHERE h.status IN ('pending', 'in_progress')
                ORDER BY h.target_ts
            """)
            return cur.fetchall()

    def update_horizon(
        self,
        horizon_id: int,
        status: Optional[str] = None,
        target_ts: Optional[datetime] = None,
        target_ts_original: Optional[datetime] = None,
        missed_reason: Optional[str] = None,
        attempt_count: Optional[int] = None,
        last_attempt_at: Optional[datetime] = None,
    ) -> None:
        """Update a horizon schedule entry."""
        fields = []
        values = []
        for col, val in [
            ("status", status),
            ("target_ts", target_ts),
            ("target_ts_original", target_ts_original),
            ("missed_reason", missed_reason),
            ("attempt_count", attempt_count),
            ("last_attempt_at", last_attempt_at),
            ("updated_at", datetime.now(timezone.utc)),
        ]:
            if val is not None:
                fields.append(f"{col} = %s")
                values.append(val)

        if not fields:
            return

        values.append(horizon_id)
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            cur.execute(f"UPDATE horizon_schedule SET {', '.join(fields)} WHERE id = %s", values)

    # ── OBSERVATIONS ─────────────────────────────────────────────────

    def insert_observation(
        self,
        market_id: int,
        horizon: str,
        band: str,
        target_ts: datetime,
        entry_ts: datetime,
        entry_window_start: datetime,
        entry_window_end: datetime,
        yes_price: Optional[float],
        no_price: Optional[float],
        price_kind: str,
        scenario_validity_base: str,
        scenario_validity_stress: str,
        scenario_validity_wide: str,
        raw_price_audit: Optional[Dict] = None,
        price_source: Optional[str] = None,
        pm_yes_history_price: Optional[float] = None,
        pm_half_spread_used: Optional[float] = None,
        pm_yes_bid_proxy: Optional[float] = None,
        volume_at_entry: Optional[float] = None,
        volume_completeness: Optional[str] = None,
        no_price_stress: Optional[float] = None,
        no_price_wide: Optional[float] = None,
        fee_base: Optional[float] = None,
        entry_cost_base: Optional[float] = None,
        fee_stress: Optional[float] = None,
        entry_cost_stress: Optional[float] = None,
        fee_wide: Optional[float] = None,
        entry_cost_wide: Optional[float] = None,
    ) -> Optional[Dict]:
        """Insert an observation record. Returns None on duplicate."""
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            try:
                cur.execute("""
                    INSERT INTO observations (
                        market_id, horizon, band,
                        target_ts, entry_ts, entry_window_start, entry_window_end,
                        yes_price, no_price, raw_price_audit, price_kind, price_source,
                        pm_yes_history_price, pm_half_spread_used, pm_yes_bid_proxy,
                        volume_at_entry, volume_completeness,
                        no_price_stress, no_price_wide,
                        fee_base, entry_cost_base,
                        fee_stress, entry_cost_stress,
                        fee_wide, entry_cost_wide,
                        scenario_validity_base, scenario_validity_stress, scenario_validity_wide
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    RETURNING id, market_id, horizon, band, no_price, scenario_validity_base
                """, (
                    market_id, horizon, band,
                    target_ts, entry_ts, entry_window_start, entry_window_end,
                    yes_price, no_price,
                    json.dumps(raw_price_audit) if raw_price_audit else None,
                    price_kind, price_source,
                    pm_yes_history_price, pm_half_spread_used, pm_yes_bid_proxy,
                    volume_at_entry, volume_completeness,
                    no_price_stress, no_price_wide,
                    fee_base, entry_cost_base,
                    fee_stress, entry_cost_stress,
                    fee_wide, entry_cost_wide,
                    scenario_validity_base, scenario_validity_stress, scenario_validity_wide
                ))
                return cur.fetchone()
            except Exception as e:
                if "duplicate key" in str(e).lower():
                    return None
                raise

    def get_observations(self, market_id: int) -> List[Dict]:
        """Get all observations for a market."""
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            cur.execute("SELECT * FROM observations WHERE market_id = %s ORDER BY horizon", (market_id,))
            return cur.fetchall()

    def get_observations_by_id(self, observation_id: int) -> Optional[Dict]:
        """Get a single observation by its ID."""
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            cur.execute("SELECT * FROM observations WHERE id = %s", (observation_id,))
            return cur.fetchone()

    def get_unresolved_observations(self, now: datetime) -> List[Dict]:
        """Get observations whose markets have closed but have no resolution.

        Returns observations from open markets whose close_time_current
        has passed and for which no resolution row exists.
        """
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            cur.execute("""
                SELECT o.*, m.close_time_current, m.close_time_discovered, m.venue
                FROM observations o
                JOIN markets m ON o.market_id = m.id
                WHERE m.status = 'open'
                  AND m.close_time_current < %s
                  AND NOT EXISTS (
                      SELECT 1 FROM resolutions r WHERE r.observation_id = o.id
                  )
            """, (now,))
            return cur.fetchall()

    # ── RESOLUTIONS ─────────────────────────────────────────────────

    def insert_resolution(
        self,
        observation_id: int,
        outcome: str,
        payoff: float,
        gross_pnl: float,
        net_pnl_base: float,
        net_pnl_stress: float,
        net_pnl_wide: float,
        hold_days: float,
        contractual_close_ts: datetime,
        settlement_ts: Optional[datetime],
        resolution_observed_at: datetime,
        settlement_ts_is_proxy: bool = False,
        resolution_source: Optional[str] = None,
        raw_resolution: Optional[Dict] = None,
    ) -> Dict:
        """Insert a resolution record."""
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            cur.execute("""
                INSERT INTO resolutions (
                    observation_id, outcome, payoff,
                    gross_pnl, net_pnl_base, net_pnl_stress, net_pnl_wide,
                    hold_days, contractual_close_ts, settlement_ts,
                    settlement_ts_is_proxy, resolution_observed_at,
                    resolution_source, raw_resolution
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING *
            """, (
                observation_id, outcome, payoff,
                gross_pnl, net_pnl_base, net_pnl_stress, net_pnl_wide,
                hold_days, contractual_close_ts, settlement_ts,
                settlement_ts_is_proxy, resolution_observed_at,
                resolution_source,
                json.dumps(raw_resolution) if raw_resolution else None
            ))
            return cur.fetchone()

    # ── CHECKPOINTS ─────────────────────────────────────────────────

    def upsert_checkpoint(
        self,
        venue: str,
        task: str,
        cursor_value: Optional[str] = None,
        item_count: Optional[int] = None,
        last_error: Optional[str] = None,
    ) -> None:
        """Insert or update a checkpoint."""
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            cur.execute("""
                INSERT INTO checkpoints (venue, task, cursor_value, last_run_at, last_success_at, last_error, item_count)
                VALUES (%s, %s, %s, NOW(), NOW(), %s, %s)
                ON CONFLICT (venue, task) DO UPDATE SET
                    cursor_value = COALESCE(EXCLUDED.cursor_value, checkpoints.cursor_value),
                    last_run_at = NOW(),
                    last_success_at = CASE WHEN EXCLUDED.last_error IS NULL THEN NOW() ELSE checkpoints.last_success_at END,
                    last_error = EXCLUDED.last_error,
                    item_count = COALESCE(EXCLUDED.item_count, checkpoints.item_count)
            """, (venue, task, cursor_value, last_error, item_count))

    def get_checkpoint(self, venue: str, task: str) -> Optional[Dict]:
        """Get a checkpoint."""
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            cur.execute("SELECT * FROM checkpoints WHERE venue = %s AND task = %s", (venue, task))
            return cur.fetchone()

    # ── SYSTEM LOGS ─────────────────────────────────────────────────

    def insert_log(
        self,
        level: str,
        message: str,
        venue: Optional[str] = None,
        task: Optional[str] = None,
        detail: Optional[Dict] = None,
    ) -> int:
        """Insert a system log entry."""
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            cur.execute("""
                INSERT INTO system_logs (level, venue, task, message, detail)
                VALUES (%s, %s, %s, %s, %s)
                RETURNING id
            """, (level, venue, task, message, json.dumps(detail) if detail else None))
            return cur.fetchone()["id"]

    # ── ALERTS ──────────────────────────────────────────────────────

    def create_alert_with_dedup(
        self,
        alert_type: str,
        venue: Optional[str],
        message: str,
        max_attempts: int = 3,
        dedup_window_hours: int = 1,
    ) -> Optional[Dict]:
        """Create an alert with creation-time dedup.

        Checks for existing unresolved alert of same type/venue within the
        dedup window. If found, returns None (duplicate skipped).
        Otherwise inserts a new pending alert and returns it.
        """
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)

            # Dedup check at creation time
            cur.execute("""
                SELECT id FROM alerts
                WHERE alert_type = %s AND (venue = %s OR venue IS NULL)
                  AND resolved = FALSE
                  AND created_at > NOW() - INTERVAL '%s hours'
                LIMIT 1
            """, (alert_type, venue, dedup_window_hours))
            existing = cur.fetchone()
            if existing is not None:
                logger.debug("Alert dedup: existing unresolved alert for %s/%s", alert_type, venue)
                return None

            cur.execute("""
                INSERT INTO alerts (alert_type, venue, message, status, attempt_count, max_attempts)
                VALUES (%s, %s, %s, 'pending', 0, %s)
                RETURNING id, alert_type, venue, message, status, attempt_count, max_attempts, next_retry_at
            """, (alert_type, venue, message, max_attempts))
            row = cur.fetchone()
            logger.info("Alert created: type=%s venue=%s id=%s", alert_type, venue, row["id"])
            return row

    def claim_alert(self, alert_id: int) -> Optional[Dict]:
        """Claim an alert for processing (worker step).

        Claims alerts where status IN ('pending','failed') AND
        attempt_count < max_attempts AND (next_retry_at IS NULL OR next_retry_at <= NOW()).
        """
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            cur.execute("""
                UPDATE alerts
                SET status = 'in_progress', attempt_count = attempt_count + 1,
                    last_attempt_at = NOW(), updated_at = NOW()
                WHERE id = %s AND status IN ('pending', 'failed')
                  AND attempt_count < max_attempts
                  AND (next_retry_at IS NULL OR next_retry_at <= NOW())
                RETURNING id, alert_type, venue, message, status, attempt_count, max_attempts
            """, (alert_id,))
            return cur.fetchone()

    def claim_alerts(self, limit: int = 10) -> List[Dict]:
        """Claim a batch of pending alerts for processing.

        Uses FOR UPDATE SKIP LOCKED to ensure atomic claiming across
        multiple concurrent workers. Each worker skips alerts already
        locked by another worker, preventing duplicate delivery.

        Claims up to ``limit`` alerts where status IN ('pending','failed') AND
        attempt_count < max_attempts AND (next_retry_at IS NULL OR next_retry_at <= NOW()).
        Marks them 'in_progress' and increments attempt_count.

        Args:
            limit: Maximum number of alerts to claim.

        Returns:
            List of claimed alert dicts.
        """
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            cur.execute("""
                UPDATE alerts
                SET status = 'in_progress', attempt_count = attempt_count + 1,
                    last_attempt_at = NOW(), updated_at = NOW()
                WHERE id IN (
                    SELECT id FROM alerts
                    WHERE status IN ('pending', 'failed')
                      AND attempt_count < max_attempts
                      AND (next_retry_at IS NULL OR next_retry_at <= NOW())
                    ORDER BY created_at
                    LIMIT %s
                    FOR UPDATE SKIP LOCKED
                )
                RETURNING id, alert_type, venue, message, status, attempt_count, max_attempts
            """, (limit,))
            return cur.fetchall()

    def recover_stuck_alerts(self, stale_after_minutes: int = 30) -> int:
        """Recover alerts stuck in 'in_progress' status after a worker crash.

        Resets 'in_progress' alerts whose last_attempt_at is older than
        stale_after_minutes back to 'pending' so they can be retried.
        Does NOT increment attempt_count — the previous attempt did not
        complete, so it should not count against the retry budget.

        Args:
            stale_after_minutes: Minutes after which 'in_progress' alerts
                are considered stale and eligible for recovery.

        Returns:
            Number of alerts recovered.
        """
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            cur.execute("""
                UPDATE alerts
                SET status = 'pending', updated_at = NOW()
                WHERE status = 'in_progress'
                  AND (last_attempt_at IS NULL OR
                       last_attempt_at < NOW() - (%s * INTERVAL '1 minute'))
                RETURNING id
            """, (stale_after_minutes,))
            rows = cur.fetchall()
            if rows:
                logger.warning("Recovered %d stuck in_progress alert(s)", len(rows))
            return len(rows)

    def complete_alert_send(self, alert_id: int) -> Optional[Dict]:
        """Mark a claimed alert as sent."""
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            cur.execute("""
                UPDATE alerts
                SET status = 'sent', sent_at = NOW(), updated_at = NOW()
                WHERE id = %s
                RETURNING id, status, sent_at
            """, (alert_id,))
            return cur.fetchone()

    def complete_alert_fail(self, alert_id: int, error_msg: str) -> Optional[Dict]:
        """Return a failed alert to pending with exponential backoff.

        Backoff: min(60 * 2^attempt_count, 3600) seconds.
        """
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            cur.execute("""
                UPDATE alerts
                SET status = 'pending', error = %s, updated_at = NOW(),
                    next_retry_at = NOW() + (LEAST(60 * POWER(2, attempt_count), 3600) * INTERVAL '1 second')
                WHERE id = %s
                RETURNING id, status, attempt_count, error, next_retry_at
            """, (error_msg, alert_id))
            return cur.fetchone()

    def get_pending_alerts(self) -> List[Dict]:
        """Get all alerts eligible for processing."""
        with self._get_conn() as conn:
            cur = get_dict_cursor(conn)
            cur.execute("""
                SELECT * FROM alerts
                WHERE status IN ('pending', 'failed')
                  AND attempt_count < max_attempts
                  AND (next_retry_at IS NULL OR next_retry_at <= NOW())
                ORDER BY created_at
            """)
            return cur.fetchall()
