"""In-memory sliding-window rate limiter.

Used to cap how many cache-miss video analyses each user can start, which
protects the YouTube Data API quota. Counts are kept per process (per pod),
so with N replicas the effective limit is at most N times the configured one.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from typing import Callable, Hashable


class SlidingWindowRateLimiter:
    def __init__(
        self,
        limit: int,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
        max_keys: int = 10_000,
    ):
        self.limit = limit
        self.window_seconds = window_seconds
        self._clock = clock
        self._max_keys = max_keys
        self._events: dict[Hashable, deque[float]] = {}
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return self.limit > 0 and self.window_seconds > 0

    def acquire(self, key: Hashable) -> float:
        """Record one event for ``key``.

        Returns 0 if allowed, otherwise the number of seconds until the next
        event would be allowed (nothing is recorded in that case).
        """
        if not self.enabled:
            return 0.0
        now = self._clock()
        with self._lock:
            events = self._events.get(key)
            if events is None:
                if len(self._events) >= self._max_keys:
                    self._prune(now)
                events = self._events.setdefault(key, deque())
            while events and now - events[0] >= self.window_seconds:
                events.popleft()
            if len(events) >= self.limit:
                return max(1.0, math.ceil(events[0] + self.window_seconds - now))
            events.append(now)
            return 0.0

    def _prune(self, now: float) -> None:
        stale = [k for k, ev in self._events.items()
                 if not ev or now - ev[-1] >= self.window_seconds]
        for key in stale:
            del self._events[key]
