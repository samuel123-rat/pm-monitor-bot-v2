"""Genuine PostgreSQL 17 integration tests for DatabaseOps.

These tests connect to the dedicated pm_bot_test database and exercise
all DatabaseOps CRUD operations against the live schema.

Run with:
    PM_DB_HOST=127.0.0.1 PM_DB_PORT=5432 PM_DB_NAME=pm_bot_test \
    PM_DB_USER=pm_bot_user PM_DB_PASSWORD=... \
    python -m pytest tests/test_integration_postgres.py -v
"""

import os
import math
import uuid
import pytest
from datetime import datetime, timezone, timedelta

from pm_monitor.config import DatabaseConfig
from pm_monitor.db import DatabaseOps, verify_schema
from pm_monitor.core.price_classifier import classify_all_scenarios
from pm_monitor.core.cost_scenarios import compute_cost_scenarios
from pm_monitor.core.horizon_scheduler import HorizonScheduler
from pm_monitor.alerts.worker import AlertWorker

# Valid schema values
VALID_BANDS = ["1-5", "5-10", "10-15", "15-20"]
VALID_VOLUME_STATUS = ["available", "missing", "pending_verification"]
VALID_PRICE_KINDS = ["reconstructed_implied_ask", "indicative_close", "proxy_estimated"]


def _uid():
    """Generate a unique suffix for test identifiers."""
    return uuid.uuid4().hex[:12]


@pytest.fixture(scope="module")
def db():
    """Create a DatabaseOps instance connected to the test database."""
    config = DatabaseConfig(
        host=os.getenv("PM_DB_HOST", "localhost"),
        port=int(os.getenv("PM_DB_PORT", "5432")),
        name=os.getenv("PM_DB_NAME", "pm_bot_test"),
        user=os.getenv("PM_DB_USER", "pm_bot_user"),
        password=os.getenv("PM_DB_PASSWORD", ""),
    )
    ops = DatabaseOps(config)
    yield ops


@pytest.fixture(scope="module")
def clean_db(db):
    """Clean up test data before and after the test module."""
    tag = _uid()
    with db._get_conn() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM resolutions WHERE observation_id IN (SELECT id FROM observations WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'test-%' OR kalshi_ticker LIKE 'TEST-%'));")
        cur.execute("DELETE FROM observations WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'test-%' OR kalshi_ticker LIKE 'TEST-%');")
        cur.execute("DELETE FROM horizon_schedule WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'test-%' OR kalshi_ticker LIKE 'TEST-%');")
        cur.execute("DELETE FROM price_series WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'test-%' OR kalshi_ticker LIKE 'TEST-%');")
        cur.execute("DELETE FROM status_events WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'test-%' OR kalshi_ticker LIKE 'TEST-%');")
        cur.execute("DELETE FROM alerts WHERE message LIKE '%test%' OR message LIKE '%Test%' OR message LIKE '%E2E%' OR message LIKE '%Claim%' OR message LIKE '%Fail%' OR message LIKE '%Pending%';")
        cur.execute("DELETE FROM checkpoints WHERE venue LIKE 'test_venue%';")
        cur.execute("DELETE FROM markets WHERE pm_gamma_market_id LIKE 'test-%' OR kalshi_ticker LIKE 'TEST-%';")
        conn.commit()
    yield
    with db._get_conn() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM resolutions WHERE observation_id IN (SELECT id FROM observations WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'test-%' OR kalshi_ticker LIKE 'TEST-%'));")
        cur.execute("DELETE FROM observations WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'test-%' OR kalshi_ticker LIKE 'TEST-%');")
        cur.execute("DELETE FROM horizon_schedule WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'test-%' OR kalshi_ticker LIKE 'TEST-%');")
        cur.execute("DELETE FROM price_series WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'test-%' OR kalshi_ticker LIKE 'TEST-%');")
        cur.execute("DELETE FROM status_events WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'test-%' OR kalshi_ticker LIKE 'TEST-%');")
        cur.execute("DELETE FROM alerts WHERE message LIKE '%test%' OR message LIKE '%Test%' OR message LIKE '%E2E%' OR message LIKE '%Claim%' OR message LIKE '%Fail%' OR message LIKE '%Pending%';")
        cur.execute("DELETE FROM checkpoints WHERE venue LIKE 'test_venue%';")
        cur.execute("DELETE FROM markets WHERE pm_gamma_market_id LIKE 'test-%' OR kalshi_ticker LIKE 'TEST-%';")
        conn.commit()


