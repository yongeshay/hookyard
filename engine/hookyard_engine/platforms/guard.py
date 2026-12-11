"""Hard preconditions of the adapter layer. Every state-changing adapter call goes through these first,
before sandbox handling, so a missing approval or disclosure refuses the call even when sandbox is later turned off.

What one approval covers (acceptance fix 1):
  post_batch   organic posts of one base video. Never any ad spend.
  ad_test      the paid hook test of one base video (creatives + campaign). Its payload states the maximum spend:
               daily_usd_each (per variant per day), total_daily_usd (per day), hours, max_total_usd (total).
  budget_move  the listed budget changes (boosts AND pauses); payload carries extra_usd_per_day and max_total_usd.
For a LIVE action (sandbox off) the approval must also have been decided with the database sandbox switch off and
after it was turned off (`approvals.given_in_sandbox = false`, `decided_at > off_since`)."""
from __future__ import annotations

import psycopg

from .. import sandbox_state
from ..config import load_settings
from .errors import ApprovalRequired, DisclosureRequired, SpecTestRefused

POST_KIND, BUDGET_KIND, AD_TEST_KIND = "post_batch", "budget_move", "ad_test"


def require_not_spec_test(conn: psycopg.Connection, profile_id: int | None, action: str) -> None:
    """Hard refusal for spec-test profiles (hookyard_engine/brands.py): checked first by every scheduling, publishing and
    ad-test path, before approvals and before the sandbox switch, so no mode and no approval can get round it."""
    from ..brands import is_spec_test
    if is_spec_test(conn, profile_id):
        raise SpecTestRefused(f"{action}: profile {profile_id} is a spec test (not affiliated with the brand); "
                              "it is never scheduled, published or advertised")


def require_approval(conn: psycopg.Connection, approval_id: int | None, kind: str, profile_id: int,
                     video_id: int | None = None, *, live: bool | None = None) -> dict:
    """Refuses any spec-test profile first (require_not_spec_test).
The approval row must exist, be of this kind, belong to the profile, be in state `approved`, and (when a video
    is given) be about that video. With `live` (default: the runner's sandbox switch is off) it must also be valid for
    a live action (see require_live). Returns the row."""
    require_not_spec_test(conn, profile_id, kind)
    if not approval_id:
        raise ApprovalRequired(f"{kind}: no approval id given")
    row = conn.execute("select * from approvals where id=%s", (approval_id,)).fetchone()
    if row is None:
        raise ApprovalRequired(f"{kind}: approval {approval_id} does not exist")
    if row["profile_id"] != profile_id or row["kind"] != kind:
        raise ApprovalRequired(f"{kind}: approval {approval_id} is not a {kind} approval of this profile")
    if row["state"] != "approved":
        raise ApprovalRequired(f"{kind}: approval {approval_id} is {row['state']}, not approved")
    if video_id is not None and (row["payload"] or {}).get("video_id") != video_id:
        raise ApprovalRequired(f"{kind}: approval {approval_id} does not cover video {video_id}")
    if live is None:
        live = not load_settings().sandbox
    if live:
        require_live(conn, row, kind)
    return row


def require_live(conn: psycopg.Connection, row: dict, kind: str) -> None:
    """An approval may authorise a live action only if the owner gave it with sandbox OFF, after it was turned off."""
    aid = row["id"]
    if (row["payload"] or {}).get("sandbox_only"):
        # decided by a rehearsal stand-in, not by the owner: good for recording in sandbox, never for a live send
        raise ApprovalRequired(f"{kind}: approval {aid} is sandbox-only (not decided by the owner)")
    st = sandbox_state.get(conn)
    if st.on:
        raise ApprovalRequired(f"{kind}: the database sandbox switch is on; nothing live may run")
    if row.get("given_in_sandbox") is not False:
        raise ApprovalRequired(f"{kind}: approval {aid} was given while sandbox was on; it never authorises a live action "
                               f"(approve again with sandbox off)")
    if row.get("decided_at") is None or row["decided_at"] <= st.off_since:
        raise ApprovalRequired(f"{kind}: approval {aid} predates the moment sandbox was turned off; approve again")


def find_approval(conn: psycopg.Connection, kind: str, profile_id: int, video_id: int) -> int | None:
    """Latest approved approval of this kind for the video, or None. Convenience for departments; the adapter
    still verifies the row it is handed."""
    row = conn.execute(
        "select id from approvals where profile_id=%s and kind=%s and state='approved' "
        "and (payload->>'video_id')::bigint = %s order by id desc limit 1", (profile_id, kind, video_id)).fetchone()
    return row["id"] if row else None


def require_disclosure(*, is_ai_presenter: bool, ai_disclosed: bool, where: str) -> bool:
    """Returns the value to put in the platform's AI field. An AI-presenter video must be disclosed."""
    if is_ai_presenter and not ai_disclosed:
        raise DisclosureRequired(f"{where}: AI-presenter video without the AI-generated disclosure")
    return bool(is_ai_presenter)
