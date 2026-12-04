"""Regression tests for bugs discovered during the comprehensive audit.

Covers:
- CLI MonitorBot initialization with correct config attributes
- AlertWorker method name corrections (complete_alert_fail, claim_alerts)
- HorizonScheduler.process_due_horizon existence and behavior
- Collector _safe_float volume parsing
- Gamma API list response handling in PolymarketCollector.fetch_prices
"""

import pytest
from datetime import datetime, timedelta, timezone

from pm_monitor.config import load_config
from pm_monitor.cli import MonitorBot
from pm_monitor.alerts.worker import AlertWorker
from pm_monitor.alerts.telegram import TelegramSender
from pm_monitor.core.horizon_scheduler import HorizonScheduler
from pm_monitor.collectors.polymarket import PolymarketCollector
from pm_monitor.collectors.kalshi import KalshiCollector
from pm_monitor.config import APIConfig, TelegramConfig, BotConfig


class TestCLIConfigIntegration:
    """Tests that the CLI uses correct config attributes (regression for config.bot / config.database bugs)."""

    def test_bot_config_has_db_not_database(self):
        """BotConfig must have 'db' attribute, not 'database'."""
        config = load_config()
        assert hasattr(config, "db"), "BotConfig must have 'db' attribute"
        assert not hasattr(config, "database"), "BotConfig must NOT have 'database' attribute"

    def test_bot_config_has_no_bot_attribute(self):
        """BotConfig itself IS the bot config — it must NOT have a 'bot' sub-attribute."""
        config = load_config()
        assert not hasattr(config, "bot"), "BotConfig must NOT have 'bot' attribute"

    def test_monitor_bot_init_accepts_botconfig(self):
        """MonitorBot must accept a BotConfig as the 4th argument."""
        config = load_config()

        class MockDB:
            pass

        bot = MonitorBot(MockDB(), config.api, config.telegram, config)
        assert bot.bot_config is config
        assert bot.api_config is config.api
        assert bot.telegram_config is config.telegram

    def test_database_ops_accepts_config_db(self):
        """DatabaseOps must be constructed with config.db, not config.database."""
        from pm_monitor.db import DatabaseOps
        config = load_config()
        ops = DatabaseOps(config.db)
        assert ops._config is config.db


class TestAlertWorkerMethodNames:
    """Tests that AlertWorker uses correct DatabaseOps method names (regression for fail_alert bug)."""

    def test_worker_uses_complete_alert_fail(self):
        """AlertWorker must call complete_alert_fail, not fail_alert."""
        class MockDB:
            def __init__(self):
                self.calls = []

            def claim_alerts(self, limit=10):
                return [{"id": 1, "alert_type": "info", "message": "Test", "attempt_count": 0}]

            def complete_alert_send(self, alert_id):
                self.calls.append(("send", alert_id))

            def complete_alert_fail(self, alert_id, error_msg):
                self.calls.append(("fail", alert_id, error_msg))
                return {"id": alert_id, "status": "pending"}

        class MockTelegram:
            def send_message(self, text):
                return False

        db = MockDB()
        worker = AlertWorker(db, MockTelegram(), max_attempts=5)
        worker.process_once()

        assert any(call[0] == "fail" and call[2] == "delivery_failed" for call in db.calls)
        assert not any(hasattr(db, "fail_alert") for _ in [0])  # fail_alert should not exist

    def test_worker_uses_claim_alerts_batch(self):
        """AlertWorker must call claim_alerts(limit=10), not claim_alert per alert."""
        claimed_limit = None

        class MockDB:
            def claim_alerts(self, limit=10):
                nonlocal claimed_limit
                claimed_limit = limit
                return []

            def complete_alert_send(self, alert_id):
                pass

            def complete_alert_fail(self, alert_id, error_msg):
                pass

        class MockTelegram:
            def send_message(self, text):
                return True

        worker = AlertWorker(MockDB(), MockTelegram(), max_attempts=5)
        worker.process_once()
        assert claimed_limit == 10