def _make_market(db, gamma_id, close_days=30, volume=1000.0):
    """Helper: insert a valid market with proper close time."""
    return db.insert_market(
        venue="polymarket",
        pm_gamma_market_id=gamma_id,
        pm_condition_id=f"cond-{gamma_id}",
        pm_yes_token_id=f"yes-{gamma_id}",
        pm_no_token_id=f"no-{gamma_id}",
        title=f"Test Market {gamma_id}",
        close_time_discovered=datetime.now(timezone.utc) + timedelta(days=close_days),
        volume=volume,
        volume_status=VALID_VOLUME_STATUS[0],
    )


def _make_observation(db, market_id, horizon="30d", band="1-5", no_price=0.45,
                      no_price_stress=0.46, no_price_wide=0.47):
    """Helper: insert a valid observation with proper schema values."""
    now = datetime.now(timezone.utc)
    cls = classify_all_scenarios(no_price, no_price_stress, no_price_wide)
    return db.insert_observation(
        market_id=market_id,
        horizon=horizon,
        band=band,
        target_ts=now,
        entry_ts=now,
        entry_window_start=now - timedelta(hours=1),
        entry_window_end=now + timedelta(hours=1),
        yes_price=1.0 - no_price,
        no_price=no_price,
        price_kind=VALID_PRICE_KINDS[2],
        scenario_validity_base=cls["scenario_validity_base"],
        scenario_validity_stress=cls["scenario_validity_stress"],
        scenario_validity_wide=cls["scenario_validity_wide"],
        no_price_stress=no_price_stress,
        no_price_wide=no_price_wide,
        fee_base=0.01,
        fee_stress=0.02,
        fee_wide=0.01,
        entry_cost_base=no_price + 0.01,
        entry_cost_stress=no_price_stress + 0.02,
        entry_cost_wide=no_price_wide + 0.01,
    )


class TestSchemaVerification:
    """Test schema verification against the live PostgreSQL database."""

    def test_schema_exists(self, db):
        """Verify the schema is loaded with the expected object counts."""
        result = verify_schema(db._config)
        assert result["tables"] == 9, f"Expected 9 tables, got {result['tables']}"
        assert result["views"] == 4, f"Expected 4 views, got {result['views']}"
        assert result["indexes"] >= 5, f"Expected at least 5 indexes, got {result['indexes']}"

    def test_markets_table_exists(self, db):
        """Verify the markets table exists with expected columns."""
        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("""
                SELECT column_name FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = 'markets'
                ORDER BY column_name
            """)
            cols = [r[0] for r in cur.fetchall()]
        expected = {"id", "venue", "pm_gamma_market_id", "pm_condition_id",
                    "pm_yes_token_id", "pm_no_token_id", "pm_event_id",
                    "kalshi_ticker", "kalshi_series_ticker", "title",
                    "category", "question", "close_time_discovered",
                    "close_time_current", "pm_fee_rate", "kalshi_fee_multiplier",
                    "volume", "volume_status", "raw_json", "status",
                    "outcome", "settlement_ts", "settlement_ts_is_proxy",
                    "cancellation_reason", "resolution_retry_count",
                    "resolution_last_attempt_at", "resolution_retry_state",
                    "close_time_changed", "created_at", "updated_at"}
        for c in expected:
            assert c in cols, f"Missing column: {c}"


