"""rate limit بسيط في الذاكرة - عشان مفيش سبام."""

from __future__ import annotations

import threading
import time
from collections import defaultdict, deque


class RateLimiter:
    """حد أقصى لعدد الطلبات في نافذة زمنية، لكل مستخدم/جلسة."""

    def __init__(self, max_requests: int, window_seconds: int):
        self.max_requests = max(1, max_requests)
        self.window_seconds = max(1, window_seconds)
        self._hits: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def check(self, key: str) -> float:
        """بيرجّع 0 لو مسموح، أو عدد الثواني اللي لازم يستنىها."""
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._hits[key]
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_requests:
                return max(1.0, bucket[0] + self.window_seconds - now)
            bucket.append(now)
            return 0.0

    def reset(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)

    def prune(self) -> None:
        cutoff = time.monotonic() - self.window_seconds
        with self._lock:
            for key in list(self._hits):
                bucket = self._hits[key]
                while bucket and bucket[0] < cutoff:
                    bucket.popleft()
                if not bucket:
                    self._hits.pop(key, None)


def human_wait(seconds: float) -> str:
    """نص عربي بسيط لمدة الانتظار."""
    seconds = int(round(seconds))
    if seconds <= 60:
        return "دقيقة"
    minutes = (seconds + 59) // 60
    return f"{minutes} دقايق"
