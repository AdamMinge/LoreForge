"""In-process sliding-window limiter for authentication endpoints.

Limitation (documented in ADR-0003): state is per process and lost on restart.
"""

import math
import threading
import time
from collections import deque
from collections.abc import Callable

_MAX_KEYS = 100_000


class SlidingWindowLimiter:
    def __init__(
        self, limit: int, window_seconds: float, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._clock = clock
        self._events: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _prune(self, key: str, now: float) -> deque[float]:
        events = self._events.get(key)
        if events is None:
            return deque()
        while events and events[0] <= now - self.window_seconds:
            events.popleft()
        if not events:
            del self._events[key]
        return events

    def acquire(self, key: str) -> bool:
        """Atomically takes one slot for ``key``; False (and nothing recorded) if full."""
        with self._lock:
            now = self._clock()
            if len(self._prune(key, now)) >= self.limit:
                return False
            if key not in self._events and len(self._events) >= _MAX_KEYS:
                self._evict(now)
            self._events.setdefault(key, deque()).append(now)
            return True

    def retry_after(self, key: str) -> int:
        """Whole seconds until ``key`` has a free slot again (at least 1)."""
        with self._lock:
            now = self._clock()
            events = self._prune(key, now)
            if len(events) < self.limit:
                return 1
            return max(1, math.ceil(events[0] + self.window_seconds - now))

    def refund(self, key: str) -> None:
        """Returns the most recent slot (e.g. the attempt succeeded and should not count)."""
        with self._lock:
            events = self._events.get(key)
            if events:
                events.pop()
                if not events:
                    del self._events[key]

    def _evict(self, now: float) -> None:
        for stale in list(self._events):
            self._prune(stale, now)
        if len(self._events) >= _MAX_KEYS:  # still full: drop the oldest keys
            for oldest in list(self._events)[: _MAX_KEYS // 10]:
                del self._events[oldest]
