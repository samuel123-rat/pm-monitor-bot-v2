"""Cost scenario calculations — frozen methodology.

PM NO entry price: NO_ask = 1 - YES_mid + half_spread
PM cost scenarios:
    Base:   (1 - p + hs) + fee_base
    Stress: (1 - p + 2*hs) + fee * 2
    Wide:   (1 - p + 3*hs) + fee

Kalshi NO entry price: NO_ask = 1 - yes_bid
Kalshi fee: round_up(0.07 * C * P * (1 - P))

PM fee: C * rate * p * (1 - p), 5dp ROUND_HALF_UP

These formulas are FROZEN — do not change without approval.
"""

import math
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional, Tuple


def pm_fee(cost: float, rate: float, price: float) -> float:
    """Calculate Polymarket fee.

    Formula: C * rate * p * (1 - p), rounded to 5 decimal places (ROUND_HALF_UP).

    Args:
        cost: Entry cost (capital at risk).
        rate: Fee rate (from venue fee schedule).
        price: YES price used for fee calculation.

    Returns:
        Fee amount as float.
    """
    raw = cost * rate * price * (1.0 - price)
    # ROUND_HALF_UP to 5 decimal places
    return float(Decimal(str(raw)).quantize(Decimal("0.00001"), rounding=ROUND_HALF_UP))


def kalshi_fee(cost: float, price: float) -> float:
    """Calculate Kalshi fee.

    Formula: round_up(0.07 * C * P * (1 - P))

    Args:
        cost: Entry cost (capital at risk).
        price: YES price used for fee calculation.

    Returns:
        Fee amount as float, rounded up to nearest cent.
    """
    raw = 0.07 * cost * price * (1.0 - price)
    # Round up to nearest cent
    return math.ceil(raw * 100) / 100.0


def compute_cost_scenarios(
    yes_price: float,
    half_spread: float,
    pm_fee_rate: Optional[float] = None,
    kalshi_fee_multiplier: float = 1.0,
    cost: float = 1.0,
    venue: str = "polymarket",
) -> Tuple[Optional[float], Optional[float], Optional[float],
           Optional[float], Optional[float], Optional[float],
           Optional[float], Optional[float], Optional[float]]:
    """Compute all three cost scenarios (base, stress, wide).

    Returns a tuple of 9 values:
        (no_price, fee_base, entry_cost_base,
         no_price_stress, fee_stress, entry_cost_stress,
         no_price_wide, fee_wide, entry_cost_wide)
    """
    if yes_price is None or math.isnan(yes_price) or math.isinf(yes_price):
        return (None, None, None, None, None, None, None, None, None)

    if venue == "polymarket":
        # PM: NO_ask = 1 - YES_mid + half_spread
        # Base: (1 - p + hs)
        no_price = 1.0 - yes_price + half_spread
        # Stress: (1 - p + 2*hs)
        no_price_stress = 1.0 - yes_price + 2.0 * half_spread
        # Wide: (1 - p + 3*hs)
        no_price_wide = 1.0 - yes_price + 3.0 * half_spread

        if pm_fee_rate is not None:
            fee_base = pm_fee(cost, pm_fee_rate, yes_price)
            fee_stress = pm_fee(cost, pm_fee_rate, yes_price) * 2
            fee_wide = pm_fee(cost, pm_fee_rate, yes_price)
        else:
            fee_base = fee_stress = fee_wide = None
    elif venue == "kalshi":
        # Kalshi: NO_ask = 1 - yes_bid (yes_bid used as yes_price proxy)
        no_price = 1.0 - yes_price
        no_price_stress = 1.0 - yes_price  # Kalshi doesn't have spread scenarios
        no_price_wide = 1.0 - yes_price

        fee_base = kalshi_fee(cost, yes_price) * kalshi_fee_multiplier
        fee_stress = fee_base * 2
        fee_wide = fee_base
    else:
        raise ValueError(f"Unknown venue: {venue}")

    # Compute entry costs
    entry_cost_base = (no_price + fee_base) if (no_price is not None and fee_base is not None) else None
    entry_cost_stress = (no_price_stress + fee_stress) if (no_price_stress is not None and fee_stress is not None) else None
    entry_cost_wide = (no_price_wide + fee_wide) if (no_price_wide is not None and fee_wide is not None) else None

    return (no_price, fee_base, entry_cost_base,
            no_price_stress, fee_stress, entry_cost_stress,
            no_price_wide, fee_wide, entry_cost_wide)


def compute_pnl(
    payoff: float,
    no_price: float,
    fee: float,
) -> float:
    """Compute net P&L for a scenario.

    Formula: net_pnl = payoff - no_price - fee

    Args:
        payoff: Resolution payoff (1.0 for YES win, 0.0 for NO win).
        no_price: Entry NO ask price.
        fee: Fee paid at entry.

    Returns:
        Net P&L as float.
    """
    return payoff - no_price - fee
