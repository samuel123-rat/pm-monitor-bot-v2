"""Tests for cost scenario calculations — frozen fee formulas."""

import math
import pytest

from pm_monitor.core.cost_scenarios import (
    pm_fee, kalshi_fee, compute_cost_scenarios, compute_pnl,
)


class TestPMFee:
    def test_basic_fee(self):
        fee = pm_fee(1.0, 0.02, 0.5)
        raw = 1.0 * 0.02 * 0.5 * 0.5
        assert abs(fee - round(raw, 5)) < 1e-10

    def test_fee_at_zero_price(self):
        fee = pm_fee(1.0, 0.02, 0.0)
        assert abs(fee - 0.0) < 1e-10

    def test_fee_at_one_price(self):
        fee = pm_fee(1.0, 0.02, 1.0)
        assert abs(fee - 0.0) < 1e-10

    def test_fee_rounds_half_up(self):
        # raw = 1.0 * 0.02 * 0.3 * 0.7 = 0.0042 → 0.00420
        fee = pm_fee(1.0, 0.02, 0.3)
        raw = 1.0 * 0.02 * 0.3 * 0.7
        assert abs(fee - round(raw, 5)) < 1e-10


class TestKalshiFee:
    def test_basic_fee(self):
        fee = kalshi_fee(1.0, 0.5)
        raw = 0.07 * 1.0 * 0.5 * 0.5
        expected = math.ceil(raw * 100) / 100.0
        assert abs(fee - expected) < 1e-10

    def test_fee_at_zero_price(self):
        fee = kalshi_fee(1.0, 0.0)
        assert abs(fee - 0.0) < 1e-10

    def test_fee_rounds_up(self):
        # raw = 0.07 * 1.0 * 0.3 * 0.7 = 0.0147 → ceil to 0.02
        fee = kalshi_fee(1.0, 0.3)
        raw = 0.07 * 1.0 * 0.3 * 0.7
        expected = math.ceil(raw * 100) / 100.0
        assert abs(fee - expected) < 1e-10


class TestComputeCostScenarios:
    def test_pm_base_stress_wide(self):
        result = compute_cost_scenarios(
            yes_price=0.5, half_spread=0.01,
            pm_fee_rate=0.02, venue="polymarket",
        )
        no_price, fee_base, entry_base, no_stress, fee_stress, entry_stress, no_wide, fee_wide, entry_wide = result

        # Base: 1 - 0.5 + 0.01 = 0.51
        assert abs(no_price - 0.51) < 1e-10
        # Stress: 1 - 0.5 + 2*0.01 = 0.52
        assert abs(no_stress - 0.52) < 1e-10
        # Wide: 1 - 0.5 + 3*0.01 = 0.53
        assert abs(no_wide - 0.53) < 1e-10
        # Fees
        expected_fee = pm_fee(1.0, 0.02, 0.5)
        assert abs(fee_base - expected_fee) < 1e-10
        assert abs(fee_stress - expected_fee * 2) < 1e-10
        assert abs(fee_wide - expected_fee) < 1e-10
        # Entry costs
        assert abs(entry_base - (0.51 + expected_fee)) < 1e-10
        assert abs(entry_stress - (0.52 + expected_fee * 2)) < 1e-10
        assert abs(entry_wide - (0.53 + expected_fee)) < 1e-10

    def test_kalshi_scenarios(self):
        result = compute_cost_scenarios(
            yes_price=0.6, half_spread=0.01, venue="kalshi",
        )
        no_price, fee_base, entry_base, no_stress, fee_stress, entry_stress, no_wide, fee_wide, entry_wide = result

        # Kalshi: NO_ask = 1 - yes_bid = 1 - 0.6 = 0.4
        assert abs(no_price - 0.4) < 1e-10
        assert abs(no_stress - 0.4) < 1e-10
        assert abs(no_wide - 0.4) < 1e-10
        # Fees
        expected_fee = kalshi_fee(1.0, 0.6)
        assert abs(fee_base - expected_fee) < 1e-10
        assert abs(fee_stress - expected_fee * 2) < 1e-10
        assert abs(fee_wide - expected_fee) < 1e-10

    def test_nan_yes_price(self):
        result = compute_cost_scenarios(float("nan"), 0.01, venue="polymarket")
        assert all(v is None for v in result)

    def test_none_yes_price(self):
        result = compute_cost_scenarios(None, 0.01, venue="polymarket")
        assert all(v is None for v in result)

    def test_invalid_venue(self):
        with pytest.raises(ValueError):
            compute_cost_scenarios(0.5, 0.01, venue="unknown")

    def test_returns_nine_values(self):
        result = compute_cost_scenarios(0.5, 0.01, pm_fee_rate=0.02, venue="polymarket")
        assert len(result) == 9


class TestComputePNL:
    def test_win_positive(self):
        pnl = compute_pnl(1.0, 0.4, 0.05)
        assert abs(pnl - 0.55) < 1e-10

    def test_loss_negative(self):
        pnl = compute_pnl(0.0, 0.4, 0.05)
        assert abs(pnl - (-0.45)) < 1e-10

    def test_break_even(self):
        pnl = compute_pnl(0.45, 0.4, 0.05)
        assert abs(pnl - 0.0) < 1e-10
