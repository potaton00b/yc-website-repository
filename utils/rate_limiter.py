# utils/rate_limiter.py — Per-label sleep-based rate limiting

import asyncio
import time
from collections import defaultdict

from utils.logger import get_logger

logger = get_logger("rate_limiter")


class RateLimiter:
    """Simple per-label rate limiter that enforces a minimum gap between calls."""

    def __init__(self):
        self._last_call: dict[str, float] = defaultdict(float)

    async def async_wait(self, label: str, min_gap_seconds: float) -> None:
        elapsed = time.monotonic() - self._last_call[label]
        if elapsed < min_gap_seconds:
            wait = min_gap_seconds - elapsed
            logger.debug(f"[{label}] rate limit: sleeping {wait:.2f}s")
            await asyncio.sleep(wait)
        self._last_call[label] = time.monotonic()

    def wait(self, label: str, min_gap_seconds: float) -> None:
        elapsed = time.monotonic() - self._last_call[label]
        if elapsed < min_gap_seconds:
            wait = min_gap_seconds - elapsed
            logger.debug(f"[{label}] rate limit: sleeping {wait:.2f}s")
            time.sleep(wait)
        self._last_call[label] = time.monotonic()


# Shared singleton used throughout the pipeline
rate_limiter = RateLimiter()
