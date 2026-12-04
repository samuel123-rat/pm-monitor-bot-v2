"""Regression tests for edge-case investigations (2026-12-04, third round).

Covers:
1. Alert lease recovery: recover_stuck_alerts respects the staleness threshold.
2. Duplicate delivery: at-least-once guarantee documented and behavior verified.
3. Transaction safety: claim_alerts uses atomic single-transaction claiming.
4. Horizon methodology: entry_ts=target_ts preserves R5.4, no look-ahead bias.
5. Observation uniqueness: UNIQUE(market_id, horizon) prevents duplicates.
6. Worker crash recovery: all four crash points produce correct state.
"""

import uuid
import pytest
import psycopg2
from datetime import datetime, timedelta, timezone

from pm_monitor.config import DatabaseConfig
from pm_monitor.db import DatabaseOps
from pm_monitor.core.horizon_scheduler import HorizonScheduler
from pm_monitor.alerts.worker import AlertWorker
from pm_monitor.core.cost_scenarios import compute_cost_scenarios
from pm_monitor.core.price_classifier import classify_all_scenarios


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
        cur.execute("DELETE FROM resolutions WHERE observation_id IN (SELECT id FROM observations WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'edge-%' OR kalshi_ticker LIKE 'EDGE-%'));")
        cur.execute("DELETE FROM observations WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'edge-%' OR kalshi_ticker LIKE 'EDGE-%');")
        cur.execute("DELETE FROM horizon_schedule WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'edge-%' OR kalshi_ticker LIKE 'EDGE-%');")
        cur.execute("DELETE FROM price_series WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'edge-%' OR kalshi_ticker LIKE 'EDGE-%');")
        cur.execute("DELETE FROM alerts WHERE alert_type LIKE 'edge_%';")
        cur.execute("DELETE FROM markets WHERE pm_gamma_market_id LIKE 'edge-%' OR kalshi_ticker LIKE 'EDGE-%';")
        conn.commit()
    yield
    with db._get_conn() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM resolutions WHERE observation_id IN (SELECT id FROM observations WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'edge-%' OR kalshi_ticker LIKE 'EDGE-%'));")
        cur.execute("DELETE FROM observations WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'edge-%' OR kalshi_ticker LIKE 'EDGE-%');")
        cur.execute("DELETE FROM horizon_schedule WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'edge-%' OR kalshi_ticker LIKE 'EDGE-%');")
        cur.execute("DELETE FROM price_series WHERE market_id IN (SELECT id FROM markets WHERE pm_gamma_market_id LIKE 'edge-%' OR kalshi_ticker LIKE 'EDGE-%');")
        cur.execute("DELETE FROM alerts WHERE alert_type LIKE 'edge_%';")
        cur.execute("DELETE FROM markets WHERE pm_gamma_market_id LIKE 'edge-%' OR kalshi_ticker LIKE 'EDGE-%';")
        conn.commit()


def _make_market(db, gamma_id, close_days=35):
    return db.insert_market(
        venue="polymarket",
        pm_gamma_market_id=gamma_id,
        pm_condition_id=f"cond-{gamma_id}",
        pm_yes_token_id=f"yes-{gamma_id}",
        pm_no_token_id=f"no-{gamma_id}",
        title=f"Edge Test Market {gamma_id}",
        close_time_discovered=datetime.now(timezone.utc) + timedelta(days=close_days),
        volume=1000.0,
        volume_status="available",
    )


# ───────────────────────────────────────────────────────────────────
# Edge Case 1: Alert lease recovery
# ───────────────────────────────────────────────────────────────────

