"""Tests for horizon scheduling — 30d/7d/24h scheduling and missed detection."""

from datetime import datetime, timedelta, timezone

import pytest

from pm_monitor.core.horizon_scheduler import HorizonScheduler


@pytest.fixture
def sample_close_time():
    return datetime.now(timezone.utc) + timedelta(days=35)


@pytest.fixture
def scheduler():
    # Use a mock DB that tracks calls
    class MockDB:
        def __init__(self):
            self.horizons_inserted = []
            self.horizons_updated = []

        def insert_horizon(self, **kwargs):
            self.horizons_inserted.append(kwargs)
            return {"id": len(self.horizons_inserted), **kwargs}

        def update_horizon(self, horizon_id, **kwargs):
            self.horizons_updated.append({"id": horizon_id, **kwargs})

        def get_pending_horizons(self):
            return []

    db = MockDB()
    return HorizonScheduler(db), db


class TestScheduleHorizons:
    def test_schedules_three_horizons(self, scheduler, sample_close_time):
        sched, db = scheduler
        sched.schedule_horizons(1, sample_close_time)
        assert len(db.horizons_inserted) == 3

    def test_horizon_types(self, scheduler, sample_close_time):
        sched, db = scheduler
        sched.schedule_horizons(1, sample_close_time)
        types = [h["horizon"] for h in db.horizons_inserted]
        assert "30d" in types
        assert "7d" in types
        assert "24h" in types

    def test_target_times_correct(self, scheduler, sample_close_time):
        sched, db = scheduler
        sched.schedule_horizons(1, sample_close_time)

        for h in db.horizons_inserted:
            if h["horizon"] == "30d":
                assert abs((h["target_ts"] - (sample_close_time - timedelta(days=30))).total_seconds()) < 1
            elif h["horizon"] == "7d":
                assert abs((h["target_ts"] - (sample_close_time - timedelta(days=7))).total_seconds()) < 1
            elif h["horizon"] == "24h":
                assert abs((h["target_ts"] - (sample_close_time - timedelta(hours=24))).total_seconds()) < 1

    def test_schedule_with_none_close_time(self, scheduler):
        sched, db = scheduler
        # Should handle None gracefully (no horizons)
        sched.schedule_horizons(1, None)
        assert len(db.horizons_inserted) == 0


class TestRecalculateHorizons:
    def test_recalculates_on_close_time_change(self, scheduler):
        sched, db = scheduler
        new_close = datetime.now(timezone.utc) + timedelta(days=40)
        sched.recalculate_horizons(1, new_close)
        # Should schedule new horizons
        assert len(db.horizons_inserted) == 3


class TestCheckMissedHorizons:
    def test_detects_missed(self):
        class MockDB:
            def __init__(self):
                self.updated = []

            def get_pending_horizons(self):
                return [{
                    "id": 1,
                    "market_id": 1,
                    "horizon": "30d",
                    "target_ts": datetime.now(timezone.utc) - timedelta(hours=1),
                    "status": "pending",
                }]

            def get_observations(self, market_id):
                return []

            def update_horizon(self, horizon_id, **kwargs):
                self.updated.append({"id": horizon_id, **kwargs})

        db = MockDB()
        sched = HorizonScheduler(db)
        missed = sched.check_missed_horizons()
        assert len(missed) == 1
        assert db.updated[0]["status"] == "missed"


class TestGetDueHorizons:
    def test_returns_due_horizons(self):
        class MockDB:
            def get_pending_horizons(self):
                return [{
                    "id": 1,
                    "market_id": 1,
                    "horizon": "30d",
                    "target_ts": datetime.now(timezone.utc) - timedelta(minutes=5),
                    "status": "pending",
                }]

        db = MockDB()
        sched = HorizonScheduler(db)
        due = sched.get_due_horizons()
        assert len(due) == 1
        assert due[0]["id"] == 1
