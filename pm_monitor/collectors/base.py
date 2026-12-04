"""Base collector class with shared HTTP, rate-limiting, and retry logic."""

import json
import logging
import time
import requests
from typing import Optional, Dict, List, Any

from pm_monitor.utils.rate_limit import RateLimiter
from pm_monitor.utils.retry import retry_with_backoff
from pm_monitor.config import APIConfig

logger = logging.getLogger(__name__)


class BaseCollector:
    """Base class for venue collectors.

    Provides shared HTTP request logic with rate limiting and retry.
    Subclasses implement venue-specific discovery and price collection.
    """

    venue: str = ""

    def __init__(self, api_config: APIConfig):
        self.api_config = api_config
        self.rate_limiter = RateLimiter(
            max_requests=api_config.pm_rate_limit if self.venue == "polymarket"
            else api_config.kalshi_rate_limit,
            window_seconds=60.0,
        )

    @retry_with_backoff(max_retries=3, base_delay=1.0, max_delay=30.0)
    def _make_request(self, method: str, url: str, **kwargs) -> Optional[Dict]:
        """Make an HTTP request with rate limiting and retry.

        Args:
            method: HTTP method ('GET' or 'POST').
            url: Full URL to request.
            **kwargs: Additional request parameters.

        Returns:
            Parsed JSON response dict, or None on failure.
        """
        self.rate_limiter.wait()

        timeout = self.api_config.request_timeout
        try:
            response = requests.request(
                method, url, timeout=timeout, **kwargs
            )
            response.raise_for_status()
            return response.json()
        except requests.exceptions.RequestException as e:
            logger.error("HTTP request failed: %s %s → %s", method, url, e)
            raise
        except (json.JSONDecodeError, ValueError) as e:
            logger.error("Failed to parse JSON response from %s: %s", url, e)
            raise

    def _get(self, url: str, params: Optional[Dict] = None) -> Optional[Dict]:
        """GET request with query parameters."""
        return self._make_request("GET", url, params=params)

    def _post(self, url: str, json_data: Optional[Dict] = None) -> Optional[Dict]:
        """POST request with JSON body."""
        return self._make_request("POST", url, json=json_data)

    def discover_markets(self, limit: int = 100) -> List[Dict]:
        """Discover open markets from the venue API.

        Must be implemented by subclasses.

        Args:
            limit: Maximum number of markets to discover.

        Returns:
            List of market data dicts.
        """
        raise NotImplementedError("Subclasses must implement discover_markets()")

    def fetch_prices(self, market_id: str) -> Optional[Dict]:
        """Fetch current price data for a market.

        Must be implemented by subclasses.

        Args:
            market_id: The venue-specific market identifier.

        Returns:
            Price data dict, or None on failure.
        """
        raise NotImplementedError("Subclasses must implement fetch_prices()")