class TestMarketOperations:
    """Test market CRUD operations."""

    def test_insert_and_get_market(self, db, clean_db):
        gamma_id = f"test-gamma-{_uid()}"
        result = _make_market(db, gamma_id)
        assert result is not None
        assert result["id"] > 0

        retrieved = db.get_market_by_pm_id(gamma_id)
        assert retrieved is not None
        assert retrieved["pm_gamma_market_id"] == gamma_id
        assert retrieved["venue"] == "polymarket"

    def test_insert_duplicate_market_returns_none(self, db, clean_db):
        ticker = f"TEST-{_uid()}"
        db.insert_market(
            venue="kalshi",
            kalshi_ticker=ticker,
            close_time_discovered=datetime.now(timezone.utc) + timedelta(days=30),
            title="Test Kalshi",
        )
        result = db.insert_market(
            venue="kalshi",
            kalshi_ticker=ticker,
            close_time_discovered=datetime.now(timezone.utc) + timedelta(days=30),
            title="Duplicate",
        )
        assert result is None  # Partial unique index rejects duplicate

    def test_get_open_markets(self, db, clean_db):
        gamma_id = f"test-gamma-open-{_uid()}"
        _make_market(db, gamma_id)
        open_markets = db.get_open_markets()
        assert any(m["pm_gamma_market_id"] == gamma_id for m in open_markets)

    def test_update_market(self, db, clean_db):
        gamma_id = f"test-gamma-update-{_uid()}"
        result = _make_market(db, gamma_id)
        market_id = result["id"]
        db.update_market(market_id, status="resolved", outcome="yes")
        retrieved = db.get_market_by_id(market_id)
        assert retrieved["status"] == "resolved"
        assert retrieved["outcome"] == "yes"


class TestHorizonOperations:
    """Test horizon schedule operations."""

    def test_insert_and_get_horizons(self, db, clean_db):
        market = _make_market(db, f"test-gamma-horizon-{_uid()}", close_days=35)
        market_id = market["id"]

        close_time = datetime.now(timezone.utc) + timedelta(days=35)
        targets = {
            "30d": close_time - timedelta(days=30),
            "7d": close_time - timedelta(days=7),
            "24h": close_time - timedelta(hours=24),
        }
        for horizon, target_ts in targets.items():
            db.insert_horizon(
                market_id=market_id,
                horizon=horizon,
                target_ts=target_ts,
                window_start=target_ts,
            )

        pending = db.get_pending_horizons()
        our_horizons = [h for h in pending if h["market_id"] == market_id]
        assert len(our_horizons) == 3
        types = {h["horizon"] for h in our_horizons}
        assert types == {"30d", "7d", "24h"}

    def test_update_horizon(self, db, clean_db):
        market = _make_market(db, f"test-gamma-hupdate-{_uid()}")
        market_id = market["id"]
        entry = db.insert_horizon(
            market_id=market_id,
            horizon="30d",
            target_ts=datetime.now(timezone.utc) + timedelta(days=25),
            window_start=datetime.now(timezone.utc),
        )
        assert entry is not None
        horizon_id = entry["id"]

        db.update_horizon(horizon_id, status="completed")
        pending = db.get_pending_horizons()
        assert all(h["id"] != horizon_id for h in pending)


class TestObservationOperations:
    """Test observation insertion with R5.4 classification."""

    def test_insert_valid_observation(self, db, clean_db):
        market = _make_market(db, f"test-gamma-obs-{_uid()}")
        market_id = market["id"]
        obs = _make_observation(db, market_id, no_price=0.45)
        assert obs is not None
        assert obs["no_price"] == 0.45

        obs_list = db.get_observations(market_id)
        assert len(obs_list) == 1

    def test_insert_invalid_price_observation(self, db, clean_db):
        market = _make_market(db, f"test-gamma-obs-inv-{_uid()}")
        market_id = market["id"]
        obs = _make_observation(db, market_id, no_price=1.5, no_price_stress=1.5, no_price_wide=1.5)
        assert obs is not None
        obs_list = db.get_observations(market_id)
        assert len(obs_list) == 1
        assert obs_list[0]["scenario_validity_base"] == "uneconomic_invalid"

    def test_get_observations_by_id(self, db, clean_db):
        market = _make_market(db, f"test-gamma-obs-byid-{_uid()}")
        market_id = market["id"]
        obs = _make_observation(db, market_id)
        obs_id = obs["id"]
        retrieved = db.get_observations_by_id(obs_id)
        assert retrieved is not None
        assert retrieved["id"] == obs_id


