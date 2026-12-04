"""Regression tests for price timestamp look-ahead bias fix (R5.4 methodology).

Verifies that process_due_horizon only uses prices collected at or before
the target timestamp, preventing look-ahead bias. Covers:
1. Price before target → observation recorded with correct price
2. No price → horizon missed
3. Price after target only → horizon missed (future price rejected)
4. Future price only → horizon missed
5. Mixed prices (latest after, older before) → uses older valid price
6. Price at target boundary → observation recorded
7. get_latest_price_at_or_before SQL correctness
"""

import uuid
import pytest
from datetime import datetime, timedelta, timezone

from pm_monitor.config import DatabaseConfig
from pm_monitor.db import DatabaseOps
from pm_monitor.core.horizon_scheduler import HorizonScheduler


def _uid():
    return uuid.uuid4().hex[:12]


@pytest.fixture(scope="module")
def db():
    config = DatabaseConfig(
        host="127.0.0.1",
        port=5432,
        name="pm_bot_test",
        user="pm_bot_user",
        password="pm_bot_test_pw",
    )
    ops = DatabaseOps(config)
    yield ops


@pytest.fixture(scope="module")
def clean_db(db):
    tag = _uid()
    with db._get_conn() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM resolutions WHERE observation_id IN (SELECT id FROM observations WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'pbf-%'));")
        cur.execute("DELETE FROM observations WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'pbf-%');")
        cur.execute("DELETE FROM horizon_schedule WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'pbf-%');")
        cur.execute("DELETE FROM price_series WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'pbf-%');")
        cur.execute("DELETE FROM markets WHERE pm_gamma_market_id LIKE 'pbf-%';")
        conn.commit()
    yield
    with db._get_conn() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM resolutions WHERE observation_id IN (SELECT id FROM observations WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'pbf-%'));")
        cur.execute("DELETE FROM observations WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'pbf-%');")
        cur.execute("DELETE FROM horizon_schedule WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'pbf-%');")
        cur.execute("DELETE FROM price_series WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'pbf-%');")
        cur.execute("DELETE FROM markets WHERE pm_gamma_market_id LIKE 'pbf-%';")
        conn.commit()


def _make_market(db, gamma_id, close_days=35):
    return db.insert_market(
        venue="polymarket",
        pm_gamma_market_id=gamma_id,
        pm_condition_id=f"cond-{gamma_id}",
        pm_yes_token_id=f"yes-{gamma_id}",
        pm_no_token_id=f"no-{gamma_id}",
        title=f"Price Fix Test {gamma_id}",
        close_time_discovered=datetime.now(timezone.utc) + timedelta(days=close_days),
        volume=1000.0,
        volume_status="available",
    )


class TestGetLatestPriceAtOrBefore:
    """Test the new get_latest_price_at_or_before SQL method."""

    def test_returns_price_at_or_before_target(self, db, clean_db):
        """Should return only prices with ts <= target_ts."""
        gamma_id = f"pbf-price-{_uid()}"
        market = _make_market(db, gamma_id)
        market_id = market["id"]

        target_ts = datetime.now(timezone.utc) - timedelta(hours=2)
        # Insert price before target
        db.insert_price_series(
            market_id=market_id, ts=target_ts - timedelta(hours=1),
            fidelity=60, pm_yes_history_price=0.08)
        # Insert price after target
        db.insert_price_series(
            market_id=market_id, ts=target_ts + timedelta(hours=1),
            fidelity=60, pm_yes_history_price=0.15)

        result = db.get_latest_price_at_or_before(market_id, target_ts, limit=1)
        assert len(result) == 1
        assert result[0]["ts"] <= target_ts
        assert result[0]["pm_yes_history_price"] == 0.08

    def test_returns_empty_when_no_price_before_target(self, db, clean_db):
        """Should return empty when all prices are after target_ts."""
        gamma_id = f"pbf-noprice-{_uid()}"
        market = _make_market(db, gamma_id)
        market_id = market["id"]

        target_ts = datetime.now(timezone.utc) - timedelta(hours=2)
        db.insert_price_series(
            market_id=market_id, ts=target_ts + timedelta(hours=1),
            fidelity=60, pm_yes_history_price=0.15)

        result = db.get_latest_price_at_or_before(market_id, target_ts, limit=1)
        assert len(result) == 0

    def test_returns_price_at_exact_target(self, db, clean_db):
        """Price at exactly target_ts should be included (ts <= target_ts)."""
        gamma_id = f"pbf-exact-{_uid()}"
        market = _make_market(db, gamma_id)
        market_id = market["id"]

        target_ts = datetime.now(timezone.utc) - timedelta(hours=2)
        db.insert_price_series(
            market_id=market_id, ts=target_ts,
            fidelity=60, pm_yes_history_price=0.08)

        result = db.get_latest_price_at_or_before(market_id, target_ts, limit=1)
        assert len(result) == 1
        assert result[0]["ts"] == target_ts

    def test_returns_most_recent_before_target(self, db, clean_db):
        """Should return the most recent price at or before target."""
        gamma_id = f"pbf-recent-{_uid()}"
        market = _make_market(db, gamma_id)
        market_id = market["id"]

        target_ts = datetime.now(timezone.utc) - timedelta(hours=2)
        # Two prices before target
        db.insert_price_series(
            market_id=market_id, ts=target_ts - timedelta(hours=2),
            fidelity=60, pm_yes_history_price=0.05)
        db.insert_price_series(
            market_id=market_id, ts=target_ts - timedelta(hours=1),
            fidelity=60, pm_yes_history_price=0.08)

        result = db.get_latest_price_at_or_before(market_id, target_ts, limit=1)
        assert len(result) == 1
        assert result[0]["pm_yes_history_price"] == 0.08  # most recent before target


