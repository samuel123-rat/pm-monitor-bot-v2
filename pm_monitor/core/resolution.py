"""Resolution and settlement tracking.

Handles resolution observation, retry state machine, and P&L calculation.
"""

import logging
from datetime import datetime, timezone
from typing import Optional

from pm_monitor.db.operations import DatabaseOps
from pm_monitor.core.cost_scenarios import compute_pnl

logger = logging.getLogger(__name__)


def resolve_observation(
    db: DatabaseOps,
    observation_id: int,
    outcome: str,
    payoff: float,
    contractual_close_ts: datetime,
    settlement_ts: Optional[datetime] = None,
    settlement_ts_is_proxy: bool = False,
    resolution_source: Optional[str] = None,
    raw_resolution: Optional[dict] = None,
) -> Optional[dict]:
    """Resolve an observation and compute P&L for all three scenarios.

    Args:
        db: Database operations instance.
        observation_id: The observation to resolve.
        outcome: Resolution outcome ('yes' or 'no').
        payoff: Resolution payoff (1.0 for YES win, 0.0 for NO win).
        contractual_close_ts: The contractual close timestamp.
        settlement_ts: Actual settlement timestamp (or None if not yet available).
        settlement_ts_is_proxy: True if settlement_ts is a proxy estimate.
        resolution_source: Source of the resolution data.
        raw_resolution: Raw resolution data for audit.

    Returns:
        The inserted resolution record, or None if the observation is invalid.
    """
    # Get the observation to retrieve entry prices
    obs = db.get_observations_by_id(observation_id)

    if obs is None:
        logger.error("Observation %s not found for resolution", observation_id)
        return None

    # Compute hold days
    entry_ts = obs["entry_ts"]
    resolve_ts = datetime.now(timezone.utc)
    hold_days = (resolve_ts - entry_ts).total_seconds() / 86400.0

    # Get entry prices and fees from the observation
    no_price = obs["no_price"]
    fee_base = obs["fee_base"]
    no_price_stress = obs["no_price_stress"]
    fee_stress = obs["fee_stress"]
    no_price_wide = obs["no_price_wide"]
    fee_wide = obs["fee_wide"]

    # Compute P&L for each scenario
    # Only compute P&L for valid scenarios (invalid prices never enter P&L)
    net_pnl_base = compute_pnl(payoff, no_price, fee_base) if obs["scenario_validity_base"] == "valid" else None
    net_pnl_stress = compute_pnl(payoff, no_price_stress, fee_stress) if obs["scenario_validity_stress"] == "valid" else None
    net_pnl_wide = compute_pnl(payoff, no_price_wide, fee_wide) if obs["scenario_validity_wide"] == "valid" else None

    # For invalid scenarios, store 0.0 P&L (excluded from aggregates by the view filter)
    net_pnl_base = net_pnl_base if net_pnl_base is not None else 0.0
    net_pnl_stress = net_pnl_stress if net_pnl_stress is not None else 0.0
    net_pnl_wide = net_pnl_wide if net_pnl_wide is not None else 0.0

    # Gross P&L (before fees, for valid scenarios)
    gross_pnl = payoff - no_price if obs["scenario_validity_base"] == "valid" else 0.0

    resolution = db.insert_resolution(
        observation_id=observation_id,
        outcome=outcome,
        payoff=payoff,
        gross_pnl=gross_pnl,
        net_pnl_base=net_pnl_base,
        net_pnl_stress=net_pnl_stress,
        net_pnl_wide=net_pnl_wide,
        hold_days=hold_days,
        contractual_close_ts=contractual_close_ts,
        settlement_ts=settlement_ts,
        settlement_ts_is_proxy=settlement_ts_is_proxy,
        resolution_observed_at=resolve_ts,
        resolution_source=resolution_source,
        raw_resolution=raw_resolution,
    )

    # Update market status to resolved
    market_id = obs["market_id"]
    db.update_market(
        market_id=market_id,
        status="resolved",
        outcome=outcome,
        settlement_ts=settlement_ts,
        settlement_ts_is_proxy=settlement_ts_is_proxy,
    )

    # Log resolution
    db.insert_status_event(
        market_id=market_id,
        old_status="open",
        new_status="resolved",
        event_type="resolution",
        reason=f"Resolved: {outcome}",
        details={"observation_id": observation_id, "outcome": outcome, "payoff": payoff},
    )

    logger.info("Observation %s resolved: outcome=%s payoff=%.4f",
                observation_id, outcome, payoff)
    return resolution


def check_unresolved_observations(db: DatabaseOps) -> list:
    """Check for observations that should have been resolved but weren't.

    An observation is unresolved if:
    - Its market status is 'open'
    - The contractual close time has passed
    - No resolution exists

    Returns:
        List of unresolved observations.
    """
    unresolved = []
    now = datetime.now(timezone.utc)
    unresolved = db.get_unresolved_observations(now)

    for obs in unresolved:
        # Increment retry count
        db.update_market(
            market_id=obs["market_id"],
            resolution_retry_count=obs.get("resolution_retry_count", 0) + 1,
            resolution_last_attempt_at=now,
            resolution_retry_state="retrying",
        )
        logger.warning("Unresolved observation %s for market %s (close_time=%s)",
                       obs["id"], obs["market_id"], obs["close_time_current"])

    return unresolved
