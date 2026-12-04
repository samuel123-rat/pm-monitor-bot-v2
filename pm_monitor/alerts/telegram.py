"""Telegram alert delivery."""

import logging
import requests
from typing import Optional

from pm_monitor.config import TelegramConfig

logger = logging.getLogger(__name__)


class TelegramSender:
    """Sends alerts to a Telegram chat via the Bot API."""

    def __init__(self, config: TelegramConfig):
        self.config = config

    def send_message(self, text: str) -> bool:
        """Send a message to the configured Telegram chat.

        Args:
            text: The message text to send.

        Returns:
            True on success, False on failure.
        """
        if not self.config.bot_token or not self.config.chat_id:
            logger.error("Telegram not configured: bot_token or chat_id missing")
            return False

        url = (
            f"https://api.telegram.org/bot{self.config.bot_token}/sendMessage"
        )
        payload = {
            "chat_id": self.config.chat_id,
            "text": text,
            "parse_mode": "HTML",
        }

        try:
            response = requests.post(
                url,
                json=payload,
                timeout=self.config.request_timeout,
            )
            response.raise_for_status()
            result = response.json()
            if result.get("ok"):
                logger.info("Telegram alert sent successfully")
                return True
            logger.error("Telegram API error: %s", result.get("description"))
            return False
        except requests.exceptions.RequestException as e:
            logger.error("Telegram send failed: %s", e)
            return False
        except (ValueError, KeyError) as e:
            logger.error("Telegram response parse error: %s", e)
            return False
