"""API rate limiting using a sliding window approach."""

import time
import logging
from collections import deque
from threading import Lock
from typing import Deque

logger = logging.getLogger(__name__)


class RateLimiter:
    """Thread-safe sliding-window rate limiter.

    Enforces a maximum number of requests per time window.
    """

    def __init__(self, max_requests: int, window_seconds: float = 60.0):
        """Initialize the rate limiter.

        Args:
            max_requests: Maximum number of requests allowed per window.
            window_seconds: Length of the time window in seconds.
        """
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._requests: Deque[float] = deque()
        self._lock = Lock()

    def acquire(self) -> bool:
        """Acquire a slot for a request.

        Returns:
            True if the request is allowed, False if rate limit exceeded.
        """
        with self._lock:
            now = time.monotonic()

            # Remove requests outside the current window
            cutoff = now - self.window_seconds
            while self._requests and self._requests[0] < cutoff:
                self._requests.popleft()

            if len(self._requests) < self.max_requests:
                self._requests.append(now)
                return True

            # Rate limit exceeded
            logger.debug("Rate limit exceeded: %d/%d in %.0fs window",
                         len(self._requests), self.max_requests, self.window_seconds)
            return False

    def wait(self) -> None:
        """Block until a slot is available, then acquire it."""
        while not self.acquire():
            wait_time = self.window_seconds - (time.monotonic() - self._requests[0])
            wait_time = max(wait_time, 0.1)
            logger.debug("Rate limiter: waiting %.2fs", wait_time)
            time.sleep(wait_time)
