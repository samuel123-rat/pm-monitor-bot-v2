"""Price classification — enforces R5.4 classification rules.

The database CHECK constraints enforce these rules at the DB level.
This module provides the application-level classification that produces
the values the database will accept.

Classification rules:
- NULL price → price_out_of_bounds
- Finite 0..1 inclusive → valid
- Finite > 1 → uneconomic_invalid
- < 0, NaN, ±Infinity → price_out_of_bounds
"""

import math
from typing import Optional

VALID = "valid"
UNECONOMIC_INVALID = "uneconomic_invalid"
PRICE_OUT_OF_BOUNDS = "price_out_of_bounds"

VALID_VALUES = (VALID, UNECONOMIC_INVALID, PRICE_OUT_OF_BOUNDS)


def classify_price(price: Optional[float]) -> str:
    """Classify a single price value.

    Args:
        price: The parsed price value, or None for missing/non-numeric.

    Returns:
        One of 'valid', 'uneconomic_invalid', 'price_out_of_bounds'.
    """
    if price is None:
        return PRICE_OUT_OF_BOUNDS

    # Check for NaN
    if math.isnan(price):
        return PRICE_OUT_OF_BOUNDS

    # Check for infinity
    if math.isinf(price):
        return PRICE_OUT_OF_BOUNDS

    # Finite price
    if 0.0 <= price <= 1.0:
        return VALID
    elif price > 1.0:
        return UNECONOMIC_INVALID
    else:  # price < 0
        return PRICE_OUT_OF_BOUNDS


def classify_all_scenarios(
    no_price: Optional[float],
    no_price_stress: Optional[float],
    no_price_wide: Optional[float],
) -> dict:
    """Classify all three scenario prices.

    Args:
        no_price: Base scenario NO ask price.
        no_price_stress: Stress scenario NO ask price.
        no_price_wide: Wide scenario NO ask price.

    Returns:
        Dict with keys: scenario_validity_base, scenario_validity_stress, scenario_validity_wide.
    """
    return {
        "scenario_validity_base": classify_price(no_price),
        "scenario_validity_stress": classify_price(no_price_stress),
        "scenario_validity_wide": classify_price(no_price_wide),
    }
