"""Per-host rate limiting and 429/Retry-After backoff for the Internet Gateway."""
from __future__ import annotations
import asyncio
import time
from collections import defaultdict


class RateLimiter:
    def __init__(self, min_interval: float | None = None) -> None:
        self.min_interval = max(0.0, float(config_interval(min_interval)))
        self._last: dict[str, float] = defaultdict(float)
        self._cooldown_until: dict[str, float] = {}
        self._lock = asyncio.Lock()
        self._hits: dict[str, int] = defaultdict(int)
        self._blocks: dict[str, int] = defaultdict(int)

    async def acquire(self, host: str) -> None:
        if self.min_interval <= 0:
            return
        async with self._lock:
            now = time.monotonic()
            until = max(self._cooldown_until.get(host, 0.0), self._last.get(host, 0.0) + self.min_interval)
            if until > now:
                self._blocks[host] += 1
                await asyncio.sleep(until - now)
            self._last[host] = max(now, until)
            self._hits[host] += 1

    async def penalize(self, host: str, retry_after: float | None = None) -> None:
        async with self._lock:
            delay = min(max(float(retry_after or 0.0), self.min_interval * 3), 30.0)
            self._cooldown_until[host] = time.monotonic() + delay
            self._blocks[host] += 1

    def stats(self) -> dict:
        return {"min_interval_s": self.min_interval,
                "requests_by_host": dict(sorted(self._hits.items())),
                "throttled_by_host": dict(sorted(self._blocks.items()))}


def config_interval(value: float | None) -> float:
    if value is not None:
        return float(value)
    from app.core import config
    return float(config.INTERNET_RATE_PER_HOST)