class TestPriceSeriesOperations:
    """Test price series operations."""

    def test_insert_price_series(self, db, clean_db):
        market = _make_market(db, f"test-gamma-price-{_uid()}")
        market_id = market["id"]
        now = datetime.now(timezone.utc)

        result = db.insert_price_series(
            market_id=market_id,
            ts=now,
            fidelity=60,
            pm_yes_history_price=0.55,
            no_price_implied=0.45,
        )
        assert result is not None

        series = db.get_price_series(market_id)
        assert len(series) >= 1
        assert series[0]["pm_yes_history_price"] == 0.55


class TestResolutionOperations:
    """Test resolution insertion."""

    def test_insert_resolution(self, db, clean_db):
        market = _make_market(db, f"test-gamma-res-{_uid()}", close_days=-1)
        market_id = market["id"]
        now = datetime.now(timezone.utc)

        obs = _make_observation(db, market_id, horizon="30d")
        obs_id = obs["id"]

        resolution = db.insert_resolution(
            observation_id=obs_id,
            outcome="yes",
            payoff=1.0,
            gross_pnl=0.55,
            net_pnl_base=0.54,
            net_pnl_stress=0.53,
            net_pnl_wide=0.54,
            hold_days=30.0,
            contractual_close_ts=now - timedelta(days=1),
            settlement_ts=now,
            resolution_observed_at=now,
        )
        assert resolution is not None
        assert resolution["outcome"] == "yes"
        assert abs(resolution["net_pnl_base"] - 0.54) < 1e-10


class TestCheckpointOperations:
    """Test checkpoint upsert and retrieval."""

    def test_upsert_and_get_checkpoint(self, db, clean_db):
        venue = f"test_venue_{_uid()}"
        db.upsert_checkpoint(
            venue=venue,
            task="test_task",
            cursor_value="cursor-1",
            item_count=100,
        )
        cp = db.get_checkpoint(venue, "test_task")
        assert cp is not None
        assert cp["cursor_value"] == "cursor-1"
        assert cp["item_count"] == 100

        db.upsert_checkpoint(
            venue=venue,
            task="test_task",
            cursor_value="cursor-2",
            item_count=150,
        )
        cp = db.get_checkpoint(venue, "test_task")
        assert cp["cursor_value"] == "cursor-2"
        assert cp["item_count"] == 150


class TestAlertOperations:
    """Test alert dedup, claim, and backoff against the live DB."""

    def test_create_alert_with_dedup(self, db, clean_db):
        alert_type = f"test_alert_{_uid()}"
        result1 = db.create_alert_with_dedup(
            alert_type=alert_type,
            venue="test_venue_b",
            message="Test message 1",
        )
        assert result1 is not None

        result2 = db.create_alert_with_dedup(
            alert_type=alert_type,
            venue="test_venue_b",
            message="Test message 2 (duplicate)",
        )
        assert result2 is None

    def test_claim_and_complete_alert(self, db, clean_db):
        alert_type = f"claim_test_{_uid()}"
        alert = db.create_alert_with_dedup(
            alert_type=alert_type,
            venue="test_venue_b",
            message="Claim test",
            max_attempts=3,
        )
        assert alert is not None
        alert_id = alert["id"]

        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("UPDATE alerts SET next_retry_at = NULL WHERE id = %s", (alert_id,))
            conn.commit()

        claimed = db.claim_alert(alert_id)
        assert claimed is not None
        assert claimed["status"] == "in_progress"
        assert claimed["attempt_count"] == 1

        completed = db.complete_alert_send(alert_id)
        assert completed is not None
        assert completed["status"] == "sent"

    def test_fail_alert_with_backoff(self, db, clean_db):
        alert_type = f"fail_test_{_uid()}"
        alert = db.create_alert_with_dedup(
            alert_type=alert_type,
            venue="test_venue_b",
            message="Fail test",
            max_attempts=5,
        )
        assert alert is not None
        alert_id = alert["id"]

        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("UPDATE alerts SET next_retry_at = NULL WHERE id = %s", (alert_id,))
            conn.commit()

        db.claim_alert(alert_id)
        failed = db.complete_alert_fail(alert_id, error_msg="test error")
        assert failed is not None
        assert failed["status"] == "pending"
        assert failed["error"] == "test error"
        assert failed["next_retry_at"] is not None

    def test_get_pending_alerts(self, db, clean_db):
        alert_type = f"pending_test_{_uid()}"
        alert = db.create_alert_with_dedup(
            alert_type=alert_type,
            venue="test_venue_b",
            message="Pending test",
        )
        assert alert is not None
        alert_id = alert["id"]

        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("UPDATE alerts SET next_retry_at = NULL WHERE id = %s", (alert_id,))
            conn.commit()

        pending = db.get_pending_alerts()
        assert any(a["id"] == alert_id for a in pending)


