"""Tests for resolution tracking and P&L calculation."""

from datetime import datetime, timedelta, timezone

import pytest

from pm_monitor.core.resolution import resolve_observation, check_unresolved_observations
from pm_monitor.core.cost_scenarios import compute_pnl


class TestResolveObservation:
    def test_resolves_valid_observation(self):
        class MockDB:
            def __init__(self):
                self.resolutions = []
                self.market_updates = []
                self.events = []

            def get_observations_by_id(self, obs_id):
                return {
                    "id": obs_id,
                    "market_id": 1,
                    "entry_ts": datetime.now(timezone.utc) - timedelta(days=30),
                    "no_price": 0.45,
                    "fee_base": 0.01,
                    "no_price_stress": 0.46,
                    "fee_stress": 0.02,
                    "no_price_wide": 0.47,
                    "fee_wide": 0.01,
                    "scenario_validity_base": "valid",
                    "scenario_validity_stress": "valid",
                    "scenario_validity_wide": "valid",
                }

            def insert_resolution(self, **kwargs):
                self.resolutions.append(kwargs)
                return kwargs

            def update_market(self, **kwargs):
                self.market_updates.append(kwargs)

            def insert_status_event(self, **kwargs):
                self.events.append(kwargs)
                return 1

        db = MockDB()
        result = resolve_observation(
            db=db,
            observation_id=1,
            outcome="yes",
            payoff=1.0,
            contractual_close_ts=datetime.now(timezone.utc),
        )
        assert result is not None
        assert len(db.resolutions) == 1
        res = db.resolutions[0]
        # P&L: payoff - no_price - fee
        assert abs(res["net_pnl_base"] - (1.0 - 0.45 - 0.01)) < 1e-10
        assert abs(res["net_pnl_stress"] - (1.0 - 0.46 - 0.02)) < 1e-10
        assert abs(res["net_pnl_wide"] - (1.0 - 0.47 - 0.01)) < 1e-10
        # Market updated to resolved
        assert db.market_updates[0]["status"] == "resolved"

    def test_invalid_base_price_excluded_from_pnl(self):
        class MockDB:
            def __init__(self):
                self.resolutions = []
                self.market_updates = []
                self.events = []

            def get_observations_by_id(self, obs_id):
                return {
                    "id": obs_id,
                    "market_id": 1,
                    "entry_ts": datetime.now(timezone.utc) - timedelta(days=30),
                    "no_price": 1.5,  # Invalid: >1
                    "fee_base": 0.01,
                    "no_price_stress": 0.46,
                    "fee_stress": 0.02,
                    "no_price_wide": 0.47,
                    "fee_wide": 0.01,
                    "scenario_validity_base": "uneconomic_invalid",
                    "scenario_validity_stress": "valid",
                    "scenario_validity_wide": "valid",
                }

            def insert_resolution(self, **kwargs):
                self.resolutions.append(kwargs)
                return kwargs

            def update_market(self, **kwargs):
                self.market_updates.append(kwargs)

            def insert_status_event(self, **kwargs):
                self.events.append(kwargs)
                return 1

        db = MockDB()
        result = resolve_observation(
            db=db,
            observation_id=1,
            outcome="yes",
            payoff=1.0,
            contractual_close_ts=datetime.now(timezone.utc),
        )
        assert result is not None
        res = db.resolutions[0]
        # Base P&L should be 0.0 (invalid scenario excluded)
        assert abs(res["net_pnl_base"] - 0.0) < 1e-10
        # Stress and wide should be computed
        assert abs(res["net_pnl_stress"] - (1.0 - 0.46 - 0.02)) < 1e-10
        assert abs(res["net_pnl_wide"] - (1.0 - 0.47 - 0.01)) < 1e-10

    def test_all_invalid_prices(self):
        class MockDB:
            def __init__(self):
                self.resolutions = []
                self.market_updates = []
                self.events = []

            def get_observations_by_id(self, obs_id):
                return {
                    "id": obs_id,
                    "market_id": 1,
                    "entry_ts": datetime.now(timezone.utc) - timedelta(days=30),
                    "no_price": None,
                    "fee_base": None,
                    "no_price_stress": None,
                    "fee_stress": None,
                    "no_price_wide": None,
                    "fee_wide": None,
                    "scenario_validity_base": "price_out_of_bounds",
                    "scenario_validity_stress": "price_out_of_bounds",
                    "scenario_validity_wide": "price_out_of_bounds",
                }

            def insert_resolution(self, **kwargs):
                self.resolutions.append(kwargs)
                return kwargs

            def update_market(self, **kwargs):
                self.market_updates.append(kwargs)

            def insert_status_event(self, **kwargs):
                self.events.append(kwargs)
                return 1

        db = MockDB()
        result = resolve_observation(
            db=db,
            observation_id=1,
            outcome="yes",
            payoff=1.0,
            contractual_close_ts=datetime.now(timezone.utc),
        )
        assert result is not None
        res = db.resolutions[0]
        # All P&L should be 0.0
        assert abs(res["net_pnl_base"] - 0.0) < 1e-10
        assert abs(res["net_pnl_stress"] - 0.0) < 1e-10
        assert abs(res["net_pnl_wide"] - 0.0) < 1e-10

    def test_observation_not_found(self):
        class MockDB:
            def get_observations_by_id(self, obs_id):
                return None

        db = MockDB()
        result = resolve_observation(
            db=db,
            observation_id=999,
            outcome="yes",
            payoff=1.0,
            contractual_close_ts=datetime.now(timezone.utc),
        )
        assert result is None


class TestCheckUnresolvedObservations:
    def test_finds_unresolved(self):
        class MockDB:
            def __init__(self):
                self.updates = []

            def get_unresolved_observations(self, now):
                return [{
                    "id": 1,
                    "market_id": 1,
                    "close_time_current": now - timedelta(hours=1),
                }]

            def update_market(self, **kwargs):
                self.updates.append(kwargs)

        db = MockDB()
        unresolved = check_unresolved_observations(db)
        assert len(unresolved) == 1
        assert len(db.updates) == 1
        assert db.updates[0]["resolution_retry_count"] == 1

    def test_no_unresolved(self):
        class MockDB:
            def get_unresolved_observations(self, now):
                return []

            def update_market(self, **kwargs):
                pass

        db = MockDB()
        unresolved = check_unresolved_observations(db)
        assert len(unresolved) == 0
