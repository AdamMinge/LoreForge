"""In-process sliding-window limiter for authentication endpoints.

Limitation (documented in ADR-0003): state is per process and lost on restart.
"""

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

    def blocked(self, key: str) -> bool:
        with self._lock:
            return len(self._prune(key, self._clock())) >= self.limit

    def record(self, key: str) -> None:
        with self._lock:
            now = self._clock()
            if len(self._events) >= _MAX_KEYS:
                for stale in list(self._events):
                    self._prune(stale, now)
                if len(self._events) >= _MAX_KEYS:  # still full: drop the oldest keys
                    for oldest in list(self._events)[: _MAX_KEYS // 10]:
                        del self._events[oldest]
            self._events.setdefault(key, deque()).append(now)