class TestStatusEventOperations:
    """Test status event insertion."""

    def test_insert_status_event(self, db, clean_db):
        market = _make_market(db, f"test-gamma-status-{_uid()}")
        market_id = market["id"]

        event_id = db.insert_status_event(
            market_id=market_id,
            old_status="open",
            new_status="resolved",
            event_type="resolution",
            reason="Test resolution",
            details={"test": True},
        )
        assert event_id > 0


class TestEndToEndWorkflow:
    """Test a complete monitoring workflow end-to-end."""

    def test_full_workflow(self, db, clean_db):
        gamma_id = f"test-gamma-e2e-{_uid()}"
        # 1. Insert market
        market = _make_market(db, gamma_id, close_days=35, volume=50000.0)
        assert market is not None
        market_id = market["id"]

        # 2. Schedule horizons
        close_time = datetime.now(timezone.utc) + timedelta(days=35)
        for horizon_name, delta in [("30d", timedelta(days=30)), ("7d", timedelta(days=7)), ("24h", timedelta(hours=24))]:
            target_ts = close_time - delta
            h = db.insert_horizon(
                market_id=market_id,
                horizon=horizon_name,
                target_ts=target_ts,
                window_start=target_ts,
            )
            assert h is not None

        # 3. Insert price series
        now = datetime.now(timezone.utc)
        ps = db.insert_price_series(
            market_id=market_id,
            ts=now,
            fidelity=60,
            pm_yes_history_price=0.55,
            no_price_implied=0.45,
        )
        assert ps is not None

        # 4. Insert observation
        obs = _make_observation(db, market_id, horizon="30d", band="1-5", no_price=0.45)
        assert obs is not None
        obs_id = obs["id"]

        # 5. Create resolution
        resolution = db.insert_resolution(
            observation_id=obs_id,
            outcome="yes",
            payoff=1.0,
            gross_pnl=0.55,
            net_pnl_base=0.54,
            net_pnl_stress=0.53,
            net_pnl_wide=0.54,
            hold_days=30.0,
            contractual_close_ts=close_time,
            settlement_ts=now,
            resolution_observed_at=now,
        )
        assert resolution is not None

        # 6. Update market to resolved
        db.update_market(
            market_id=market_id,
            status="resolved",
            outcome="yes",
            settlement_ts=now,
        )
        updated = db.get_market_by_id(market_id)
        assert updated["status"] == "resolved"

        # 7. Log status event
        event_id = db.insert_status_event(
            market_id=market_id,
            old_status="open",
            new_status="resolved",
            event_type="resolution",
            reason="E2E test resolution",
        )
        assert event_id > 0

        # 8. Create alert
        alert = db.create_alert_with_dedup(
            alert_type=f"e2e_alert_{_uid()}",
            venue="test_venue_b",
            message="E2E workflow complete",
        )
        assert alert is not None

        # 9. Upsert checkpoint
        venue = f"test_venue_{_uid()}"
        db.upsert_checkpoint(
            venue=venue,
            task="e2e_workflow",
            cursor_value="done",
            item_count=1,
        )
        cp = db.get_checkpoint(venue, "e2e_workflow")
        assert cp is not None
        assert cp["cursor_value"] == "done"

        # Verify all data is accessible
        obs_list = db.get_observations(market_id)
        assert len(obs_list) == 1
        assert obs_list[0]["no_price"] == 0.45


