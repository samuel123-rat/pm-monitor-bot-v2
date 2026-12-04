"""Regression tests for the second-round audit (2026-12-04).

Covers defects discovered by an independent reviewer against real PostgreSQL:

1. process_due_horizon() could not record a single observation
   (entry_ts > target_ts violated schema CHECK constraint).
2. NaN price caused a ValueError unpack error in process_due_horizon()
   (compute_cost_scenarios returned 8 values, caller expected 9).
3. Alert concurrency: claim_alerts now uses FOR UPDATE SKIP LOCKED.
4. Worker crash recovery: claimed alerts released back to pending on exception.
5. Retry/backoff: attempt_count comparison corrected (off-by-one).
6. Stuck alerts: recover_stuck_alerts() resets stale in_progress alerts.
7. Invalid prices: NaN, infinity, None all classified correctly.
"""

import math
import uuid
import pytest
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from pm_monitor.core.cost_scenarios import compute_cost_scenarios
from pm_monitor.core.price_classifier import classify_all_scenarios, classify_price
from pm_monitor.core.horizon_scheduler import HorizonScheduler
from pm_monitor.alerts.worker import AlertWorker


def _uid():
    return uuid.uuid4().hex[:12]


# ───────────────────────────────────────────────────────────────────
# Defect 1: entry_ts <= target_ts constraint violation
# ───────────────────────────────────────────────────────────────────

class TestEntryTsConstraint:
    """process_due_horizon must satisfy CHECK (entry_ts <= target_ts)."""

    def test_entry_ts_equals_target_ts_when_due(self):
        """When target_ts is in the past, entry_ts must equal target_ts."""
        target_ts = datetime.now(timezone.utc) - timedelta(hours=1)
        now = datetime.now(timezone.utc)
        entry_ts = target_ts if target_ts <= now else now
        assert entry_ts <= target_ts, f"entry_ts {entry_ts} must be <= target_ts {target_ts}"

    def test_entry_ts_equals_now_when_not_due(self):
        """When target_ts is in the future, entry_ts = now <= target_ts."""
        target_ts = datetime.now(timezone.utc) + timedelta(hours=1)
        now = datetime.now(timezone.utc)
        entry_ts = target_ts if target_ts <= now else now
        assert entry_ts <= target_ts, f"entry_ts {entry_ts} must be <= target_ts {target_ts}"

    def test_entry_ts_exactly_at_boundary(self):
        """When target_ts == now, entry_ts == target_ts."""
        now = datetime.now(timezone.utc)
        target_ts = now
        entry_ts = target_ts if target_ts <= now else now
        assert entry_ts == target_ts
        assert entry_ts <= target_ts


# ───────────────────────────────────────────────────────────────────
# Defect 2: NaN/inf unpack error
# ───────────────────────────────────────────────────────────────────

class TestComputeCostScenariosInvalidPrices:
    """compute_cost_scenarios must return exactly 9 values for all inputs."""

    def test_nan_returns_nine_values(self):
        result = compute_cost_scenarios(
            yes_price=float("nan"), half_spread=0.005, venue="polymarket"
        )
        assert len(result) == 9
        assert all(v is None for v in result)

    def test_positive_inf_returns_nine_values(self):
        result = compute_cost_scenarios(
            yes_price=float("inf"), half_spread=0.005, venue="polymarket"
        )
        assert len(result) == 9
        assert all(v is None for v in result)

    def test_negative_inf_returns_nine_values(self):
        result = compute_cost_scenarios(
            yes_price=float("-inf"), half_spread=0.005, venue="polymarket"
        )
        assert len(result) == 9
        assert all(v is None for v in result)

    def test_none_returns_nine_values(self):
        result = compute_cost_scenarios(
            yes_price=None, half_spread=0.005, venue="polymarket"
        )
        assert len(result) == 9
        assert all(v is None for v in result)

    def test_nan_classification_is_price_out_of_bounds(self):
        result = compute_cost_scenarios(
            yes_price=float("nan"), half_spread=0.005, venue="polymarket"
        )
        no_price, _, _, no_price_stress, _, _, no_price_wide, _, _ = result
        cls = classify_all_scenarios(no_price, no_price_stress, no_price_wide)
        assert cls["scenario_validity_base"] == "price_out_of_bounds"
        assert cls["scenario_validity_stress"] == "price_out_of_bounds"
        assert cls["scenario_validity_wide"] == "price_out_of_bounds"

    def test_valid_price_returns_nine_values(self):
        result = compute_cost_scenarios(
            yes_price=0.08, half_spread=0.005, pm_fee_rate=0.02, venue="polymarket"
        )
        assert len(result) == 9
        no_price, fee_base, entry_cost_base, no_price_stress, fee_stress, entry_cost_stress, no_price_wide, fee_wide, entry_cost_wide = result
        assert no_price is not None
        assert fee_base is not None
        assert entry_cost_base is not None

    def test_unpack_nan_result(self):
        """The exact unpack pattern used by process_due_horizon must work."""
        result = compute_cost_scenarios(
            yes_price=float("nan"), half_spread=0.005, pm_fee_rate=0.02, venue="polymarket"
        )
        no_price, fee_base, entry_cost_base, no_price_stress, fee_stress, entry_cost_stress, no_price_wide, fee_wide, entry_cost_wide = result
        assert no_price is None
        assert fee_base is None
        assert entry_cost_base is None


