"""Shared helpers for source modules."""
from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable, TypeVar


class MissingApiKey(Exception):
    """Raised when a required API key is not configured. Not retried."""


T = TypeVar("T")


async def run_with_retry(
    fn: Callable[[], Awaitable[T]],
    *,
    max_attempts: int = 3,
    base_delay: float = 0.5,
) -> T:
    """Run `fn` with exponential backoff. Does not retry MissingApiKey."""
    last: BaseException | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return await fn()
        except MissingApiKey:
            raise
        except Exception as e:
            last = e
            if attempt == max_attempts:
                break
            await asyncio.sleep(base_delay * (2 ** (attempt - 1)))
    assert last is not None
    raise last


def now_ms() -> int:
    return int(time.monotonic() * 1000)
