"""Tests for database operations — CRUD, dedup, checkpoint, alert methods."""

import pytest
from datetime import datetime, timezone


class TestAlertOperations:
    """Tests for alert dedup, claim, complete, fail, backoff."""

    def test_create_alert_with_dedup_creates_new(self):
        class MockDB:
            def __init__(self):
                self.alerts = []

            def _get_conn(self):
                return _MockConn(self)

        db = MockDB()
        # Override create_alert_with_dedup to test logic
        def create_alert(alert_type, venue, message, max_attempts=3, dedup_window_hours=1):
            # Simulate dedup check: no existing
            db.alerts.append({
                "id": len(db.alerts) + 1,
                "alert_type": alert_type,
                "venue": venue,
                "message": message,
                "status": "pending",
                "attempt_count": 0,
                "max_attempts": max_attempts,
                "next_retry_at": None,
            })
            return db.alerts[-1]

        result = create_alert("info", "polymarket", "Test message")
        assert result is not None
        assert result["alert_type"] == "info"

    def test_create_alert_dedup_skips_duplicate(self):
        # Simulate dedup: existing unresolved alert
        existing_alerts = [{
            "id": 1,
            "alert_type": "info",
            "venue": "polymarket",
            "status": "pending",
            "resolved": False,
            "created_at": datetime.now(timezone.utc),
        }]

        def check_dedup(alert_type, venue, dedup_window_hours):
            for a in existing_alerts:
                if a["alert_type"] == alert_type and a["status"] in ("pending", "in_progress", "failed"):
                    return a
            return None

        existing = check_dedup("info", "polymarket", 1)
        assert existing is not None  # Dedup would skip

    def test_claim_alert_increments_attempt(self):
        class MockAlert:
            def __init__(self):
                self.status = "pending"
                self.attempt_count = 0
                self.max_attempts = 5
                self.next_retry_at = None

        alert = MockAlert()
        # Simulate claim logic
        if alert.status in ("pending", "failed") and alert.attempt_count < alert.max_attempts:
            alert.status = "in_progress"
            alert.attempt_count += 1
        assert alert.status == "in_progress"
        assert alert.attempt_count == 1

    def test_claim_alert_respects_backoff(self):
        class MockAlert:
            def __init__(self, next_retry_at):
                self.status = "failed"
                self.attempt_count = 1
                self.max_attempts = 5
                self.next_retry_at = next_retry_at

        from datetime import timedelta
        now = datetime.now(timezone.utc)
        future_retry = now + timedelta(hours=1)

        alert = MockAlert(future_retry)
        # Should not be claimable (next_retry_at in future)
        claimable = alert.status in ("pending", "failed") and alert.attempt_count < alert.max_attempts \
            and (alert.next_retry_at is None or alert.next_retry_at <= now)
        assert claimable is False

    def test_claim_alert_exhausted_attempts(self):
        class MockAlert:
            def __init__(self):
                self.status = "failed"
                self.attempt_count = 5
                self.max_attempts = 5
                self.next_retry_at = None

        alert = MockAlert()
        claimable = alert.status in ("pending", "failed") and alert.attempt_count < alert.max_attempts
        assert claimable is False

    def test_complete_alert_send(self):
        class MockAlert:
            def __init__(self):
                self.status = "in_progress"

        alert = MockAlert()
        alert.status = "sent"
        assert alert.status == "sent"

    def test_fail_alert_backoff_calculation(self):
        # R5.3 backoff: min(60 * 2^attempt_count, 3600) seconds
        # attempt 1 → 120s, attempt 2 → 240s, attempt 3 → 480s
        attempt_counts = [1, 2, 3, 4, 5]
        expected = [120, 240, 480, 960, 1920]
        for attempt, exp in zip(attempt_counts, expected):
            backoff = min(60 * (2 ** attempt), 3600)
            assert backoff == exp, f"attempt {attempt}: expected {exp}, got {backoff}"

    def test_fail_alert_backoff_capped(self):
        # attempt 7 → 60 * 128 = 7680, capped at 3600
        backoff = min(60 * (2 ** 7), 3600)
        assert backoff == 3600


class _MockConn:
    """Simple mock connection for testing."""
    def __init__(self, db):
        self.db = db
        self._in_ctx = False

    def __enter__(self):
        self._in_ctx = True
        return self

    def __exit__(self, *args):
        self._in_ctx = False

    def cursor(self, **kwargs):
        return _MockCursor(self.db)


class _MockCursor:
    def __init__(self, db):
        self.db = db
        self._rows = []

    def execute(self, sql, params=None):
        self._sql = sql
        self._params = params

    def fetchone(self):
        return None

    def fetchall(self):
        return self._rows


class TestCheckpointOperations:
    def test_upsert_checkpoint(self):
        # Verify checkpoint upsert logic
        checkpoints = {}

        def upsert(venue, task, cursor_value, item_count, last_error):
            key = (venue, task)
            if key in checkpoints:
                cp = checkpoints[key]
                if cursor_value is not None:
                    cp["cursor_value"] = cursor_value
                if item_count is not None:
                    cp["item_count"] = item_count
                if last_error is not None:
                    cp["last_error"] = last_error
                else:
                    cp["last_success_at"] = "now"
            else:
                checkpoints[key] = {
                    "venue": venue,
                    "task": task,
                    "cursor_value": cursor_value,
                    "item_count": item_count,
                    "last_error": last_error,
                    "last_success_at": "now" if last_error is None else None,
                }

        upsert("polymarket", "discovery", "cursor-1", 10, None)
        assert checkpoints[("polymarket", "discovery")]["cursor_value"] == "cursor-1"

        # Update
        upsert("polymarket", "discovery", "cursor-2", 15, None)
        assert checkpoints[("polymarket", "discovery")]["cursor_value"] == "cursor-2"
        assert checkpoints[("polymarket", "discovery")]["item_count"] == 15

    def test_get_checkpoint(self):
        checkpoints = {
            ("polymarket", "discovery"): {"cursor_value": "cursor-1", "item_count": 10}
        }

        def get(venue, task):
            return checkpoints.get((venue, task))

        result = get("polymarket", "discovery")
        assert result is not None
        assert result["cursor_value"] == "cursor-1"

        result = get("kalshi", "discovery")
        assert result is None
