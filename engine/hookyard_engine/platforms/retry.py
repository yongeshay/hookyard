"""Retry with exponential backoff for transient platform errors."""
from __future__ import annotations

import random
import time
from typing import Callable, TypeVar

from .errors import PlatformError

T = TypeVar("T")


def backoff_s(attempt: int, base: float = 2.0, cap: float = 60.0, jitter: float = 0.25, rng=random.random) -> float:
    """attempt is 1-based: 2, 4, 8 ... capped, plus up to 25% jitter."""
    return min(cap, base * (2 ** (attempt - 1))) * (1 + jitter * rng())


def call_with_retries(fn: Callable[[], T], *, attempts: int = 4, sleep: Callable[[float], None] = time.sleep,
                      base: float = 2.0, cap: float = 60.0, on_retry: Callable[[int, PlatformError], None] | None = None) -> T:
    """Run fn; retry only on transient PlatformError. A platform that sends Retry-After is obeyed (up to `cap`)."""
    last: PlatformError | None = None
    for attempt in range(1, attempts + 1):
        try:
            return fn()
        except PlatformError as exc:
            if not exc.transient:
                raise
            last = exc
            if attempt == attempts:
                break
            if on_retry:
                on_retry(attempt, exc)
            sleep(min(cap, exc.retry_after_s) if exc.retry_after_s else backoff_s(attempt, base, cap))
    assert last is not None
    raise last
