"""Tests for price classification (R5.4 rules)."""

import math
import pytest

from pm_monitor.core.price_classifier import classify_price, classify_all_scenarios


class TestClassifyPrice:
    """Tests for classify_price — R5.4 classification rules."""

    def test_null_price_is_price_out_of_bounds(self):
        assert classify_price(None) == "price_out_of_bounds"

    def test_zero_is_valid(self):
        assert classify_price(0.0) == "valid"

    def test_one_is_valid(self):
        assert classify_price(1.0) == "valid"

    def test_mid_range_is_valid(self):
        assert classify_price(0.5) == "valid"

    def test_value_just_under_one_is_valid(self):
        assert classify_price(0.999) == "valid"

    def test_value_just_over_zero_is_valid(self):
        assert classify_price(0.001) == "valid"

    def test_negative_is_price_out_of_bounds(self):
        assert classify_price(-0.1) == "price_out_of_bounds"

    def test_value_over_one_is_uneconomic_invalid(self):
        assert classify_price(1.01) == "uneconomic_invalid"

    def test_two_is_uneconomic_invalid(self):
        assert classify_price(2.0) == "uneconomic_invalid"

    def test_nan_is_price_out_of_bounds(self):
        assert classify_price(float("nan")) == "price_out_of_bounds"

    def test_positive_infinity_is_price_out_of_bounds(self):
        assert classify_price(float("inf")) == "price_out_of_bounds"

    def test_negative_infinity_is_price_out_of_bounds(self):
        assert classify_price(float("-inf")) == "price_out_of_bounds"


class TestClassifyAllScenarios:
    """Tests for classify_all_scenarios — all three scenarios independently."""

    def test_all_valid(self):
        result = classify_all_scenarios(0.5, 0.5, 0.5)
        assert result == {
            "scenario_validity_base": "valid",
            "scenario_validity_stress": "valid",
            "scenario_validity_wide": "valid",
        }

    def test_all_null(self):
        result = classify_all_scenarios(None, None, None)
        assert result == {
            "scenario_validity_base": "price_out_of_bounds",
            "scenario_validity_stress": "price_out_of_bounds",
            "scenario_validity_wide": "price_out_of_bounds",
        }

    def test_mixed_validity(self):
        # Base valid, stress >1, wide negative
        result = classify_all_scenarios(0.5, 1.5, -0.2)
        assert result == {
            "scenario_validity_base": "valid",
            "scenario_validity_stress": "uneconomic_invalid",
            "scenario_validity_wide": "price_out_of_bounds",
        }

    def test_base_nan(self):
        result = classify_all_scenarios(float("nan"), 0.5, 0.5)
        assert result["scenario_validity_base"] == "price_out_of_bounds"

    def test_stress_inf(self):
        result = classify_all_scenarios(0.5, float("inf"), 0.5)
        assert result["scenario_validity_stress"] == "price_out_of_bounds"

    def test_wide_negative_infinity(self):
        result = classify_all_scenarios(0.5, 0.5, float("-inf"))
        assert result["scenario_validity_wide"] == "price_out_of_bounds"

    def test_boundary_zero_valid(self):
        result = classify_all_scenarios(0.0, 0.0, 0.0)
        assert result == {
            "scenario_validity_base": "valid",
            "scenario_validity_stress": "valid",
            "scenario_validity_wide": "valid",
        }

    def test_boundary_one_valid(self):
        result = classify_all_scenarios(1.0, 1.0, 1.0)
        assert result == {
            "scenario_validity_base": "valid",
            "scenario_validity_stress": "valid",
            "scenario_validity_wide": "valid",
        }

    def test_just_over_one_uneconomic(self):
        result = classify_all_scenarios(1.001, 1.001, 1.001)
        assert result == {
            "scenario_validity_base": "uneconomic_invalid",
            "scenario_validity_stress": "uneconomic_invalid",
            "scenario_validity_wide": "uneconomic_invalid",
        }

    def test_just_under_zero_out_of_bounds(self):
        result = classify_all_scenarios(-0.001, -0.001, -0.001)
        assert result == {
            "scenario_validity_base": "price_out_of_bounds",
            "scenario_validity_stress": "price_out_of_bounds",
            "scenario_validity_wide": "price_out_of_bounds",
        }