class TestProcessDueHorizonIntegration:
    """Test process_due_horizon against real PostgreSQL (Defects 1 & 2)."""

    def test_process_due_horizon_records_observation(self, db, clean_db):
        """process_due_horizon must successfully insert an observation row."""
        gamma_id = f"test-gamma-pdh-{_uid()}"
        market = _make_market(db, gamma_id, close_days=35)
        market_id = market["id"]

        # Insert a price series with a valid YES price
        now = datetime.now(timezone.utc)
        # Target is in the past (horizon is due)
        target_ts = now - timedelta(hours=1)
        close_time = now + timedelta(days=35)
        db.insert_price_series(
            market_id=market_id,
            ts=target_ts,
            fidelity=60,
            pm_yes_history_price=0.08,
        )

        # Insert the horizon schedule with window_start = target_ts
        db.insert_horizon(
            market_id=market_id,
            horizon="30d",
            target_ts=target_ts,
            window_start=target_ts,
        )

        sched = HorizonScheduler(db)
        market_dict = db.get_market_by_id(market_id)

        result = sched.process_due_horizon(
            market_id=market_id,
            horizon="30d",
            target_ts=target_ts,
            market=market_dict,
        )

        assert result == 1, "process_due_horizon must record an observation"

        # Verify the observation exists in the database
        observations = db.get_observations(market_id)
        assert len(observations) == 1
        obs = observations[0]
        assert obs["horizon"] == "30d"
        assert obs["band"] == "5-10"  # YES price 0.08 → 5-10 band
        assert obs["scenario_validity_base"] == "valid"
        assert obs["no_price"] is not None

        # Verify horizon is marked completed
        pending = db.get_pending_horizons()
        assert all(h["market_id"] != market_id or h["horizon"] != "30d"
                   for h in pending)

    def test_process_due_horizon_entry_ts_constraint(self, db, clean_db):
        """entry_ts must satisfy CHECK (entry_ts <= target_ts)."""
        gamma_id = f"test-gamma-pdh-constraint-{_uid()}"
        market = _make_market(db, gamma_id, close_days=35)
        market_id = market["id"]

        now = datetime.now(timezone.utc)
        # Target is in the past (horizon is due)
        target_ts = now - timedelta(hours=1)

        db.insert_price_series(
            market_id=market_id,
            ts=target_ts,
            fidelity=60,
            pm_yes_history_price=0.08,
        )
        db.insert_horizon(
            market_id=market_id,
            horizon="30d",
            target_ts=target_ts,
            window_start=target_ts,
        )

        sched = HorizonScheduler(db)
        market_dict = db.get_market_by_id(market_id)

        result = sched.process_due_horizon(
            market_id=market_id,
            horizon="30d",
            target_ts=target_ts,
            market=market_dict,
        )

        assert result == 1, "Observation must be inserted without constraint violation"

        # Verify entry_ts <= target_ts in the database
        observations = db.get_observations(market_id)
        assert len(observations) == 1
        assert observations[0]["entry_ts"] <= observations[0]["target_ts"]

    def test_process_due_horizon_nan_price(self, db, clean_db):
        """NaN price must not cause unpack error and must record observation."""
        gamma_id = f"test-gamma-pdh-nan-{_uid()}"
        market = _make_market(db, gamma_id, close_days=35)
        market_id = market["id"]

        now = datetime.now(timezone.utc)
        # Target is in the past (horizon is due)
        target_ts = now - timedelta(hours=1)

        # Insert price series with NaN YES price (at target_ts, not after)
        db.insert_price_series(
            market_id=market_id,
            ts=target_ts,
            fidelity=60,
            pm_yes_history_price=float("nan"),
        )
        db.insert_horizon(
            market_id=market_id,
            horizon="30d",
            target_ts=target_ts,
            window_start=target_ts,
        )

        sched = HorizonScheduler(db)
        market_dict = db.get_market_by_id(market_id)

        # This must not raise ValueError
        result = sched.process_due_horizon(
            market_id=market_id,
            horizon="30d",
            target_ts=target_ts,
            market=market_dict,
        )

        assert result == 1, "NaN price must record observation with price_out_of_bounds"

        observations = db.get_observations(market_id)
        assert len(observations) == 1
        assert observations[0]["scenario_validity_base"] == "price_out_of_bounds"

    def test_process_due_horizon_inf_price(self, db, clean_db):
        """Infinity price must not cause unpack error."""
        gamma_id = f"test-gamma-pdh-inf-{_uid()}"
        market = _make_market(db, gamma_id, close_days=35)
        market_id = market["id"]

        now = datetime.now(timezone.utc)
        # Target is in the past (horizon is due)
        target_ts = now - timedelta(hours=1)

        db.insert_price_series(
            market_id=market_id,
            ts=target_ts,
            fidelity=60,
            pm_yes_history_price=float("inf"),
        )
        db.insert_horizon(
            market_id=market_id,
            horizon="30d",
            target_ts=target_ts,
            window_start=target_ts,
        )

        sched = HorizonScheduler(db)
        market_dict = db.get_market_by_id(market_id)

        result = sched.process_due_horizon(
            market_id=market_id,
            horizon="30d",
            target_ts=target_ts,
            market=market_dict,
        )

        assert result == 1
        observations = db.get_observations(market_id)
        assert len(observations) == 1
        assert observations[0]["scenario_validity_base"] == "price_out_of_bounds"

    def test_process_due_horizon_no_price_marks_missed(self, db, clean_db):
        """No price data marks horizon as missed."""
        gamma_id = f"test-gamma-pdh-miss-{_uid()}"
        market = _make_market(db, gamma_id, close_days=35)
        market_id = market["id"]

        now = datetime.now(timezone.utc)
        # Target is in the past (horizon is due)
        target_ts = now - timedelta(hours=1)

        # No price series inserted
        db.insert_horizon(
            market_id=market_id,
            horizon="30d",
            target_ts=target_ts,
            window_start=target_ts,
        )

        sched = HorizonScheduler(db)
        market_dict = db.get_market_by_id(market_id)

        result = sched.process_due_horizon(
            market_id=market_id,
            horizon="30d",
            target_ts=target_ts,
            market=market_dict,
        )

        assert result == 0
        assert len(db.get_observations(market_id)) == 0