class TestHorizonSchedulerProcessDueHorizon:
    """Tests that process_due_horizon exists and works (regression for missing method)."""

    def test_process_due_horizon_exists(self):
        """HorizonScheduler must have process_due_horizon method."""
        sched = HorizonScheduler(None)
        assert hasattr(sched, "process_due_horizon"), "process_due_horizon method must exist"

    def test_process_due_horizon_no_price_marks_missed(self):
        """process_due_horizon should mark horizon missed when no price data exists."""
        class MockDB:
            def get_latest_price_at_or_before(self, market_id, target_ts, limit=100):
                return []  # No price data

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

        sched = HorizonScheduler(MockDB())
        result = sched.process_due_horizon(
            market_id=1,
            horizon="30d",
            target_ts=datetime.now(timezone.utc) - timedelta(hours=1),
            market={"venue": "polymarket"},
        )
        assert result == 0  # No observation recorded

    def test_process_due_horizon_with_price_records_observation(self):
        """process_due_horizon should record an observation when price data exists."""
        class MockDB:
            def get_latest_price_at_or_before(self, market_id, target_ts, limit=100):
                return [{"pm_yes_history_price": 0.08, "ts": datetime.now(timezone.utc)}]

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
                return {"id": 99, "market_id": 1, "horizon": "30d"}

        sched = HorizonScheduler(MockDB())
        result = sched.process_due_horizon(
            market_id=1,
            horizon="30d",
            target_ts=datetime.now(timezone.utc) - timedelta(hours=1),
            market={"venue": "polymarket", "pm_fee_rate": 0.02},
        )
        assert result == 1  # Observation recorded


class TestCollectorSafeFloat:
    """Tests _safe_float volume parsing (regression for ValueError on non-numeric volume)."""

    def test_pm_safe_float_valid(self):
        pm = PolymarketCollector(APIConfig())
        assert pm._safe_float("1000.5") == 1000.5
        assert pm._safe_float(1000) == 1000.0

    def test_pm_safe_float_invalid(self):
        pm = PolymarketCollector(APIConfig())
        assert pm._safe_float("not-a-number") == 0.0
        assert pm._safe_float(None) == 0.0
        assert pm._safe_float("") == 0.0

    def test_kalshi_safe_float_valid(self):
        kx = KalshiCollector(APIConfig())
        assert kx._safe_float("2000.0") == 2000.0
        assert kx._safe_float(2000) == 2000.0

    def test_kalshi_safe_float_invalid(self):
        kx = KalshiCollector(APIConfig())
        assert kx._safe_float("invalid") == 0.0
        assert kx._safe_float(None) == 0.0


class TestGammaAPIListResponse:
    """Tests Gamma API list response handling in PolymarketCollector.fetch_prices (regression)."""

    def test_fetch_prices_handles_list_response(self, monkeypatch):
        """fetch_prices should handle Gamma API returning a list instead of a single dict."""
        pm = PolymarketCollector(APIConfig())

        # Mock _get to return a list (Gamma API behavior)
        def mock_get(url, params=None):
            if "markets/" in url and "prices-history" not in url:
                # Market detail endpoint returns a list
                return [{
                    "outcomes": '["Yes", "No"]',
                    "clobTokenIds": '["token-yes", "token-no"]',
                }]
            if "prices-history" in url:
                return [{"t": 1234567890, "p": "0.55"}]
            return {}

        monkeypatch.setattr(pm, "_get", mock_get)
        result = pm.fetch_prices("test-market-id")
        assert result is not None
        assert result["yes_price"] == 0.55

    def test_fetch_prices_handles_empty_list(self, monkeypatch):
        """fetch_prices should return None for empty list response."""
        pm = PolymarketCollector(APIConfig())

        def mock_get(url, params=None):
            if "markets/" in url and "prices-history" not in url:
                return []
            return {}

        monkeypatch.setattr(pm, "_get", mock_get)
        result = pm.fetch_prices("test-market-id")
        assert result is None
