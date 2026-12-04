"""Tests for close-time change detection."""

from datetime import datetime, timedelta, timezone

import pytest

from pm_monitor.core.close_time import detect_close_time_change


class TestDetectCloseTimeChange:
    def test_detects_change(self):
        class MockDB:
            def __init__(self):
                self.events = []
                self.updates = []
                self.horizon_recalcs = []

            def get_market_by_id(self, market_id):
                return {"close_time_discovered": datetime.now(timezone.utc) - timedelta(days=1)}

            def insert_status_event(self, **kwargs):
                self.events.append(kwargs)
                return len(self.events)

            def update_market(self, **kwargs):
                self.updates.append(kwargs)

            def get_pending_horizons(self):
                return []

            def insert_horizon(self, **kwargs):
                self.horizon_recalcs.append(kwargs)
                return {"id": 1}

        db = MockDB()
        new_close = datetime.now(timezone.utc) + timedelta(days=10)
        result = detect_close_time_change(db, 1, new_close)
        assert result is True
        assert len(db.events) == 1
        assert db.events[0]["event_type"] == "close_time_change"
        assert len(db.updates) == 1

    def test_no_change_when_same(self):
        fixed_close = datetime.now(timezone.utc) + timedelta(days=10)

        class MockDB:
            def __init__(self):
                self.events = []
                self.updates = []

            def get_market_by_id(self, market_id):
                return {"close_time_discovered": fixed_close}

            def insert_status_event(self, **kwargs):
                self.events.append(kwargs)
                return 1

            def update_market(self, **kwargs):
                self.updates.append(kwargs)

            def get_pending_horizons(self):
                return []

            def insert_horizon(self, **kwargs):
                return {"id": 1}

        db = MockDB()
        result = detect_close_time_change(db, 1, fixed_close)
        assert result is False

    def test_uses_provided_old_close_time(self):
        class MockDB:
            def __init__(self):
                self.events = []
                self.updates = []

            def get_market_by_id(self, market_id):
                return None  # Should not be called

            def insert_status_event(self, **kwargs):
                self.events.append(kwargs)
                return 1

            def update_market(self, **kwargs):
                self.updates.append(kwargs)

            def get_pending_horizons(self):
                return []

            def insert_horizon(self, **kwargs):
                return {"id": 1}

        db = MockDB()
        old = datetime.now(timezone.utc) - timedelta(days=5)
        new = datetime.now(timezone.utc) + timedelta(days=5)
        result = detect_close_time_change(db, 1, new, old)
        assert result is True
        assert len(db.events) == 1
