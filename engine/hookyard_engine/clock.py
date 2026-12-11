"""The one clock of the engine: every "now", "today", day key and month window comes from here, always timezone-aware UTC.

Never use datetime.now() / date.today() / time.localtime() in engine code, and never compare a database `current_date`,
`now()::date` or `created_at::date` (these follow the SESSION time zone) with a Python date. In SQL use
`(col at time zone 'utc')::date`, or compare timestamptz columns with the aware bounds `day_bounds()` / `month_start()`.

Tests freeze or move the clock with `clock.freeze(...)` (the `frozen_clock` fixture in tests/conftest.py).
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Iterator

UTC = timezone.utc
_override: Callable[[], datetime] | None = None


def now() -> datetime:
    """Current time, timezone-aware UTC (or the frozen time in tests)."""
    if _override is not None:
        return to_utc(_override())
    return datetime.now(UTC)


def to_utc(dt: datetime) -> datetime:
    """Aware -> converted to UTC; naive -> taken as UTC (never as local time)."""
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def parse(raw: str) -> datetime:
    """ISO timestamp -> aware UTC; a value without an offset is read as UTC."""
    return to_utc(datetime.fromisoformat(raw))


def today(at: datetime | None = None) -> date:
    """The UTC calendar day."""
    return to_utc(at or now()).date()


def day_key(at: datetime | None = None) -> str:
    """YYYY-MM-DD of the UTC day: the day part of idempotency keys and batch salts."""
    return today(at).isoformat()


def day_bounds(day: date) -> tuple[datetime, datetime]:
    """[start, end) of a UTC day as aware datetimes, for `col >= %s and col < %s` on timestamptz columns."""
    start = datetime(day.year, day.month, day.day, tzinfo=UTC)
    return start, start + timedelta(days=1)


def set_clock(fn: Callable[[], datetime] | None) -> None:
    global _override
    _override = fn


@contextmanager
def freeze(at: datetime | str) -> Iterator[None]:
    """Hold the engine clock at `at` (aware, or ISO string read as UTC) inside the block."""
    global _override
    moment = parse(at) if isinstance(at, str) else to_utc(at)
    prev, _override = _override, (lambda: moment)
    try:
        yield
    finally:
        _override = prev