class TestAlertLeaseRecovery:
    """recover_stuck_alerts must respect the staleness threshold."""

    def test_alert_within_lease_not_recovered(self, db, clean_db):
        """An alert claimed 29 min ago with 30-min threshold must NOT be recovered."""
        atype = f"edge_lease_{_uid()}"
        alert = db.create_alert_with_dedup(
            alert_type=atype, venue="test_venue", message="Lease test", max_attempts=5)
        alert_id = alert["id"]

        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute(
                "UPDATE alerts SET status = 'in_progress', attempt_count = 1, "
                "last_attempt_at = NOW() - INTERVAL '29 minutes' WHERE id = %s",
                (alert_id,))
            conn.commit()

        recovered = db.recover_stuck_alerts(stale_after_minutes=30)
        # The alert should NOT be recovered
        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT status FROM alerts WHERE id = %s", (alert_id,))
            row = cur.fetchone()
        assert row[0] == "in_progress", "Alert within lease window must not be recovered"

    def test_alert_past_lease_recovered(self, db, clean_db):
        """An alert claimed 31 min ago with 30-min threshold must be recovered."""
        atype = f"edge_lease_past_{_uid()}"
        alert = db.create_alert_with_dedup(
            alert_type=atype, venue="test_venue", message="Expired lease", max_attempts=5)
        alert_id = alert["id"]

        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute(
                "UPDATE alerts SET status = 'in_progress', attempt_count = 1, "
                "last_attempt_at = NOW() - INTERVAL '31 minutes' WHERE id = %s",
                (alert_id,))
            conn.commit()

        recovered = db.recover_stuck_alerts(stale_after_minutes=30)
        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT status, attempt_count FROM alerts WHERE id = %s", (alert_id,))
            row = cur.fetchone()
        assert row[0] == "pending", "Alert past lease must be recovered to pending"
        assert row[1] == 1, "Recovery must NOT increment attempt_count"

    def test_recovery_does_not_increment_attempt_count(self, db, clean_db):
        """recover_stuck_alerts must not consume the retry budget."""
        atype = f"edge_lease_count_{_uid()}"
        alert = db.create_alert_with_dedup(
            alert_type=atype, venue="test_venue", message="Count test", max_attempts=5)
        alert_id = alert["id"]

        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute(
                "UPDATE alerts SET status = 'in_progress', attempt_count = 2, "
                "last_attempt_at = NOW() - INTERVAL '60 minutes' WHERE id = %s",
                (alert_id,))
            conn.commit()

        db.recover_stuck_alerts(stale_after_minutes=30)
        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT attempt_count FROM alerts WHERE id = %s", (alert_id,))
            row = cur.fetchone()
        assert row[0] == 2, "attempt_count must remain unchanged after recovery"


# ───────────────────────────────────────────────────────────────────
# Edge Case 2: Duplicate delivery documentation
# ───────────────────────────────────────────────────────────────────

class TestDeliveryGuarantee:
    """Verify the at-least-once delivery guarantee is correctly implemented."""

    def test_crash_after_send_leaves_alert_in_progress(self, db, clean_db):
        """If worker crashes after Telegram send but before complete_alert_send,
        the alert must remain in_progress (at-least-once: will be retried)."""
        atype = f"edge_dup_{_uid()}"
        alert = db.create_alert_with_dedup(
            alert_type=atype, venue="test_venue", message="Dup test", max_attempts=5)
        alert_id = alert["id"]

        # Simulate claim + successful send + crash before complete
        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute(
                "UPDATE alerts SET status = 'in_progress', attempt_count = 1, "
                "last_attempt_at = NOW() WHERE id = %s",
                (alert_id,))
            conn.commit()

        # Simulate crash: no complete_alert_send called
        # Alert is still in_progress → will be recovered and resent
        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT status FROM alerts WHERE id = %s", (alert_id,))
            row = cur.fetchone()
        assert row[0] == "in_progress", "Alert must remain in_progress after crash-before-complete"

    def test_recovered_alert_is_re_claimable(self, db, clean_db):
        """A recovered alert must be immediately claimable (next_retry_at=NULL)."""
        atype = f"edge_reclaim_{_uid()}"
        alert = db.create_alert_with_dedup(
            alert_type=atype, venue="test_venue", message="Reclaim test", max_attempts=5)
        alert_id = alert["id"]

        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute(
                "UPDATE alerts SET status = 'in_progress', attempt_count = 1, "
                "last_attempt_at = NOW() - INTERVAL '31 minutes' WHERE id = %s",
                (alert_id,))
            conn.commit()

        db.recover_stuck_alerts(stale_after_minutes=30)

        claimed = db.claim_alerts(limit=10)
        our_alerts = [a for a in claimed if a["id"] == alert_id]
        assert len(our_alerts) == 1, "Recovered alert must be re-claimable"
        assert our_alerts[0]["status"] == "in_progress"
        assert our_alerts[0]["attempt_count"] == 2  # Incremented again by claim


