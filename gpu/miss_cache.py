"""Negative cache and Volume-reload throttle for the public file endpoint (gpu/app_storage.py). Pure Python, so it
is unit-tested offline without the modal package."""
from __future__ import annotations

import collections
import time

RELOAD_MIN_INTERVAL_S = 30.0     # at most one Volume reload per container in this window
NEGATIVE_TTL_S = 600.0           # a token that missed is answered 404 from memory for this long
NEGATIVE_MAX = 10_000            # remembered misses (oldest dropped first)
MAX_RELOADS_PER_HOUR = 60


class MissCache:
    """Negative cache and reload throttle for the file endpoint. Pure Python, unit-tested offline."""

    def __init__(self, clock=None):
        self.clock = clock or time.monotonic
        self.missed: collections.OrderedDict[str, float] = collections.OrderedDict()
        self.last_reload = float("-inf")
        self.reloads: list[float] = []

    def remember(self, token: str) -> None:
        self.missed[token] = self.clock()
        self.missed.move_to_end(token)
        while len(self.missed) > NEGATIVE_MAX:
            self.missed.popitem(last=False)

    def should_reload(self, token: str) -> bool:
        now = self.clock()
        seen = self.missed.get(token)
        if seen is not None and now - seen < NEGATIVE_TTL_S:
            return False
        if now - self.last_reload < RELOAD_MIN_INTERVAL_S:
            return False
        self.reloads = [t for t in self.reloads if now - t < 3600]
        if len(self.reloads) >= MAX_RELOADS_PER_HOUR:
            return False
        self.last_reload = now
        self.reloads.append(now)
        return True
