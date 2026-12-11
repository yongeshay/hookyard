"""Approve / Not yet. Each kind of approval starts only its own work:

  post_batch   -> publishing.post_approved   (organic posts released; still sandboxed unless sandbox is off)
  ad_test      -> publishing.ad_test_approved (test creatives uploaded, then testing.start; spends money when live)
  budget_move  -> testing.apply_budgets       (the listed boosts and pauses)
  claims_review -> scripts.claims_review_approved (hook lines the reviewer gave no verdict for, checked by the owner)

The database stamps `given_in_sandbox` and `decided_at` on the row (migration 008 trigger), whoever decides.
The idempotency keys are the same ones the Map and `ci/engine_tick.py` use.
"""
from __future__ import annotations

import psycopg

from . import queue

FOLLOW_UP = {
    "post_batch": ("publishing.post_approved", "publishing.post_approved:approval:{id}"),
    "ad_test": ("publishing.ad_test_approved", "publishing.ad_test_approved:approval:{id}"),
    "budget_move": ("testing.apply_budgets", "testing.apply_budgets:approval:{id}"),
    "claims_review": ("scripts.claims_review_approved", "scripts.claims_review_approved:approval:{id}"),
}


def follow_up(conn: psycopg.Connection, row: dict) -> int | None:
    """Enqueue the job an approved approval starts (idempotent). Returns the job id, or None for other kinds."""
    if row["state"] != "approved" or row["kind"] not in FOLLOW_UP:
        return None
    job_type, key = FOLLOW_UP[row["kind"]]
    payload = {"approval_id": row["id"]}
    vid = (row["payload"] or {}).get("video_id")
    if vid is not None:
        payload["video_id"] = vid
    if row["kind"] in ("post_batch", "ad_test") and vid is None:
        return None
    return queue.enqueue(conn, job_type, payload, profile_id=row["profile_id"], is_demo=row["is_demo"],
                         idempotency_key=key.format(id=row["id"]))


def decide(conn: psycopg.Connection, approval_id: int, state: str) -> dict:
    if state not in ("approved", "not_yet"):
        raise ValueError("state must be 'approved' or 'not_yet'")
    row = conn.execute(
        "update approvals set state=%s, decided_at=now() where id=%s and state='pending' returning *",
        (state, approval_id)).fetchone()
    if row is None:
        raise ValueError(f"approval {approval_id} not found or already decided")
    follow_up(conn, row)
    return row
