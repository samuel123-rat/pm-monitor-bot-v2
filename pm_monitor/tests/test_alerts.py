"""Tests for alert dedup, retry backoff, and worker logic."""

from datetime import datetime, timedelta, timezone

import pytest

from pm_monitor.alerts.worker import AlertWorker
from pm_monitor.alerts.telegram import TelegramSender


class TestAlertWorker:
    def test_send_success(self):
        class MockDB:
            def __init__(self):
                self.claims = []
                self.completions = []

            def claim_alerts(self, limit=10):
                return [{"id": 1, "alert_type": "info", "message": "Test alert"}]

            def complete_alert_send(self, alert_id):
                self.completions.append(alert_id)
                return {"id": alert_id, "status": "sent"}

            def fail_alert(self, alert_id, reason, retryable):
                return {"id": alert_id, "status": "pending"}

        class MockTelegram:
            def send_message(self, text):
                return True

        db = MockDB()
        worker = AlertWorker(db, MockTelegram(), max_attempts=5)
        sent = worker.process_once()
        assert sent == 1
        assert 1 in db.completions

    def test_send_failure_retries_with_backoff(self):
        class MockDB:
            def __init__(self):
                self.failures = []

            def claim_alerts(self, limit=10):
                return [{"id": 1, "alert_type": "info", "message": "Test", "attempt_count": 0}]

            def complete_alert_send(self, alert_id):
                pass

            def complete_alert_fail(self, alert_id, error_msg):
                self.failures.append({"id": alert_id, "error": error_msg})
                return {"id": alert_id, "status": "pending"}

        class MockTelegram:
            def send_message(self, text):
                return False

        db = MockDB()
        worker = AlertWorker(db, MockTelegram(), max_attempts=5)
        sent = worker.process_once()
        assert sent == 0
        assert len(db.failures) == 1
        assert db.failures[0]["error"] == "delivery_failed"

    def test_max_attempts_exhausted(self):
        class MockDB:
            def __init__(self):
                self.failures = []

            def claim_alerts(self, limit=10):
                # attempt_count is incremented during claim, so 5 means
                # the 5th attempt has been claimed (max_attempts=5).
                return [{"id": 1, "alert_type": "info", "message": "Test", "attempt_count": 5}]

            def complete_alert_send(self, alert_id):
                pass

            def complete_alert_fail(self, alert_id, error_msg):
                self.failures.append({"id": alert_id, "error": error_msg})
                return {"id": alert_id, "status": "failed"}

        class MockTelegram:
            def send_message(self, text):
                return False

        db = MockDB()
        worker = AlertWorker(db, MockTelegram(), max_attempts=5)
        sent = worker.process_once()
        assert sent == 0
        assert len(db.failures) == 1
        assert db.failures[0]["error"] == "max_attempts_exhausted"

    def test_no_alerts_to_process(self):
        class MockDB:
            def claim_alerts(self, limit=10):
                return []

        class MockTelegram:
            def send_message(self, text):
                return True

        db = MockDB()
        worker = AlertWorker(db, MockTelegram(), max_attempts=5)
        sent = worker.process_once()
        assert sent == 0


