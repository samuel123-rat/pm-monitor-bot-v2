"""Close-time change detection and audit."""

import logging
from datetime import datetime, timezone
from typing import Optional

from pm_monitor.db.operations import DatabaseOps

logger = logging.getLogger(__name__)


def detect_close_time_change(
    db: DatabaseOps,
    market_id: int,
    new_close_time: datetime,
    old_close_time: Optional[datetime] = None,
) -> bool:
    """Detect and handle a close-time change for a market.

    Logs the change in status_events, updates the market record,
    and recalculates horizons.

    Args:
        db: Database operations instance.
        market_id: The market ID.
        new_close_time: The new close time from the venue API.
        old_close_time: The previously known close time. If None, fetched from DB.

    Returns:
        True if a change was detected and handled, False otherwise.
    """
    if old_close_time is None:
        market = db.get_market_by_id(market_id)
        if market:
            old_close_time = market["close_time_discovered"]

    if old_close_time and new_close_time != old_close_time:
        logger.info("Close-time change detected for market %s: %s → %s",
                    market_id, old_close_time, new_close_time)

        # Log the change
        db.insert_status_event(
            market_id=market_id,
            old_status="open",
            new_status="open",
            event_type="close_time_change",
            reason=f"Close time changed from {old_close_time} to {new_close_time}",
            details={
                "old_close_time": str(old_close_time),
                "new_close_time": str(new_close_time),
            },
        )

        # Update market
        db.update_market(
            market_id=market_id,
            close_time_current=new_close_time,
            close_time_changed=True,
        )

        # Recalculate horizons
        from pm_monitor.core.horizon_scheduler import HorizonScheduler
        scheduler = HorizonScheduler(db)
        scheduler.recalculate_horizons(market_id, new_close_time)

        return True

    return False