class TestAlertConcurrencyIntegration:
    """Test alert concurrency, atomic claiming, and stuck alert recovery."""

    def test_claim_alerts_atomic(self, db, clean_db):
        """claim_alerts must atomically claim and mark alerts in_progress."""
        alert_types = [f"atomic_{_uid()}_{i}" for i in range(5)]
        for i, atype in enumerate(alert_types):
            db.create_alert_with_dedup(
                alert_type=atype,
                venue="test_venue_c",
                message=f"Atomic test {i}",
                max_attempts=5,
            )

        # Clear next_retry_at so all are immediately claimable
        with db._get_conn() as conn:
            cur = conn.cursor()
            for atype in alert_types:
                cur.execute("UPDATE alerts SET next_retry_at = NULL WHERE alert_type = %s", (atype,))
            conn.commit()

        claimed = db.claim_alerts(limit=10)
        our_claimed = [a for a in claimed if a["alert_type"] in alert_types]
        assert len(our_claimed) == 5
        for alert in our_claimed:
            assert alert["status"] == "in_progress"
            assert alert["attempt_count"] == 1

        # Second claim should not return our alerts (all are in_progress)
        claimed2 = db.claim_alerts(limit=10)
        our_claimed2 = [a for a in claimed2 if a["alert_type"] in alert_types]
        assert len(our_claimed2) == 0

    def test_claim_alerts_respects_max_attempts(self, db, clean_db):
        """Alerts with attempt_count >= max_attempts are not claimed."""
        alert_type = f"maxatt_{_uid()}"
        alert = db.create_alert_with_dedup(
            alert_type=alert_type,
            venue="test_venue_c",
            message="Max attempts test",
            max_attempts=2,
        )

        # Manually set attempt_count to max_attempts
        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("UPDATE alerts SET attempt_count = max_attempts, status = 'pending' WHERE id = %s", (alert["id"],))
            conn.commit()

        claimed = db.claim_alerts(limit=10)
        assert all(a["id"] != alert["id"] for a in claimed)

    def test_recover_stuck_alerts(self, db, clean_db):
        """recover_stuck_alerts must reset stale in_progress alerts to pending."""
        alert_type = f"stuck_{_uid()}"
        alert = db.create_alert_with_dedup(
            alert_type=alert_type,
            venue="test_venue_c",
            message="Stuck test",
            max_attempts=5,
        )
        alert_id = alert["id"]

        # Manually set status to in_progress with old last_attempt_at
        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("""
                UPDATE alerts
                SET status = 'in_progress', last_attempt_at = NOW() - INTERVAL '60 minutes'
                WHERE id = %s
            """, (alert_id,))
            conn.commit()

        recovered = db.recover_stuck_alerts(stale_after_minutes=30)
        assert recovered >= 1

        # Verify the alert is back to pending
        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT status FROM alerts WHERE id = %s", (alert_id,))
            row = cur.fetchone()
            assert row[0] == "pending"

    def test_recover_stuck_alerts_skips_recent(self, db, clean_db):
        """recover_stuck_alerts must NOT reset recently claimed alerts."""
        alert_type = f"fresh_{_uid()}"
        alert = db.create_alert_with_dedup(
            alert_type=alert_type,
            venue="test_venue_c",
            message="Fresh test",
            max_attempts=5,
        )
        alert_id = alert["id"]

        # Set to in_progress with recent last_attempt_at (NOW)
        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("""
                UPDATE alerts
                SET status = 'in_progress', last_attempt_at = NOW()
                WHERE id = %s
            """, (alert_id,))
            conn.commit()

        recovered = db.recover_stuck_alerts(stale_after_minutes=30)

        # The alert should still be in_progress (not recovered)
        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT status FROM alerts WHERE id = %s", (alert_id,))
            row = cur.fetchone()
            assert row[0] == "in_progress"

    def test_worker_process_once_with_real_db(self, db, clean_db):
        """AlertWorker.process_once must work end-to-end with real PostgreSQL."""
        alert_type = f"worker_e2e_{_uid()}"
        db.create_alert_with_dedup(
            alert_type=alert_type,
            venue="test_venue_c",
            message="Worker E2E test",
            max_attempts=3,
        )

        # Clear next_retry_at
        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("UPDATE alerts SET next_retry_at = NULL WHERE alert_type = %s", (alert_type,))
            conn.commit()

        sent_messages = []

        class MockTelegram:
            def send_message(self, text):
                sent_messages.append(text)
                return True

        worker = AlertWorker(db, MockTelegram(), max_attempts=3)
        worker.process_once()

        # Verify the specific alert was sent (not counting other tests' alerts)
        assert "Worker E2E test" in sent_messages

        # Verify alert is marked sent
        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT status FROM alerts WHERE alert_type = %s", (alert_type,))
            row = cur.fetchone()
            assert row[0] == "sent"

    def test_worker_failure_with_real_db(self, db, clean_db):
        """AlertWorker must correctly handle failed sends with backoff."""
        alert_type = f"worker_fail_{_uid()}"
        db.create_alert_with_dedup(
            alert_type=alert_type,
            venue="test_venue_c",
            message="Worker fail test",
            max_attempts=3,
        )

        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("UPDATE alerts SET next_retry_at = NULL WHERE alert_type = %s", (alert_type,))
            conn.commit()

        class MockTelegram:
            def send_message(self, text):
                return False

        worker = AlertWorker(db, MockTelegram(), max_attempts=3)
        sent = worker.process_once()

        assert sent == 0

        # Alert should be back to pending with next_retry_at set
        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT status, attempt_count, next_retry_at FROM alerts WHERE alert_type = %s", (alert_type,))
            row = cur.fetchone()
            assert row[0] == "pending"
            assert row[1] == 1  # attempt_count incremented
            assert row[2] is not None  # next_retry_at set for backoff