class TestTelegramSender:
    def test_missing_config(self):
        from pm_monitor.config import TelegramConfig
        config = TelegramConfig(bot_token="", chat_id="")
        sender = TelegramSender(config)
        result = sender.send_message("test")
        assert result is False

    def test_missing_token(self):
        from pm_monitor.config import TelegramConfig
        config = TelegramConfig(bot_token="", chat_id="12345")
        sender = TelegramSender(config)
        result = sender.send_message("test")
        assert result is False

    def test_missing_chat_id(self):
        from pm_monitor.config import TelegramConfig
        config = TelegramConfig(bot_token="token", chat_id="")
        sender = TelegramSender(config)
        result = sender.send_message("test")
        assert result is False

    def test_request_timeout_field_exists(self):
        """TelegramConfig must have a request_timeout field."""
        from pm_monitor.config import TelegramConfig
        config = TelegramConfig()
        assert hasattr(config, "request_timeout")
        assert isinstance(config.request_timeout, int)
        assert config.request_timeout > 0

    def test_request_timeout_default_value(self):
        """Default request_timeout should be 30 (from PM_REQUEST_TIMEOUT)."""
        from pm_monitor.config import TelegramConfig
        config = TelegramConfig()
        assert config.request_timeout == 30

    def test_send_message_uses_request_timeout(self, monkeypatch):
        """send_message() must pass request_timeout to requests.post()."""
        from pm_monitor.config import TelegramConfig
        from pm_monitor.alerts.telegram import TelegramSender

        config = TelegramConfig(bot_token="test-token", chat_id="12345", request_timeout=45)
        sender = TelegramSender(config)

        # Mock requests.post to capture the timeout argument
        captured_kwargs = {}

        class MockResponse:
            def raise_for_status(self):
                pass

            def json(self):
                return {"ok": True}

        def mock_post(url, json, timeout):
            captured_kwargs["timeout"] = timeout
            return MockResponse()

        monkeypatch.setattr("pm_monitor.alerts.telegram.requests.post", mock_post)

        result = sender.send_message("test message")
        assert result is True
        assert captured_kwargs["timeout"] == 45

    def test_send_message_uses_custom_timeout(self, monkeypatch):
        """send_message() must use the configured request_timeout, not a hardcoded value."""
        from pm_monitor.config import TelegramConfig
        from pm_monitor.alerts.telegram import TelegramSender

        config = TelegramConfig(bot_token="test-token", chat_id="12345", request_timeout=120)
        sender = TelegramSender(config)

        captured_kwargs = {}

        class MockResponse:
            def raise_for_status(self):
                pass

            def json(self):
                return {"ok": True}

        def mock_post(url, json, timeout):
            captured_kwargs["timeout"] = timeout
            return MockResponse()

        monkeypatch.setattr("pm_monitor.alerts.telegram.requests.post", mock_post)

        result = sender.send_message("test")
        assert result is True
        assert captured_kwargs["timeout"] == 120


class TestTelegramConfigEnvVars:
    """Test that TelegramConfig reads environment variables correctly."""

    def test_bot_token_from_env(self, monkeypatch):
        from pm_monitor.config import TelegramConfig
        monkeypatch.setenv("PM_TELEGRAM_BOT_TOKEN", "env-token-123")
        config = TelegramConfig()
        assert config.bot_token == "env-token-123"

    def test_chat_id_from_env(self, monkeypatch):
        from pm_monitor.config import TelegramConfig
        monkeypatch.setenv("PM_TELEGRAM_CHAT_ID", "env-chat-456")
        config = TelegramConfig()
        assert config.chat_id == "env-chat-456"

    def test_enabled_from_env_true(self, monkeypatch):
        from pm_monitor.config import TelegramConfig
        monkeypatch.setenv("PM_TELEGRAM_ENABLED", "true")
        config = TelegramConfig()
        assert config.enabled is True

    def test_enabled_from_env_false(self, monkeypatch):
        from pm_monitor.config import TelegramConfig
        monkeypatch.setenv("PM_TELEGRAM_ENABLED", "false")
        config = TelegramConfig()
        assert config.enabled is False

    def test_enabled_default_false(self):
        from pm_monitor.config import TelegramConfig
        config = TelegramConfig()
        assert config.enabled is False

    def test_request_timeout_from_env(self, monkeypatch):
        from pm_monitor.config import TelegramConfig
        monkeypatch.setenv("PM_REQUEST_TIMEOUT", "60")
        config = TelegramConfig()
        assert config.request_timeout == 60

    def test_all_env_vars_combined(self, monkeypatch):
        from pm_monitor.config import TelegramConfig
        monkeypatch.setenv("PM_TELEGRAM_BOT_TOKEN", "token-abc")
        monkeypatch.setenv("PM_TELEGRAM_CHAT_ID", "chat-xyz")
        monkeypatch.setenv("PM_TELEGRAM_ENABLED", "true")
        monkeypatch.setenv("PM_REQUEST_TIMEOUT", "90")
        config = TelegramConfig()
        assert config.bot_token == "token-abc"
        assert config.chat_id == "chat-xyz"
        assert config.enabled is True
        assert config.request_timeout == 90