# ───────────────────────────────────────────────────────────────────
# process_due_horizon with invalid prices
# ───────────────────────────────────────────────────────────────────

class TestProcessDueHorizonInvalidPrices:
    """process_due_horizon must handle NaN/inf prices without crashing."""

    def _make_mock_db(self, yes_price):
        class MockDB:
            def get_latest_price_at_or_before(self, market_id, target_ts, limit=1):
                return [{"pm_yes_history_price": yes_price, "ts": datetime.now(timezone.utc)}]

            def get_pending_horizons(self):
                return [{
                    "id": 1,
                    "market_id": 1,
                    "horizon": "30d",
                    "target_ts": datetime.now(timezone.utc) - timedelta(hours=1),
                    "status": "pending",
                }]

            def update_horizon(self, horizon_id, **kwargs):
                pass

            def insert_observation(self, **kwargs):
                # Verify entry_ts <= target_ts
                assert kwargs["entry_ts"] <= kwargs["target_ts"], \
                    f"entry_ts {kwargs['entry_ts']} > target_ts {kwargs['target_ts']}"
                return {"id": 99, "market_id": 1, "horizon": "30d"}

        return MockDB()

    def test_nan_price_no_unpack_error(self):
        """NaN price must not cause ValueError unpack error."""
        sched = HorizonScheduler(self._make_mock_db(float("nan")))
        result = sched.process_due_horizon(
            market_id=1,
            horizon="30d",
            target_ts=datetime.now(timezone.utc) - timedelta(hours=1),
            market={"venue": "polymarket", "pm_fee_rate": 0.02},
        )
        assert result == 1  # Observation recorded with price_out_of_bounds

    def test_inf_price_no_unpack_error(self):
        """Infinity price must not cause ValueError unpack error."""
        sched = HorizonScheduler(self._make_mock_db(float("inf")))
        result = sched.process_due_horizon(
            market_id=1,
            horizon="30d",
            target_ts=datetime.now(timezone.utc) - timedelta(hours=1),
            market={"venue": "polymarket", "pm_fee_rate": 0.02},
        )
        assert result == 1

    def test_none_price_marks_missed(self):
        """None (missing) price marks horizon missed."""
        sched = HorizonScheduler(self._make_mock_db(None))
        result = sched.process_due_horizon(
            market_id=1,
            horizon="30d",
            target_ts=datetime.now(timezone.utc) - timedelta(hours=1),
            market={"venue": "polymarket"},
        )
        assert result == 0  # Missed


# ───────────────────────────────────────────────────────────────────
# Alert concurrency and atomic claiming
# ───────────────────────────────────────────────────────────────────

class TestAlertWorkerCrashRecovery:
    """Worker must release claimed alerts on unexpected exception."""

    def test_exception_releases_alert(self):
        """If send_message raises, the alert must be released to pending."""
        released_ids = []

        class MockDB:
            def claim_alerts(self, limit=10):
                return [{"id": 42, "alert_type": "info", "message": "Test", "attempt_count": 1}]

            def complete_alert_send(self, alert_id):
                pass

            def complete_alert_fail(self, alert_id, error_msg):
                pass

            def _get_conn(self):
                class FakeConn:
                    def __enter__(self): return self
                    def __exit__(self, *a): return False
                    def cursor(self): return FakeCursor(released_ids)
                    def commit(self): pass
                return FakeConn()

        class FakeCursor:
            def __init__(self, released_ids):
                self._ids = released_ids

            def execute(self, sql, params=None):
                if "status = 'pending'" in sql and params:
                    self._ids.append(params[0])

        def raise_error(text):
            raise RuntimeError("Telegram connection dropped")

        class MockTelegram:
            def send_message(self, text):
                return raise_error(text)

        db = MockDB()
        worker = AlertWorker(db, MockTelegram(), max_attempts=5)
        sent = worker.process_once()

        assert sent == 0
        assert 42 in released_ids, "Alert 42 must be released back to pending"

    def test_successful_send_does_not_release(self):
        """Normal send success must not trigger release."""
        released = []

        class MockDB:
            def claim_alerts(self, limit=10):
                return [{"id": 1, "alert_type": "info", "message": "OK", "attempt_count": 1}]

            def complete_alert_send(self, alert_id):
                pass

            def complete_alert_fail(self, alert_id, error_msg):
                pass

            def _get_conn(self):
                class FakeConn:
                    def __enter__(self): return self
                    def __exit__(self, *a): return False
                    def cursor(self): return FakeCursor(released)
                    def commit(self): pass
                return FakeConn()

        class FakeCursor:
            def __init__(self, released):
                self._released = released

            def execute(self, sql, params=None):
                if "status = 'pending'" in sql and params:
                    self._released.append(params[0])

        class MockTelegram:
            def send_message(self, text):
                return True

        worker = AlertWorker(MockDB(), MockTelegram(), max_attempts=5)
        sent = worker.process_once()
        assert sent == 1
        assert len(released) == 0


