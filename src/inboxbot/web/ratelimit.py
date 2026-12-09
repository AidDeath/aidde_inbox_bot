import time
from collections import defaultdict, deque
from collections.abc import Hashable


class RateLimiter:
    """Скользящее окно: не больше `limit` попаданий за `window` секунд на ключ."""

    def __init__(self, limit: int, window: float) -> None:
        self.limit = limit
        self.window = window
        self.hits: dict[Hashable, deque[float]] = defaultdict(deque)

    def allow(self, key: Hashable, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        q = self.hits[key]
        while q and q[0] <= now - self.window:
            q.popleft()
        if len(q) >= self.limit:
            return False
        q.append(now)
        return True
