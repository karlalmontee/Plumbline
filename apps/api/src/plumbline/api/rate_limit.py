"""Thread-safe per-IP sliding-window rate limiter for API endpoints (step 32)."""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable


class InMemoryRateLimiter:
    """Sliding-window per-key rate limiter suitable for single-container deployments."""

    def __init__(
        self,
        *,
        max_requests: int = 20,
        window_seconds: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_requests < 1:
            raise ValueError("max_requests must be >= 1")
        if window_seconds <= 0.0:
            raise ValueError("window_seconds must be > 0")
        self._max_requests = max_requests
        self._window_seconds = window_seconds
        self._clock = clock
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def check(self, key: str) -> tuple[bool, float]:
        """Record a hit for ``key`` if allowed; return ``(allowed, retry_after_seconds)``."""
        now = self._clock()
        cutoff = now - self._window_seconds
        with self._lock:
            bucket = self._hits.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self._max_requests:
                retry_after = max(0.0, self._window_seconds - (now - bucket[0]))
                return False, round(retry_after, 2)
            bucket.append(now)
            return True, 0.0