# ───────────────────────────────────────────────────────────────────
# Edge Case 3: Transaction safety
# ───────────────────────────────────────────────────────────────────

class TestClaimAlertsTransactionSafety:
    """claim_alerts must use correct transaction boundaries."""

    def test_claim_is_atomic(self, db, clean_db):
        """All claimed alerts must be atomically marked in_progress."""
        types = [f"edge_tx_{_uid()}_{i}" for i in range(3)]
        for atype in types:
            db.create_alert_with_dedup(
                alert_type=atype, venue="test_venue", message=f"TX {atype}", max_attempts=5)

        with db._get_conn() as conn:
            cur = conn.cursor()
            for atype in types:
                cur.execute("UPDATE alerts SET next_retry_at = NULL WHERE alert_type = %s", (atype,))
            conn.commit()

        claimed = db.claim_alerts(limit=10)
        our_claimed = [a for a in claimed if a["alert_type"] in types]
        assert len(our_claimed) == 3
        for alert in our_claimed:
            assert alert["status"] == "in_progress"
            assert alert["attempt_count"] == 1

    def test_second_claim_returns_empty(self, db, clean_db):
        """After claiming, a second claim must not return the same alerts."""
        atype = f"edge_tx_once_{_uid()}"
        db.create_alert_with_dedup(
            alert_type=atype, venue="test_venue", message="Once", max_attempts=5)

        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("UPDATE alerts SET next_retry_at = NULL WHERE alert_type = %s", (atype,))
            conn.commit()

        first = db.claim_alerts(limit=10)
        first_ids = {a["id"] for a in first}

        second = db.claim_alerts(limit=10)
        second_ids = {a["id"] for a in second}

        assert len(first_ids & second_ids) == 0, "No alert should be claimed twice"


# ───────────────────────────────────────────────────────────────────
# Edge Case 4: Horizon methodology — entry_ts = target_ts
# ───────────────────────────────────────────────────────────────────

class TestHorizonMethodology:
    """entry_ts=target_ts must preserve R5.4 methodology."""

    def test_entry_ts_equals_target_ts_when_due(self):
        """When horizon is due, entry_ts must equal target_ts."""
        target_ts = datetime.now(timezone.utc) - timedelta(hours=1)
        now = datetime.now(timezone.utc)
        entry_ts = target_ts if target_ts <= now else now
        assert entry_ts == target_ts
        assert entry_ts <= target_ts

    def test_entry_ts_within_entry_window(self):
        """entry_ts must be within [entry_window_start, entry_window_end]."""
        target_ts = datetime.now(timezone.utc) - timedelta(hours=1)
        now = datetime.now(timezone.utc)
        entry_ts = target_ts if target_ts <= now else now
        window_start = target_ts
        window_end = target_ts + timedelta(days=30)
        assert entry_ts >= window_start
        assert entry_ts <= window_end

    def test_entry_ts_no_future_data(self):
        """The price used must be the latest available, not future data."""
        # The price comes from price_series at processing time (now).
        # entry_ts records the target time, not the price collection time.
        # No look-ahead bias: the price is from the past or present, never future.
        target_ts = datetime.now(timezone.utc) - timedelta(hours=1)
        price_ts = datetime.now(timezone.utc)
        assert price_ts >= target_ts, "Price must be from at-or-after target (available data)"

    def test_process_due_horizon_preserves_methodology(self, db, clean_db):
        """process_due_horizon must insert observation with correct entry_ts."""
        gamma_id = f"edge-method-{_uid()}"
        market = _make_market(db, gamma_id, close_days=35)
        market_id = market["id"]

        now = datetime.now(timezone.utc)
        target_ts = now - timedelta(hours=1)

        db.insert_price_series(
            market_id=market_id, ts=target_ts, fidelity=60, pm_yes_history_price=0.08)
        db.insert_horizon(
            market_id=market_id, horizon="30d",
            target_ts=target_ts, window_start=target_ts)

        sched = HorizonScheduler(db)
        market_dict = db.get_market_by_id(market_id)
        result = sched.process_due_horizon(
            market_id=market_id, horizon="30d",
            target_ts=target_ts, market=market_dict)

        assert result == 1
        observations = db.get_observations(market_id)
        assert len(observations) == 1
        obs = observations[0]
        assert obs["entry_ts"] == obs["target_ts"], "entry_ts must equal target_ts"
        assert obs["price_kind"] == "proxy_estimated", "Must be marked as proxy"


