"""The sandbox switch as the database sees it (global setting `sandbox_state`).

A live action needs BOTH switches off: the runner's `HOOKYARD_SANDBOX=0` and this database switch. The database switch
is what stamps every approval (`approvals.given_in_sandbox`, set by a trigger in migration 008), so an approval tapped
while sandbox was on can never authorise a live post, ad test or budget change, even after sandbox is turned off.

Turning the switch off records `off_since`; approvals decided before that moment are not valid for live actions, and
every approved post batch that still has unposted posts gets a fresh pending approval (`renewed_from`), so the owner
approves again with sandbox off.

    python -m hookyard_engine.sandbox_state status
    python -m hookyard_engine.sandbox_state on
    python -m hookyard_engine.sandbox_state off --i-understand-this-allows-live-posting
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime

import psycopg

from . import clock
from psycopg.types.json import Jsonb

KEY = "sandbox_state"


@dataclass(frozen=True)
class SandboxState:
    on: bool
    off_since: datetime | None
    changed_at: str | None = None


def get(conn: psycopg.Connection) -> SandboxState:
    """Missing or unreadable row = sandbox on."""
    row = conn.execute("select value from settings where profile_id is null and key=%s", (KEY,)).fetchone()
    v = (row or {}).get("value") or {}
    on = v.get("on")
    if on is not False:
        return SandboxState(True, None, v.get("changed_at"))
    raw = v.get("off_since")
    try:
        off = clock.parse(raw) if raw else None
    except (TypeError, ValueError):
        off = None
    if off is None:            # off without a timestamp: treat as on (fail closed)
        return SandboxState(True, None, v.get("changed_at"))
    return SandboxState(False, off, v.get("changed_at"))


def set_sandbox(conn: psycopg.Connection, on: bool, by: str = "engine") -> dict:
    """Flip the database switch. Turning it off stamps `off_since` with the database clock and renews approvals."""
    with conn.transaction():
        now = conn.execute("select clock_timestamp() as t").fetchone()["t"]
        value = {"on": bool(on), "changed_at": now.isoformat(), "off_since": None if on else now.isoformat(), "by": by}
        conn.execute(
            "insert into settings(profile_id, key, value) values (null, %s, %s) "
            "on conflict (key) where profile_id is null do update set value = excluded.value, updated_at = now()",
            (KEY, Jsonb(value)))
        renewed = [] if on else renew_approvals(conn)
    return {**value, "renewed": renewed}


def renew_approvals(conn: psycopg.Connection) -> list[int]:
    """Approved post batches given in sandbox (or before the switch) whose posts are not all out get a fresh pending
    approval. Ad tests and budget moves run in sandbox were simulations: they are not carried over (a live test needs
    its own new proposal and approval)."""
    rows = conn.execute(
        """select a.* from approvals a
           where a.kind = 'post_batch' and a.state = 'approved' and coalesce(a.given_in_sandbox, true)
             and exists (select 1 from posts p where (p.video_id)::text = a.payload->>'video_id' and p.profile_id = a.profile_id
                         and p.state in ('awaiting_approval','queued','rate_limited'))
             and not exists (select 1 from approvals r where r.renewed_from = a.id)""").fetchall()
    made = []
    for a in rows:
        payload = {**(a["payload"] or {}), "renewed_because": "sandbox was turned off: approve again for live posting"}
        made.append(conn.execute(
            "insert into approvals(profile_id, kind, payload, is_demo, renewed_from) values (%s,%s,%s,%s,%s) returning id",
            (a["profile_id"], a["kind"], Jsonb(payload), a["is_demo"], a["id"])).fetchone()["id"])
    return made


def main(argv=None) -> int:
    from .db import connect
    ap = argparse.ArgumentParser(description="Database sandbox switch")
    ap.add_argument("action", choices=["status", "on", "off"])
    ap.add_argument("--i-understand-this-allows-live-posting", dest="sure", action="store_true")
    a = ap.parse_args(argv)
    conn = connect()
    if a.action == "status":
        st = get(conn)
        print({"on": st.on, "off_since": st.off_since.isoformat() if st.off_since else None})
        return 0
    if a.action == "off" and not a.sure:
        print("refused: pass --i-understand-this-allows-live-posting (and set HOOKYARD_SANDBOX=0 on the runner)")
        return 2
    out = set_sandbox(conn, a.action == "on", by="cli")
    print({"on": out["on"], "renewed_approvals": len(out["renewed"])})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
