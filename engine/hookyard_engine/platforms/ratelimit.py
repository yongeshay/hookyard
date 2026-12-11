"""Per-account rolling-window rate limiter persisted in Postgres (table rate_events).

A bucket is a string such as "tiktok:12:post". A rule is (window_seconds, max_units). `reserve` counts the events
inside every window and, when all rules pass, records the new event in the same transaction under an advisory lock, so
two workers cannot both take the last slot. Events recorded in sandbox mode count only in sandbox mode (and live
events only live), so a sandbox run never eats a real quota.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import psycopg

from .. import clock
from .errors import RateLimited


@dataclass(frozen=True)
class Rule:
    name: str
    window_s: int
    max_units: int


DAY = 24 * 3600


class RateLimiter:
    def __init__(self, conn: psycopg.Connection, sandbox: bool = True):
        self.conn, self.sandbox = conn, sandbox

    def _used(self, bucket: str, window_s: int, now: datetime) -> tuple[int, datetime | None]:
        row = self.conn.execute(
            "select coalesce(sum(units),0)::int as used, min(ts) as oldest from rate_events "
            "where bucket=%s and sandbox=%s and ts > %s and ts <= %s",
            (bucket, self.sandbox, now - timedelta(seconds=window_s), now)).fetchone()
        return row["used"], row["oldest"]

    def usage(self, bucket: str, rules: list[Rule], now: datetime | None = None) -> dict[str, dict]:
        now = clock.to_utc(now or clock.now())
        out = {}
        for r in rules:
            used, _ = self._used(bucket, r.window_s, now)
            out[r.name] = {"used": used, "limit": r.max_units, "window_s": r.window_s}
        return out

    def check(self, bucket: str, rules: list[Rule], units: int = 1, now: datetime | None = None) -> None:
        now = clock.to_utc(now or clock.now())
        for r in rules:
            used, oldest = self._used(bucket, r.window_s, now)
            if used + units > r.max_units:
                retry_at = (oldest + timedelta(seconds=r.window_s)) if oldest else now + timedelta(seconds=r.window_s)
                raise RateLimited(f"{bucket}: {r.name} limit {r.max_units} per {r.window_s}s reached ({used} used)",
                                  retry_at=retry_at)

    def reserve(self, bucket: str, rules: list[Rule], units: int = 1, now: datetime | None = None,
                post_id: int | None = None) -> None:
        """Check every rule and record the event, atomically. Raises RateLimited and records nothing when full."""
        now = clock.to_utc(now or clock.now())
        with self.conn.transaction():
            self.conn.execute("select pg_advisory_xact_lock(hashtext(%s))", (bucket,))
            self.check(bucket, rules, units, now)
            self.conn.execute("insert into rate_events(bucket, units, sandbox, ts, post_id) values (%s,%s,%s,%s,%s)",
                              (bucket, units, self.sandbox, now, post_id))

    def release(self, bucket: str, post_id: int) -> None:
        """Give back a reservation when the call never reached the platform (for example a refusal before sending)."""
        self.conn.execute("delete from rate_events where bucket=%s and post_id=%s and sandbox=%s",
                          (bucket, post_id, self.sandbox))
