"""Configuration management for the Standalone Prediction-Market Monitoring Bot.

All configuration is read from environment variables. No secrets are
hardcoded. A .env.example file is provided for reference.
"""

import os
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class DatabaseConfig:
    """PostgreSQL connection configuration."""
    host: str = field(default_factory=lambda: os.getenv("PM_DB_HOST", "localhost"))
    port: int = field(default_factory=lambda: int(os.getenv("PM_DB_PORT", "5432")))
    name: str = field(default_factory=lambda: os.getenv("PM_DB_NAME", "pm_bot"))
    user: str = field(default_factory=lambda: os.getenv("PM_DB_USER", "pm_bot_user"))
    password: str = field(default_factory=lambda: os.getenv("PM_DB_PASSWORD", ""))

    def as_psycopg2_kwargs(self) -> dict:
        return {
            "host": self.host,
            "port": self.port,
            "database": self.name,
            "user": self.user,
            "password": self.password,
        }


@dataclass
class TelegramConfig:
    """Telegram notification configuration."""
    bot_token: str = field(default_factory=lambda: os.getenv("PM_TELEGRAM_BOT_TOKEN", ""))
    chat_id: str = field(default_factory=lambda: os.getenv("PM_TELEGRAM_CHAT_ID", ""))
    enabled: bool = field(default_factory=lambda: os.getenv("PM_TELEGRAM_ENABLED", "false").lower() == "true")
    request_timeout: int = field(default_factory=lambda: int(os.getenv("PM_REQUEST_TIMEOUT", "30")))


@dataclass
class APIConfig:
    """API rate-limit and retry configuration for venue APIs."""
    # Polymarket Gamma API
    pm_gamma_url: str = field(default_factory=lambda: os.getenv("PM_GAMMA_API_URL", "https://gamma-api.polymarket.com"))
    # Polymarket CLOB API
    pm_clob_url: str = field(default_factory=lambda: os.getenv("PM_CLOB_API_URL", "https://clob.polymarket.com"))
    # Kalshi API
    kalshi_api_url: str = field(default_factory=lambda: os.getenv("PM_KALSHI_API_URL", "https://trade-api.kalshi.com/api/v2"))

    # Rate limits (requests per minute)
    pm_rate_limit: int = field(default_factory=lambda: int(os.getenv("PM_PM_RATE_LIMIT", "30")))
    kalshi_rate_limit: int = field(default_factory=lambda: int(os.getenv("PM_KALSHI_RATE_LIMIT", "30")))

    # Retry configuration
    max_retries: int = field(default_factory=lambda: int(os.getenv("PM_API_MAX_RETRIES", "3")))
    retry_backoff_base: float = field(default_factory=lambda: float(os.getenv("PM_API_RETRY_BACKOFF", "1.0")))

    # HTTP request timeout in seconds
    request_timeout: int = field(default_factory=lambda: int(os.getenv("PM_REQUEST_TIMEOUT", "30")))


@dataclass
class BotConfig:
    """Main bot configuration."""
    db: DatabaseConfig = field(default_factory=DatabaseConfig)
    telegram: TelegramConfig = field(default_factory=TelegramConfig)
    api: APIConfig = field(default_factory=APIConfig)

    # Polling intervals (seconds)
    poll_interval: int = field(default_factory=lambda: int(os.getenv("PM_POLL_INTERVAL", "300")))
    discovery_limit: int = field(default_factory=lambda: int(os.getenv("PM_DISCOVERY_LIMIT", "100")))

    # Alert configuration
    alert_max_attempts: int = field(default_factory=lambda: int(os.getenv("PM_ALERT_MAX_ATTEMPTS", "5")))
    alert_dedup_window_hours: int = field(default_factory=lambda: int(os.getenv("PM_ALERT_DEDUP_WINDOW_HOURS", "1")))

    # Logging
    log_level: str = field(default_factory=lambda: os.getenv("PM_LOG_LEVEL", "INFO"))


def load_config() -> BotConfig:
    """Load configuration from environment variables."""
    return BotConfig()