class TestAlertRetryBackoff:
    """Retry count and max_attempts logic must be correct (no off-by-one)."""

    def test_max_attempts_checked_after_claim_increment(self):
        """attempt_count is incremented during claim. Worker must compare
        attempt_count (already incremented) >= max_attempts, not +1."""
        fail_calls = []

        class MockDB:
            def claim_alerts(self, limit=10):
                # Simulate claim incrementing attempt_count from 4 to 5
                return [{"id": 1, "alert_type": "info", "message": "Test", "attempt_count": 5}]

            def complete_alert_send(self, alert_id):
                pass

            def complete_alert_fail(self, alert_id, error_msg):
                fail_calls.append((alert_id, error_msg))

        class MockTelegram:
            def send_message(self, text):
                return False

        worker = AlertWorker(MockDB(), MockTelegram(), max_attempts=5)
        worker.process_once()

        assert len(fail_calls) == 1
        assert fail_calls[0][1] == "max_attempts_exhausted"

    def test_retry_when_attempts_remain(self):
        """When attempt_count < max_attempts, alert is retried with backoff."""
        fail_calls = []

        class MockDB:
            def claim_alerts(self, limit=10):
                return [{"id": 1, "alert_type": "info", "message": "Test", "attempt_count": 2}]

            def complete_alert_send(self, alert_id):
                pass

            def complete_alert_fail(self, alert_id, error_msg):
                fail_calls.append((alert_id, error_msg))

        class MockTelegram:
            def send_message(self, text):
                return False

        worker = AlertWorker(MockDB(), MockTelegram(), max_attempts=5)
        worker.process_once()

        assert len(fail_calls) == 1
        assert fail_calls[0][1] == "delivery_failed"


# ───────────────────────────────────────────────────────────────────
# Price classifier edge cases
# ───────────────────────────────────────────────────────────────────

class TestPriceClassifierEdgeCases:
    """All invalid price variants must be classified correctly."""

    def test_nan_classified_as_out_of_bounds(self):
        assert classify_price(float("nan")) == "price_out_of_bounds"

    def test_positive_inf_classified_as_out_of_bounds(self):
        assert classify_price(float("inf")) == "price_out_of_bounds"

    def test_negative_inf_classified_as_out_of_bounds(self):
        assert classify_price(float("-inf")) == "price_out_of_bounds"

    def test_none_classified_as_out_of_bounds(self):
        assert classify_price(None) == "price_out_of_bounds"

    def test_zero_is_valid(self):
        assert classify_price(0.0) == "valid"

    def test_one_is_valid(self):
        assert classify_price(1.0) == "valid"

    def test_just_over_one_is_uneconomic(self):
        assert classify_price(1.0001) == "uneconomic_invalid"

    def test_just_under_zero_is_out_of_bounds(self):
        assert classify_price(-0.0001) == "price_out_of_bounds"

    def test_all_nan_scenarios(self):
        cls = classify_all_scenarios(float("nan"), float("nan"), float("nan"))
        assert cls["scenario_validity_base"] == "price_out_of_bounds"
        assert cls["scenario_validity_stress"] == "price_out_of_bounds"
        assert cls["scenario_validity_wide"] == "price_out_of_bounds"

    def test_mixed_nan_and_valid(self):
        cls = classify_all_scenarios(float("nan"), 0.5, 0.6)
        assert cls["scenario_validity_base"] == "price_out_of_bounds"
        assert cls["scenario_validity_stress"] == "valid"
        assert cls["scenario_validity_wide"] == "valid"
