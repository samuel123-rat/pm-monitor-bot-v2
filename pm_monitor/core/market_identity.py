"""Market identification and outcome/token mapping.

Implements the frozen PM token mapping rules and Kalshi binary validation.
"""

import json
import logging
from typing import Optional

logger = logging.getLogger(__name__)


def map_pm_outcome_tokens(outcomes_json, clob_token_ids_json):
    """Map PM outcome labels to token IDs with normalization (R5.1-1).

    Normalizes every token ID to a stripped string before checking
    emptiness or uniqueness. Explicitly rejects None, bool, dict, and list
    token IDs. Checks uniqueness using normalized IDs, not original values.
    Returns the normalized IDs.

    Requires: exactly 2 outcomes, exactly 1 YES and 1 NO,
    two distinct non-empty token IDs, matching array lengths.

    Returns dict with yes_token_id, no_token_id (both normalized strings).
    Raises ValueError on any ambiguity or non-binary mapping.
    """
    # Explicitly reject non-str/non-parseable inputs before conversion
    if outcomes_json is None or isinstance(outcomes_json, (bool, dict, list)):
        raise ValueError(f"Invalid outcomes type: {type(outcomes_json).__name__}")
    if clob_token_ids_json is None or isinstance(clob_token_ids_json, (bool, dict, list)):
        raise ValueError(f"Invalid token IDs type: {type(clob_token_ids_json).__name__}")

    try:
        outcomes = json.loads(outcomes_json) if isinstance(outcomes_json, str) else outcomes_json
        token_ids_raw = json.loads(clob_token_ids_json) if isinstance(clob_token_ids_json, str) else clob_token_ids_json
    except (json.JSONDecodeError, TypeError):
        raise ValueError("Could not parse JSON")

    if not isinstance(outcomes, list) or not isinstance(token_ids_raw, list):
        raise ValueError("Must be arrays")

    if len(outcomes) != 2:
        raise ValueError(f"Expected exactly 2 outcomes, got {len(outcomes)}")

    if len(outcomes) != len(token_ids_raw):
        raise ValueError("Length mismatch")

    normalized = [str(l).strip().lower() for l in outcomes]
    yes_count = sum(1 for n in normalized if n == "yes")
    no_count = sum(1 for n in normalized if n == "no")
    if yes_count != 1 or no_count != 1:
        raise ValueError(f"Expected 1 YES and 1 NO, got {yes_count} YES and {no_count} NO")

    # Normalize every token ID to a stripped string
    # Explicitly reject None, bool, dict, list before conversion
    token_ids = []
    for i, tid in enumerate(token_ids_raw):
        if tid is None:
            raise ValueError(f"Missing token ID at index {i}")
        if isinstance(tid, (dict, list, bool)):
            raise ValueError(f"Unexpected token ID type at index {i}: {type(tid).__name__}")
        tid_str = str(tid).strip()
        if not tid_str:
            raise ValueError(f"Empty token ID at index {i}")
        token_ids.append(tid_str)

    # Check uniqueness using normalized IDs
    if len(set(token_ids)) != 2:
        raise ValueError(f"Duplicate token IDs after normalization: {token_ids}")

    mapping = {}
    for label, tid in zip(normalized, token_ids):
        mapping[label] = tid
    return {"yes_token_id": mapping["yes"], "no_token_id": mapping["no"]}


def is_kalshi_binary(market_data) -> bool:
    """Check if a Kalshi market is binary (YES/NO outcome).

    A market is binary if it has YES and NO outcome labels present.
    Does NOT infer binary structure from close_time alone.

    Args:
        market_data: Kalshi market data dict.

    Returns:
        True if the market is confirmed binary, False otherwise.
    """
    if not market_data or not isinstance(market_data, dict):
        return False

    outcomes = market_data.get("outcomes")
    if outcomes is None:
        # Check for yes_sub / no_sub fields (common in Kalshi API)
        yes_sub = market_data.get("yes_sub")
        no_sub = market_data.get("no_sub")
        if yes_sub and no_sub:
            return True
        return False

    normalized = [str(o).strip().lower() for o in outcomes]
    yes_count = sum(1 for n in normalized if n == "yes")
    no_count = sum(1 for n in normalized if n == "no")
    return yes_count == 1 and no_count == 1


def classify_scenario_validity(no_price: Optional[float]) -> str:
    """Classify a single scenario validity.

    Delegates to the price classifier for consistency.
    """
    from pm_monitor.core.price_classifier import classify_price
    return classify_price(no_price)