class TestProcessDueHorizonNoLookAhead:
    """Test process_due_horizon enforces no look-ahead bias."""

    def _setup(self, db, gamma_id, target_ts, prices):
        """Create market, horizon, and price series.

        prices: list of (ts, price) tuples.
        """
        market = _make_market(db, gamma_id)
        market_id = market["id"]
        db.insert_horizon(
            market_id=market_id, horizon="30d",
            target_ts=target_ts, window_start=target_ts)
        for ts, price in prices:
            db.insert_price_series(
                market_id=market_id, ts=ts, fidelity=60,
                pm_yes_history_price=price)
        return market_id

    def test_price_before_target_records_observation(self, db, clean_db):
        """Price collected before target → observation recorded with correct price."""
        gamma_id = f"pbf-before-{_uid()}"
        target_ts = datetime.now(timezone.utc) - timedelta(hours=2)
        market_id = self._setup(db, gamma_id, target_ts, [
            (target_ts - timedelta(hours=1), 0.08),
        ])

        sched = HorizonScheduler(db)
        market_dict = db.get_market_by_id(market_id)
        result = sched.process_due_horizon(
            market_id=market_id, horizon="30d",
            target_ts=target_ts, market=market_dict)

        assert result == 1
        obs = db.get_observations(market_id)
        assert len(obs) == 1
        assert obs[0]["pm_yes_history_price"] == 0.08

    def test_no_price_marks_missed(self, db, clean_db):
        """No price at or before target → horizon missed."""
        gamma_id = f"pbf-noprice-{_uid()}"
        target_ts = datetime.now(timezone.utc) - timedelta(hours=2)
        market_id = self._setup(db, gamma_id, target_ts, [])

        sched = HorizonScheduler(db)
        market_dict = db.get_market_by_id(market_id)
        result = sched.process_due_horizon(
            market_id=market_id, horizon="30d",
            target_ts=target_ts, market=market_dict)

        assert result == 0
        assert len(db.get_observations(market_id)) == 0

    def test_price_after_target_marks_missed(self, db, clean_db):
        """Only price after target → horizon missed (future price rejected)."""
        gamma_id = f"pbf-after-{_uid()}"
        target_ts = datetime.now(timezone.utc) - timedelta(hours=2)
        market_id = self._setup(db, gamma_id, target_ts, [
            (target_ts + timedelta(hours=1), 0.15),
        ])

        sched = HorizonScheduler(db)
        market_dict = db.get_market_by_id(market_id)
        result = sched.process_due_horizon(
            market_id=market_id, horizon="30d",
            target_ts=target_ts, market=market_dict)

        assert result == 0, "Future price must be rejected — horizon should be missed"
        assert len(db.get_observations(market_id)) == 0

    def test_future_price_only_marks_missed(self, db, clean_db):
        """Future price only → horizon missed, no observation recorded."""
        gamma_id = f"pbf-future-{_uid()}"
        target_ts = datetime.now(timezone.utc) - timedelta(hours=2)
        market_id = self._setup(db, gamma_id, target_ts, [
            (target_ts + timedelta(hours=5), 0.15),
        ])

        sched = HorizonScheduler(db)
        market_dict = db.get_market_by_id(market_id)
        result = sched.process_due_horizon(
            market_id=market_id, horizon="30d",
            target_ts=target_ts, market=market_dict)

        assert result == 0
        assert len(db.get_observations(market_id)) == 0

    def test_mixed_prices_uses_older_valid_price(self, db, clean_db):
        """Mixed prices: latest after target, older before → uses older price."""
        gamma_id = f"pbf-mixed-{_uid()}"
        target_ts = datetime.now(timezone.utc) - timedelta(hours=2)
        market_id = self._setup(db, gamma_id, target_ts, [
            (target_ts - timedelta(hours=1), 0.08),   # before target
            (target_ts + timedelta(hours=2), 0.15),   # after target
        ])

        sched = HorizonScheduler(db)
        market_dict = db.get_market_by_id(market_id)
        result = sched.process_due_horizon(
            market_id=market_id, horizon="30d",
            target_ts=target_ts, market=market_dict)

        assert result == 1
        obs = db.get_observations(market_id)
        assert len(obs) == 1
        # Must use 0.08 (before target), NOT 0.15 (after target)
        assert obs[0]["pm_yes_history_price"] == 0.08

    def test_price_at_target_boundary_records(self, db, clean_db):
        """Price at exactly target_ts → observation recorded (boundary valid)."""
        gamma_id = f"pbf-boundary-{_uid()}"
        target_ts = datetime.now(timezone.utc) - timedelta(hours=2)
        market_id = self._setup(db, gamma_id, target_ts, [
            (target_ts, 0.08),
        ])

        sched = HorizonScheduler(db)
        market_dict = db.get_market_by_id(market_id)
        result = sched.process_due_horizon(
            market_id=market_id, horizon="30d",
            target_ts=target_ts, market=market_dict)

        assert result == 1
        obs = db.get_observations(market_id)
        assert len(obs) == 1
        assert obs[0]["pm_yes_history_price"] == 0.08

    def test_entry_ts_not_after_target(self, db, clean_db):
        """entry_ts must always be <= target_ts (no look-ahead in timestamp)."""
        gamma_id = f"pbf-entry-{_uid()}"
        target_ts = datetime.now(timezone.utc) - timedelta(hours=2)
        market_id = self._setup(db, gamma_id, target_ts, [
            (target_ts - timedelta(hours=1), 0.08),
        ])

        sched = HorizonScheduler(db)
        market_dict = db.get_market_by_id(market_id)
        sched.process_due_horizon(
            market_id=market_id, horizon="30d",
            target_ts=target_ts, market=market_dict)

        obs = db.get_observations(market_id)
        assert len(obs) == 1
        assert obs[0]["entry_ts"] <= obs[0]["target_ts"]

    def test_no_observation_with_future_price(self, db, clean_db):
        """Comprehensive: verify NO observation exists when only future prices exist."""
        gamma_id = f"pbf-noobs-{_uid()}"
        target_ts = datetime.now(timezone.utc) - timedelta(hours=3)
        market_id = self._setup(db, gamma_id, target_ts, [
            (target_ts + timedelta(hours=1), 0.10),
            (target_ts + timedelta(hours=2), 0.12),
            (target_ts + timedelta(hours=3), 0.15),
        ])

        sched = HorizonScheduler(db)
        market_dict = db.get_market_by_id(market_id)
        result = sched.process_due_horizon(
            market_id=market_id, horizon="30d",
            target_ts=target_ts, market=market_dict)

        assert result == 0
        observations = db.get_observations(market_id)
        assert len(observations) == 0, "No observation should exist with only future prices"

        # Verify horizon is marked missed
        pending = db.get_pending_horizons()
        assert all(h["market_id"] != market_id or h["horizon"] != "30d"
                   for h in pending)
