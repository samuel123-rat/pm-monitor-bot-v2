"""Tests for collector parsing and rate limiting."""

import pytest

from pm_monitor.collectors.polymarket import PolymarketCollector
from pm_monitor.collectors.kalshi import KalshiCollector
from pm_monitor.collectors.base import BaseCollector
from pm_monitor.config import APIConfig
from pm_monitor.utils.rate_limit import RateLimiter


class TestRateLimiter:
    def test_allows_under_limit(self):
        rl = RateLimiter(max_requests=5, window_seconds=60)
        for _ in range(5):
            assert rl.acquire() is True

    def test_blocks_over_limit(self):
        rl = RateLimiter(max_requests=2, window_seconds=60)
        assert rl.acquire() is True
        assert rl.acquire() is True
        assert rl.acquire() is False

    def test_window_slides(self):
        rl = RateLimiter(max_requests=2, window_seconds=0.1)
        assert rl.acquire() is True
        assert rl.acquire() is True
        assert rl.acquire() is False
        import time
        time.sleep(0.15)
        assert rl.acquire() is True


class TestPolymarketCollector:
    def test_parse_market_valid(self):
        config = APIConfig()
        collector = PolymarketCollector(config)

        raw = {
            "id": "12345",
            "conditionId": "cond-1",
            "outcomes": '["Yes", "No"]',
            "clobTokenIds": '["token-yes", "token-no"]',
            "endDate": "2026-12-31T23:59:59Z",
            "question": "Will X happen?",
            "category": "Politics",
            "volume": "1000000",
        }
        result = collector._parse_market(raw)
        assert result is not None
        assert result["venue"] == "polymarket"
        assert result["pm_gamma_market_id"] == "12345"
        assert result["pm_condition_id"] == "cond-1"
        assert result["pm_yes_token_id"] == "token-yes"
        assert result["pm_no_token_id"] == "token-no"
        assert result["title"] == "Will X happen?"

    def test_parse_market_invalid_outcomes(self):
        config = APIConfig()
        collector = PolymarketCollector(config)

        raw = {
            "id": "12345",
            "outcomes": '["Yes"]',
            "clobTokenIds": '["token-yes"]',
        }
        result = collector._parse_market(raw)
        assert result is None

    def test_parse_market_no_id(self):
        config = APIConfig()
        collector = PolymarketCollector(config)

        raw = {
            "outcomes": '["Yes", "No"]',
            "clobTokenIds": '["token-yes", "token-no"]',
        }
        result = collector._parse_market(raw)
        assert result is None

    def test_parse_market_missing_close_time(self):
        config = APIConfig()
        collector = PolymarketCollector(config)

        raw = {
            "id": "12345",
            "outcomes": '["Yes", "No"]',
            "clobTokenIds": '["token-yes", "token-no"]',
        }
        result = collector._parse_market(raw)
        assert result is not None
        assert result["close_time"] is None


class TestKalshiCollector:
    def test_parse_market_valid(self):
        config = APIConfig()
        collector = KalshiCollector(config)

        raw = {
            "ticker": "KXTEAM",
            "series_ticker": "KXTEAM",
            "title": "Will Team X win?",
            "yes_sub": "Yes",
            "no_sub": "No",
            "close_time": "2026-12-31T23:59:59Z",
            "volume": 500000,
        }
        result = collector._parse_market(raw)
        assert result is not None
        assert result["venue"] == "kalshi"
        assert result["kalshi_ticker"] == "KXTEAM"

    def test_parse_market_no_ticker(self):
        config = APIConfig()
        collector = KalshiCollector(config)

        raw = {
            "title": "No ticker",
            "yes_sub": "Yes",
            "no_sub": "No",
        }
        result = collector._parse_market(raw)
        assert result is None

    def test_parse_market_non_binary(self):
        config = APIConfig()
        collector = KalshiCollector(config)

        raw = {
            "ticker": "KXMULTI",
            "title": "Multi outcome",
            # No yes_sub/no_sub
        }
        result = collector._parse_market(raw)
        assert result is None


class TestBaseCollector:
    def test_abstract_methods(self):
        config = APIConfig()
        collector = BaseCollector(config)

        with pytest.raises(NotImplementedError):
            collector.discover_markets()

        with pytest.raises(NotImplementedError):
            collector.fetch_prices("123")
