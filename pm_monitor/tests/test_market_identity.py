"""Tests for market identity — PM token mapping and Kalshi binary validation."""

import pytest

from pm_monitor.core.market_identity import map_pm_outcome_tokens, is_kalshi_binary


class TestMapPMOutcomeTokens:
    """Tests for Polymarket outcome/token mapping (R5.1/R5.2 rules)."""

    def test_standard_yes_no(self):
        result = map_pm_outcome_tokens(
            '["Yes", "No"]',
            '["1111111111", "2222222222"]'
        )
        assert result["yes_token_id"] == "1111111111"
        assert result["no_token_id"] == "2222222222"

    def test_case_insensitive_yes(self):
        result = map_pm_outcome_tokens(
            '["YES", "no"]',
            '["111", "222"]'
        )
        assert result["yes_token_id"] == "111"
        assert result["no_token_id"] == "222"

    def test_extra_whitespace_normalized(self):
        result = map_pm_outcome_tokens(
            '["  Yes  ", "  No  "]',
            '["  111  ", "  222  "]'
        )
        assert result["yes_token_id"] == "111"
        assert result["no_token_id"] == "222"

    def test_reject_none_outcomes(self):
        with pytest.raises(ValueError):
            map_pm_outcome_tokens(None, '["111", "222"]')

    def test_reject_bool_outcomes(self):
        with pytest.raises(ValueError):
            map_pm_outcome_tokens(True, '["111", "222"]')

    def test_reject_dict_outcomes(self):
        with pytest.raises(ValueError):
            map_pm_outcome_tokens({"a": "b"}, '["111", "222"]')

    def test_reject_list_outcomes(self):
        with pytest.raises(ValueError):
            map_pm_outcome_tokens(["Yes", "No"], '["111", "222"]')

    def test_reject_none_tokens(self):
        with pytest.raises(ValueError):
            map_pm_outcome_tokens('["Yes", "No"]', None)

    def test_reject_bool_tokens(self):
        with pytest.raises(ValueError):
            map_pm_outcome_tokens('["Yes", "No"]', True)

    def test_reject_not_two_outcomes(self):
        with pytest.raises(ValueError):
            map_pm_outcome_tokens('["Yes"]', '["111"]')

    def test_reject_three_outcomes(self):
        with pytest.raises(ValueError):
            map_pm_outcome_tokens(
                '["Yes", "No", "Maybe"]',
                '["111", "222", "333"]'
            )

    def test_reject_duplicate_tokens(self):
        with pytest.raises(ValueError):
            map_pm_outcome_tokens(
                '["Yes", "No"]',
                '["111", "111"]'
            )

    def test_reject_missing_yes(self):
        with pytest.raises(ValueError):
            map_pm_outcome_tokens(
                '["No", "Maybe"]',
                '["111", "222"]'
            )

    def test_reject_missing_no(self):
        with pytest.raises(ValueError):
            map_pm_outcome_tokens(
                '["Yes", "Maybe"]',
                '["111", "222"]'
            )

    def test_reject_empty_token_ids(self):
        with pytest.raises(ValueError):
            map_pm_outcome_tokens(
                '["Yes", "No"]',
                '["", "222"]'
            )

    def test_returns_normalized_ids(self):
        result = map_pm_outcome_tokens(
            '["Yes", "No"]',
            '["  token1  ", "  token2  "]'
        )
        assert result["yes_token_id"] == "token1"
        assert result["no_token_id"] == "token2"


class TestIsKalshiBinary:
    """Tests for Kalshi binary market validation."""

    def test_valid_binary(self):
        market = {
            "yes_sub": "Yes",
            "no_sub": "No",
            "yes_bid": 0.5,
        }
        assert is_kalshi_binary(market) is True

    def test_missing_yes_sub(self):
        market = {"no_sub": "No", "yes_bid": 0.5}
        assert is_kalshi_binary(market) is False

    def test_missing_no_sub(self):
        market = {"yes_sub": "Yes", "yes_bid": 0.5}
        assert is_kalshi_binary(market) is False

    def test_empty_dict(self):
        assert is_kalshi_binary({}) is False

    def test_none_input(self):
        assert is_kalshi_binary(None) is False

    def test_non_binary_with_multiple_outcomes(self):
        market = {
            "yes_sub": "Yes",
            "no_sub": "No",
            "extra": "More",
            "yes_bid": 0.5,
        }
        # Should still be valid binary if yes_sub and no_sub are present
        assert is_kalshi_binary(market) is True
