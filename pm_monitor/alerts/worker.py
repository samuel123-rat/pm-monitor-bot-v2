"""Alert outbox worker — claims pending alerts, sends via Telegram, retries on failure."""

import logging
from typing import Optional

from pm_monitor.alerts.telegram import TelegramSender
from pm_monitor.db.operations import DatabaseOps

logger = logging.getLogger(__name__)


class AlertWorker:
    """Background worker that drains the alert outbox via Telegram.

    Lifecycle:
        - Claims pending alerts (respecting backoff via next_retry_at).
        - Sends the message via TelegramSender.
        - On success: marks alert sent.
        - On failure: marks alert failed with exponential backoff
          (attempt_count incremented, next_retry_at set).
        - Alerts that exhaust max_attempts are marked failed permanently.
        - On unexpected exception: releases the alert back to 'pending'
          without counting the attempt, so a worker crash does not
          consume the retry budget or strand the alert in 'in_progress'.
    """

    def __init__(
        self,
        db: DatabaseOps,
        telegram: TelegramSender,
        max_attempts: int = 5,
    ):
        self.db = db
        self.telegram = telegram
        self.max_attempts = max_attempts

    def process_once(self) -> int:
        """Claim and send one batch of alerts.

        Returns the number of alerts successfully sent in this call.
        Any unexpected exception during sending releases the claimed
        alert back to 'pending' so it can be retried by a future cycle.
        """
        sent_count = 0

        # Claim up to 10 pending alerts at once
        claimed = self.db.claim_alerts(limit=10)
        for alert in claimed:
            alert_id = alert["id"]
            alert_type = alert.get("alert_type", "info")
            alert_message = alert.get("message", "")

            logger.info("Processing alert %d (type=%s)", alert_id, alert_type)

            try:
                success = self.telegram.send_message(alert_message)
            except Exception as e:
                # Worker crash or unexpected error during send.
                # Release the alert back to pending WITHOUT consuming
                # the attempt count — the send never completed.
                logger.exception("Alert %d crashed during send: %s", alert_id, e)
                self._release_alert(alert_id)
                continue

            if success:
                self.db.complete_alert_send(alert_id)
                logger.info("Alert %d sent successfully", alert_id)
                sent_count += 1
            else:
                # Check if max attempts reached (attempt_count was already
                # incremented during claim, so compare against max_attempts directly)
                attempt_count = alert.get("attempt_count", 0)
                if attempt_count >= self.max_attempts:
                    self.db.complete_alert_fail(alert_id, error_msg="max_attempts_exhausted")
                    logger.error("Alert %d failed permanently (max attempts)", alert_id)
                else:
                    self.db.complete_alert_fail(alert_id, error_msg="delivery_failed")
                    logger.warning("Alert %d failed, will retry with backoff", alert_id)

        return sent_count

    def _release_alert(self, alert_id: int) -> None:
        """Release a claimed alert back to pending after a worker crash.

        Does NOT increment attempt_count — the send never completed.
        Resets next_retry_at to NULL so it is immediately eligible for retry.
        """
        with self.db._get_conn() as conn:
            cur = conn.cursor()
            cur.execute("""
                UPDATE alerts
                SET status = 'pending', next_retry_at = NULL, updated_at = NOW()
                WHERE id = %s AND status = 'in_progress'
            """, (alert_id,))
            conn.commit()
        logger.info("Released alert %d back to pending after crash", alert_id)

    def run_once(self) -> int:
        """Run a single processing cycle (alias for process_once)."""
        return self.process_once()
