"""In-memory sliding-window limits per user (single server process)."""
import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException


class Throttle:
    def __init__(self, limit: int, window_seconds: float, message: str):
        self.limit, self.window, self.message = limit, window_seconds, message
        self._recent: dict[int, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, user_id: int) -> None:
        """Count one action, or raise 429 when the user is over the limit."""
        now = time.monotonic()
        with self._lock:
            q = self._recent[user_id]
            while q and now - q[0] > self.window:
                q.popleft()
            if len(q) >= self.limit:
                raise HTTPException(429, self.message)
            q.append(now)

    def clear(self) -> None:
        with self._lock:
            self._recent.clear()
