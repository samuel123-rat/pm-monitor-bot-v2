"""Kalshi market discovery and price collection.

Uses the Kalshi Trade API v2 for market discovery and price data.
All data is from free public APIs. No authentication required for
public market data endpoints.
"""

import logging
from datetime import datetime, timezone
from typing import Dict, List, Optional

from pm_monitor.collectors.base import BaseCollector
from pm_monitor.config import APIConfig
from pm_monitor.core.market_identity import is_kalshi_binary

logger = logging.getLogger(__name__)


class KalshiCollector(BaseCollector):
    """Kalshi market discovery and price collection."""

    venue = "kalshi"

    def __init__(self, api_config: APIConfig):
        super().__init__(api_config)

    def discover_markets(self, limit: int = 100) -> List[Dict]:
        """Discover open Kalshi markets via the Trade API.

        Args:
            limit: Maximum number of markets to discover.

        Returns:
            List of market data dicts with standardized fields.
        """
        url = f"{self.api_config.kalshi_api_url}/markets"
        params = {
            "status": "open",
            "limit": str(limit),
            "sort_by": "volume",
        }

        try:
            response = self._get(url, params=params)
        except Exception as e:
            logger.error("Kalshi discovery failed: %s", e)
            return []

        if response is None:
            logger.warning("Kalshi discovery: empty response")
            return []

        # Kalshi API may return a dict with "markets" key
        if isinstance(response, dict):
            raw_markets = response.get("markets", [])
        elif isinstance(response, list):
            raw_markets = response
        else:
            logger.warning("Kalshi discovery: unexpected response type %s", type(response))
            return []

        markets = []
        for raw in raw_markets:
            market = self._parse_market(raw)
            if market:
                markets.append(market)

        logger.info("Kalshi discovery: found %d markets", len(markets))
        return markets

    def _parse_market(self, raw: Dict) -> Optional[Dict]:
        """Parse a raw Kalshi API market response into standardized format.

        Returns None if the market is not confirmed binary.
        """
        ticker = raw.get("ticker")
        if not ticker:
            return None

        # Validate binary structure — do NOT infer from close_time alone
        if not is_kalshi_binary(raw):
            # Try detail lookup if list data is insufficient
            # For now, skip markets where binary structure is not confirmed
            logger.debug("Kalshi market %s: binary structure not confirmed from list data", ticker)
            return None

        # Parse close time
        close_time_str = raw.get("close_time") or raw.get("close_ts")
        close_time = None
        if close_time_str:
            try:
                if isinstance(close_time_str, (int, float)):
                    close_time = datetime.fromtimestamp(close_time_str, tz=timezone.utc)
                else:
                    close_time = datetime.fromisoformat(close_time_str.replace("Z", "+00:00"))
            except (ValueError, AttributeError, TypeError):
                logger.warning("Invalid close time for Kalshi market %s: %s", ticker, close_time_str)

        return {
            "venue": "kalshi",
            "kalshi_ticker": ticker,
            "kalshi_series_ticker": raw.get("series_ticker"),
            "title": raw.get("title"),
            "category": raw.get("category"),
            "question": raw.get("yes_sub_title") or raw.get("title"),
            "close_time": close_time,
            "volume": self._safe_float(raw.get("volume", 0)),
            "raw_json": raw,
        }

    @staticmethod
    def _safe_float(value) -> float:
        """Safely convert a value to float, returning 0.0 on failure."""
        try:
            return float(value or 0)
        except (ValueError, TypeError):
            return 0.0

    def fetch_prices(self, market_id: str) -> Optional[Dict]:
        """Fetch current price data for a Kalshi market.

        Args:
            market_id: The Kalshi ticker.

        Returns:
            Dict with yes_price, no_price, and timestamp, or None on failure.
        """
        url = f"{self.api_config.kalshi_api_url}/markets/{market_id}"
        try:
            response = self._get(url)
        except Exception as e:
            logger.error("Kalshi market lookup failed for %s: %s", market_id, e)
            return None

        if response is None:
            return None

        market = response.get("market", response)

        # Kalshi: YES bid is the key price for entry
        yes_bid = float(market.get("yes_bid", 0) or 0)
        yes_ask = float(market.get("yes_ask", 1) or 1)

        # Kalshi NO entry price: NO_ask = 1 - yes_bid
        no_price = 1.0 - yes_bid

        # Use YES bid as the yes_price proxy
        yes_price = yes_bid

        return {
            "ts": datetime.now(timezone.utc),
            "yes_price": yes_price,
            "no_price": no_price,
            "yes_bid": yes_bid,
            "yes_ask": yes_ask,
            "fidelity": 60,
            "raw": market,
        }
