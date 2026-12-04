"""Tests for configuration loading."""

import os
import pytest

from pm_monitor.config import (
    DatabaseConfig, TelegramConfig, APIConfig, BotConfig, load_config,
)


class TestConfigDataclasses:
    def test_database_config_defaults(self):
        config = DatabaseConfig()
        assert config.host == "localhost"
        assert config.port == 5432
        assert config.name == "pm_bot"

    def test_telegram_config_defaults(self):
        config = TelegramConfig()
        assert config.bot_token == ""
        assert config.chat_id == ""

    def test_api_config_defaults(self):
        config = APIConfig()
        assert "polymarket" in config.pm_gamma_url
        assert "kalshi" in config.kalshi_api_url

    def test_bot_config_defaults(self):
        config = BotConfig()
        assert config.poll_interval == 300
        assert config.discovery_limit == 100
        assert config.alert_max_attempts == 5


class TestLoadConfig:
    def test_loads_from_env(self, monkeypatch):
        monkeypatch.setenv("PM_DB_HOST", "test-host")
        monkeypatch.setenv("PM_DB_NAME", "test-db")
        monkeypatch.setenv("PM_TELEGRAM_BOT_TOKEN", "test-token")
        monkeypatch.setenv("PM_TELEGRAM_CHAT_ID", "12345")
        monkeypatch.setenv("PM_POLL_INTERVAL", "600")

        config = load_config()
        assert config.db.host == "test-host"
        assert config.db.name == "test-db"
        assert config.telegram.bot_token == "test-token"
        assert config.telegram.chat_id == "12345"
        assert config.poll_interval == 600

    def test_defaults_without_env(self):
        config = load_config()
        assert config.db.host == "localhost"
        assert config.telegram.bot_token == ""

    def test_api_config_env(self, monkeypatch):
        monkeypatch.setenv("PM_GAMMA_API_URL", "https://custom-gamma")
        monkeypatch.setenv("PM_KALSHI_API_URL", "https://custom-kalshi")

        config = load_config()
        assert config.api.pm_gamma_url == "https://custom-gamma"
        assert config.api.kalshi_api_url == "https://custom-kalshi"