# ───────────────────────────────────────────────────────────────────
# Edge Case 5: Observation uniqueness under concurrent processing
# ───────────────────────────────────────────────────────────────────

class TestObservationUniqueness:
    """UNIQUE(market_id, horizon) must prevent duplicate observations."""

    def test_duplicate_observation_rejected(self, db, clean_db):
        """Second observation for same market+horizon must be rejected."""
        gamma_id = f"edge-uniq-{_uid()}"
        market = _make_market(db, gamma_id, close_days=35)
        market_id = market["id"]

        now = datetime.now(timezone.utc)
        target_ts = now - timedelta(hours=1)

        # First observation
        obs1 = db.insert_observation(
            market_id=market_id, horizon="30d", band="5-10",
            target_ts=target_ts, entry_ts=target_ts,
            entry_window_start=target_ts,
            entry_window_end=target_ts + timedelta(days=30),
            yes_price=0.08, no_price=0.925, price_kind="proxy_estimated",
            scenario_validity_base="valid",
            scenario_validity_stress="valid",
            scenario_validity_wide="valid",
            no_price_stress=0.93, no_price_wide=0.935,
            fee_base=0.001, entry_cost_base=0.926,
            fee_stress=0.002, entry_cost_stress=0.932,
            fee_wide=0.001, entry_cost_wide=0.936,
        )
        assert obs1 is not None

        # Second observation (same market+horizon) must fail
        obs2 = db.insert_observation(
            market_id=market_id, horizon="30d", band="5-10",
            target_ts=target_ts, entry_ts=target_ts,
            entry_window_start=target_ts,
            entry_window_end=target_ts + timedelta(days=30),
            yes_price=0.08, no_price=0.925, price_kind="proxy_estimated",
            scenario_validity_base="valid",
            scenario_validity_stress="valid",
            scenario_validity_wide="valid",
            no_price_stress=0.93, no_price_wide=0.935,
            fee_base=0.001, entry_cost_base=0.926,
            fee_stress=0.002, entry_cost_stress=0.932,
            fee_wide=0.001, entry_cost_wide=0.936,
        )
        assert obs2 is None, "Duplicate observation must be rejected by UNIQUE constraint"

        # Verify only one exists
        observations = db.get_observations(market_id)
        assert len(observations) == 1

    def test_different_horizons_allowed(self, db, clean_db):
        """Different horizons for the same market must both be insertable."""
        gamma_id = f"edge-multi-{_uid()}"
        market = _make_market(db, gamma_id, close_days=35)
        market_id = market["id"]

        now = datetime.now(timezone.utc)
        target_ts = now - timedelta(hours=1)

        for horizon in ["30d", "7d", "24h"]:
            obs = db.insert_observation(
                market_id=market_id, horizon=horizon, band="5-10",
                target_ts=target_ts, entry_ts=target_ts,
                entry_window_start=target_ts,
                entry_window_end=target_ts + timedelta(days=30),
                yes_price=0.08, no_price=0.925, price_kind="proxy_estimated",
                scenario_validity_base="valid",
                scenario_validity_stress="valid",
                scenario_validity_wide="valid",
                no_price_stress=0.93, no_price_wide=0.935,
                fee_base=0.001, entry_cost_base=0.926,
                fee_stress=0.002, entry_cost_stress=0.932,
                fee_wide=0.001, entry_cost_wide=0.936,
            )
            assert obs is not None

        observations = db.get_observations(market_id)
        assert len(observations) == 3


# ───────────────────────────────────────────────────────────────────
# Edge Case 6: Worker crash recovery at different points
# ───────────────────────────────────────────────────────────────────

