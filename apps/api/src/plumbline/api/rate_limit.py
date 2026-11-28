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
        max_tracked_keys: int = 10_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if max_requests < 1:
            raise ValueError("max_requests must be >= 1")
        if window_seconds <= 0.0:
            raise ValueError("window_seconds must be > 0")
        if max_tracked_keys < 1:
            raise ValueError("max_tracked_keys must be >= 1")
        self._max_requests = max_requests
        self._window_seconds = window_seconds
        self._max_tracked_keys = max_tracked_keys
        self._clock = clock
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = {}

    def _prune_expired_locked(self, cutoff: float) -> None:
        expired = [k for k, dq in self._hits.items() if not dq or dq[-1] <= cutoff]
        for k in expired:
            del self._hits[k]

    def check(self, key: str) -> tuple[bool, float]:
        """Record a hit for ``key`` if allowed; return ``(allowed, retry_after_seconds)``."""
        now = self._clock()
        cutoff = now - self._window_seconds
        with self._lock:
            if key not in self._hits and len(self._hits) >= self._max_tracked_keys:
                self._prune_expired_locked(cutoff)
                if len(self._hits) >= self._max_tracked_keys:
                    oldest_key = next(iter(self._hits))
                    del self._hits[oldest_key]
            bucket = self._hits.setdefault(key, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self._max_requests:
                retry_after = max(0.0, self._window_seconds - (now - bucket[0]))
                return False, round(retry_after, 2)
            bucket.append(now)
            return True, 0.0
