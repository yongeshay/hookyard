"""Turns one base video into organic posts: at most one variant of the video per account, spread over each account's
day inside its cap. The 20 variants are for ad tests; organic posting never sends two of them to one account.

Organic rules enforced here (and again in the adapter and by a unique index in the database):
  * one post per (account, base video), whatever the variant;
  * at most `cap` posts per account per local day (account.organic_daily_cap, else HOOKYARD_ORGANIC_DAILY_CAP, default 3),
    never above the platform's own limit;
  * posts spread evenly through the posting window (HOOKYARD_POST_WINDOW, default 09:00-21:00 local), with a small
    per-account offset so accounts do not all post on the same minute.
"""
from __future__ import annotations

import os
from datetime import date, datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

import psycopg

from .. import clock
from .errors import OrganicRuleViolation
from .publisher import organic_cap

ACTIVE_STATES = ("awaiting_approval", "queued", "publishing", "posted", "sandboxed", "rate_limited", "needs_audit")
PLATFORM_DAILY_MAX = {"tiktok": 15, "reels": 50, "shorts": 100}
MAX_DAYS_AHEAD = 30


def post_window() -> tuple[int, int]:
    raw = os.environ.get("HOOKYARD_POST_WINDOW", "09:00-21:00")
    try:
        a, b = raw.split("-")
        start, end = int(a.split(":")[0]) * 60 + int(a.split(":")[1]), int(b.split(":")[0]) * 60 + int(b.split(":")[1])
        if 0 <= start < end <= 24 * 60:
            return start, end
    except (ValueError, IndexError):
        pass
    return 9 * 60, 21 * 60


def _tz(name: str | None):
    try:
        return ZoneInfo(name or "UTC")
    except Exception:  # noqa: BLE001 - unknown zone name: fall back to UTC
        return timezone.utc


def effective_cap(account: dict, platform: str) -> int:
    return max(0, min(organic_cap(account), PLATFORM_DAILY_MAX.get(platform, 1)))


def day_slots(day: date, cap: int, tz, account_id: int) -> list[datetime]:
    """`cap` evenly spaced UTC times through the posting window of one local day."""
    if cap <= 0:
        return []
    start, end = post_window()
    step = (end - start) / cap
    offset = (account_id * 7) % 11          # minutes, so accounts differ
    base = datetime.combine(day, dtime(0, 0), tzinfo=tz)
    return [(base + timedelta(minutes=start + step * (i + 0.5) + offset)).astimezone(timezone.utc) for i in range(cap)]


def next_free_slot(taken: list[datetime], account: dict, platform: str, now: datetime) -> datetime | None:
    now = clock.to_utc(now)                         # a naive `now` is UTC, never the process zone
    tz = _tz(account.get("timezone"))               # the daily limit counts local days of the ACCOUNT's zone (default UTC)
    cap = effective_cap(account, platform)
    local_today = now.astimezone(tz).date()
    for d in range(MAX_DAYS_AHEAD):
        day = local_today + timedelta(days=d)
        slots = day_slots(day, cap, tz, account["id"])
        used = [t for t in taken if t.astimezone(tz).date() == day]
        if len(used) >= cap:
            continue
        for s in slots:
            if s > now and s not in used:
                return s
    return None


def pick_variant(variants: list[dict], winners: set[int], account_rank: int) -> dict:
    """A tested winner when there is one, otherwise rotate by account so different accounts show different hooks."""
    pool = [v for v in variants if v["id"] in winners] or variants
    return pool[account_rank % len(pool)]


def build_caption(hook_text: str | None, label: str, hashtags: list[str] | None) -> str:
    text = (hook_text or label).strip()
    tags = " ".join(h if h.startswith("#") else f"#{h}" for h in (hashtags or [])[:5])
    return f"{text}\n\n{tags}".strip()


def ensure_placeholder_accounts(conn: psycopg.Connection, profile_id: int, is_demo: bool, platforms) -> int:
    """Sandbox only: a profile with no account on a platform gets one clearly-named, not-connected placeholder so the
    queue can be shown. It carries no token and no external id."""
    made = 0
    for p in platforms:
        have = conn.execute("select 1 from platform_accounts where profile_id=%s and platform=%s", (profile_id, p)).fetchone()
        if not have:
            conn.execute("insert into platform_accounts(profile_id, platform, handle, status, is_demo) "
                         "values (%s,%s,%s,'not_connected',%s)", (profile_id, p, f"not-connected-{p}", is_demo))
            made += 1
    return made


def schedule_video(conn: psycopg.Connection, profile_id: int, video_id: int, now: datetime, is_demo: bool = False) -> list[dict]:
    """Create `awaiting_approval` posts for the video. Idempotent: an account that already has a post for this video is
    skipped. Returns the new posts as dicts. A spec-test profile is refused (guard.require_not_spec_test)."""
    from . import guard
    guard.require_not_spec_test(conn, profile_id, "schedule")
    variants = conn.execute(
        "select v.id, v.label, v.hook_id, h.text as hook_text from variants v left join hooks h on h.id=v.hook_id "
        "where v.video_id=%s and v.state='done' and coalesce(v.gates_ok, true) order by v.id", (video_id,)).fetchall()
    if not variants:
        return []
    winners = {r["variant_id"] for r in conn.execute(
        "select t.variant_id from ad_tests t join variants v on v.id=t.variant_id where v.video_id=%s and t.state='winner'",
        (video_id,))}
    kit = conn.execute("select extra from brand_kits where profile_id=%s order by id desc limit 1", (profile_id,)).fetchone()
    hashtags = ((kit or {}).get("extra") or {}).get("hashtags")
    accounts = conn.execute("select * from platform_accounts where profile_id=%s and status<>'disabled' order by platform, id",
                            (profile_id,)).fetchall()
    created, rank = [], {}
    for a in accounts:
        rank[a["platform"]] = rank.get(a["platform"], -1) + 1
        if conn.execute("select 1 from posts where account_id=%s and video_id=%s", (a["id"], video_id)).fetchone():
            continue
        taken = [r["scheduled_for"] for r in conn.execute(
            "select scheduled_for from posts where account_id=%s and scheduled_for is not null and state = any(%s)",
            (a["id"], list(ACTIVE_STATES)))]
        slot = next_free_slot(taken, a, a["platform"], now)
        if slot is None:
            continue
        v = pick_variant(variants, winners, rank[a["platform"]] + a["id"])
        row = add_post(conn, a, v, video_id, slot, build_caption(v["hook_text"], v["label"], hashtags), is_demo)
        created.append(row)
    return created


def add_post(conn, account: dict, variant: dict, video_id: int, slot: datetime, caption: str, is_demo: bool) -> dict:
    """The one place an organic post row is created. Refuses a second variant of the same base video on one account."""
    clash = conn.execute("select id, variant_id from posts where account_id=%s and video_id=%s", (account["id"], video_id)).fetchone()
    if clash:
        raise OrganicRuleViolation(f"account {account['id']} already has a post of video {video_id} (variant {clash['variant_id']}); "
                                   f"organic posting never sends two variants of one video to one account")
    return conn.execute(
        "insert into posts(profile_id, variant_id, video_id, platform, account_id, caption, privacy, ai_label, scheduled_for, is_demo) "
        "values (%s,%s,%s,%s,%s,%s,%s,true,%s,%s) returning *",
        (account["profile_id"], variant["id"], video_id, account["platform"], account["id"], caption,
         account.get("privacy_level") or "private", slot, is_demo)).fetchone()