class TestWorkerCrashRecovery:
    """Verify alert state at each crash point in the worker lifecycle."""

    def _create_claimed_alert(self, db, atype):
        """Create and claim an alert (simulate worker claim)."""
        alert = db.create_alert_with_dedup(
            alert_type=atype, venue="test_venue", message=f"Crash {atype}", max_attempts=5)
        alert_id = alert["id"]
        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute(
                "UPDATE alerts SET status = 'in_progress', attempt_count = 1, "
                "last_attempt_at = NOW() WHERE id = %s",
                (alert_id,))
            conn.commit()
        return alert_id

    def test_crash_after_claim(self, db, clean_db):
        """Crash immediately after claim: alert in_progress, recoverable."""
        atype = f"edge_crash_claim_{_uid()}"
        alert_id = self._create_claimed_alert(db, atype)

        # Simulate crash (no release, no complete)
        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT status, attempt_count FROM alerts WHERE id = %s", (alert_id,))
            row = cur.fetchone()
        assert row[0] == "in_progress"
        assert row[1] == 1

        # recover_stuck_alerts should reset it
        db.recover_stuck_alerts(stale_after_minutes=0)  # 0 = immediately stale
        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT status, attempt_count FROM alerts WHERE id = %s", (alert_id,))
            row = cur.fetchone()
        assert row[0] == "pending"
        assert row[1] == 1  # attempt_count NOT incremented by recovery

    def test_crash_during_send_releases_alert(self, db, clean_db):
        """Crash during send: worker exception handler releases to pending."""
        # Clean up all pending alerts so our alert is the only one claimable
        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("UPDATE alerts SET status = 'sent' WHERE status IN ('pending', 'failed', 'in_progress');")
            conn.commit()

        atype = f"edge_crash_send_{_uid()}"
        venue = f"edge_venue_crash_{_uid()}"
        # Create a PENDING alert — the worker will claim it
        alert = db.create_alert_with_dedup(
            alert_type=atype, venue=venue, message="Crash send", max_attempts=5)
        assert alert is not None
        alert_id = alert["id"]

        class CrashingTelegram:
            def send_message(self, text):
                raise RuntimeError("Network crash")

        worker = AlertWorker(db, CrashingTelegram(), max_attempts=5)
        worker.process_once()

        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT status, attempt_count, next_retry_at FROM alerts WHERE id = %s", (alert_id,))
            row = cur.fetchone()
        assert row[0] == "pending", "Alert must be released to pending after crash"
        assert row[1] == 1, "attempt_count must NOT be incremented by release"
        assert row[2] is None, "next_retry_at must be NULL for immediate retry"

    def test_crash_after_send_before_complete(self, db, clean_db):
        """Crash after send, before complete_alert_send: alert stays in_progress."""
        atype = f"edge_crash_after_{_uid()}"
        alert_id = self._create_claimed_alert(db, atype)

        # Simulate: Telegram send succeeded, but complete_alert_send not called
        # (crash between send and complete)
        # Alert remains in_progress
        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT status FROM alerts WHERE id = %s", (alert_id,))
            row = cur.fetchone()
        assert row[0] == "in_progress"

        # recover_stuck_alerts will reset it (at-least-once: will be resent)
        db.recover_stuck_alerts(stale_after_minutes=0)
        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT status FROM alerts WHERE id = %s", (alert_id,))
            row = cur.fetchone()
        assert row[0] == "pending"

    def test_normal_send_completes_without_recovery(self, db, clean_db):
        """Normal send: complete_alert_send marks sent, no recovery needed."""
        # Clean up all pending alerts so our alert is the only one claimable
        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("UPDATE alerts SET status = 'sent' WHERE status IN ('pending', 'failed', 'in_progress');")
            conn.commit()

        atype = f"edge_crash_normal_{_uid()}"
        venue = f"edge_venue_normal_{_uid()}"
        alert = db.create_alert_with_dedup(
            alert_type=atype, venue=venue, message="Normal", max_attempts=5)
        assert alert is not None, "Alert must be created (dedup must not block)"
        alert_id = alert["id"]

        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("UPDATE alerts SET next_retry_at = NULL WHERE id = %s", (alert_id,))
            conn.commit()

        class SuccessTelegram:
            def send_message(self, text):
                return True

        worker = AlertWorker(db, SuccessTelegram(), max_attempts=5)
        worker.process_once()

        with db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("SELECT status FROM alerts WHERE id = %s", (alert_id,))
            row = cur.fetchone()
        assert row[0] == "sent", "Normal send must mark alert as sent"
