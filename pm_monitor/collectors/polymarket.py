"""Polymarket market discovery and price collection.

Uses the Gamma API for market discovery and the CLOB API for price data.
All data is from free public APIs. No authentication required for public
market data endpoints.
"""

import logging
from datetime import datetime, timezone
from typing import Dict, List, Optional

from pm_monitor.collectors.base import BaseCollector
from pm_monitor.config import APIConfig
from pm_monitor.core.market_identity import map_pm_outcome_tokens

logger = logging.getLogger(__name__)


class PolymarketCollector(BaseCollector):
    """Polymarket market discovery and price collection."""

    venue = "polymarket"

    def __init__(self, api_config: APIConfig):
        super().__init__(api_config)

    def discover_markets(self, limit: int = 100) -> List[Dict]:
        """Discover open Polymarket markets via the Gamma API.

        Args:
            limit: Maximum number of markets to discover.

        Returns:
            List of market data dicts with standardized fields.
        """
        url = f"{self.api_config.pm_gamma_url}/markets"
        params = {
            "active": "true",
            "closed": "false",
            "limit": str(limit),
            "order": "volume",
            "ascending": "false",
        }

        try:
            response = self._get(url, params=params)
        except Exception as e:
            logger.error("Polymarket discovery failed: %s", e)
            return []

        if response is None:
            logger.warning("Polymarket discovery: empty response")
            return []

        # Gamma API may return a plain list or a dict with "markets" key
        if isinstance(response, dict):
            raw_markets = response.get("markets", [])
        elif isinstance(response, list):
            raw_markets = response
        else:
            logger.warning("Polymarket discovery: unexpected response type %s", type(response))
            return []

        markets = []
        for raw in raw_markets:
            market = self._parse_market(raw)
            if market:
                markets.append(market)

        logger.info("Polymarket discovery: found %d markets", len(markets))
        return markets

    def _parse_market(self, raw: Dict) -> Optional[Dict]:
        """Parse a raw Gamma API market response into standardized format.

        Returns None if the market is not a valid binary market.
        """
        try:
            gamma_id = raw.get("id")
            if not gamma_id:
                return None

            outcomes_str = raw.get("outcomes", "[]")
            clob_token_ids_str = raw.get("clobTokenIds", "[]")

            # Map outcomes to token IDs
            token_map = map_pm_outcome_tokens(outcomes_str, clob_token_ids_str)

            # Parse close time
            close_time_str = raw.get("endDate") or raw.get("closeTime")
            close_time = None
            if close_time_str:
                try:
                    close_time = datetime.fromisoformat(close_time_str.replace("Z", "+00:00"))
                except (ValueError, AttributeError):
                    logger.warning("Invalid close time for market %s: %s", gamma_id, close_time_str)

            return {
                "venue": "polymarket",
                "pm_gamma_market_id": str(gamma_id),
                "pm_condition_id": raw.get("conditionId"),
                "pm_yes_token_id": token_map["yes_token_id"],
                "pm_no_token_id": token_map["no_token_id"],
                "pm_event_id": raw.get("eventId"),
                "title": raw.get("question"),
                "category": raw.get("category"),
                "question": raw.get("question"),
                "close_time": close_time,
                "volume": self._safe_float(raw.get("volume", 0)),
                "raw_json": raw,
            }
        except ValueError as e:
            logger.debug("Skipping invalid PM market: %s", e)
            return None

    @staticmethod
    def _safe_float(value) -> float:
        """Safely convert a value to float, returning 0.0 on failure."""
        try:
            return float(value or 0)
        except (ValueError, TypeError):
            return 0.0

    def fetch_prices(self, market_id: str) -> Optional[Dict]:
        """Fetch current price data for a Polymarket market.

        Uses the CLOB API prices-history endpoint to get trade-derived
        historical YES prices.

        Args:
            market_id: The gamma market ID.

        Returns:
            Dict with yes_price, no_price, and timestamp, or None on failure.
        """
        # Get token IDs for this market
        url = f"{self.api_config.pm_gamma_url}/markets/{market_id}"
        try:
            response = self._get(url)
        except Exception as e:
            logger.error("PM market lookup failed for %s: %s", market_id, e)
            return None

        if response is None:
            return None

        # Gamma API may return a list — extract the first element
        if isinstance(response, list):
            if not response:
                return None
            response = response[0]

        outcomes_str = response.get("outcomes", "[]")
        clob_token_ids_str = response.get("clobTokenIds", "[]")

        try:
            token_map = map_pm_outcome_tokens(outcomes_str, clob_token_ids_str)
        except ValueError:
            return None

        yes_token = token_map["yes_token_id"]
        no_token = token_map["no_token_id"]

        # Fetch YES price history from CLOB
        prices_url = f"{self.api_config.pm_clob_url}/prices-history"
        params = {
            "market": yes_token,
            "interval": "1d",
            "fidelity": "60",
        }

        try:
            price_data = self._get(prices_url, params=params)
        except Exception as e:
            logger.error("PM price fetch failed for token %s: %s", yes_token, e)
            return None

        if price_data is None or not price_data:
            return None

        # Get the most recent price point
        # price_data is a list of {"t": timestamp, "p": price}
        latest = price_data[-1] if isinstance(price_data, list) else None
        if latest is None:
            return None

        yes_price = float(latest.get("p", 0))
        # PM NO price: NO_ask = 1 - YES_mid + half_spread
        # We use the trade-derived YES price as a proxy for YES_mid
        half_spread = 0.005  # Default half-spread (can be configured per market)
        no_price = 1.0 - yes_price + half_spread

        ts_str = latest.get("t")
        if ts_str:
            try:
                ts = datetime.fromtimestamp(int(ts_str), tz=timezone.utc)
            except (ValueError, TypeError):
                ts = datetime.now(timezone.utc)
        else:
            ts = datetime.now(timezone.utc)

        return {
            "ts": ts,
            "yes_price": yes_price,
            "no_price": no_price,
            "half_spread": half_spread,
            "fidelity": 60,
            "raw": price_data,
        }
