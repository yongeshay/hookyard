"""Testing: Hook tester starts tests and reads stats, Winner picker marks Winner / Testing / Paused only on enough
evidence (see platforms/hookstats.py), Budget mover proposes money moves and never moves money itself: it writes a
`budget_move` approval, and only after that approval is `approved` does it ask the ads adapter to change budgets (the
adapter checks the approval again; in sandbox the change is recorded, not made)."""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from psycopg.types.json import Jsonb

from .. import clock, queue
from ..agents import handler
from ..platforms import guard, hookstats
from ..platforms.errors import Refusal

BOOST_USD = float(os.environ.get("HOOKYARD_WINNER_BOOST_USD", "10.0"))   # extra daily budget per winner
EVAL_EVERY_H, EVAL_UNTIL_H = 6, 72


def _now(payload) -> datetime:
    raw = (payload or {}).get("as_of")
    return clock.parse(raw) if raw else clock.now()


@handler("testing.start", "testing")
def start(ctx, payload):
    video_id, now = payload["video_id"], _now(payload)
    approval_id = payload.get("approval_id") or guard.find_approval(ctx.conn, guard.AD_TEST_KIND, ctx.profile_id, video_id)
    res = ctx.plugins.ads.start_test(ctx.conn, video_id, approval_id=approval_id, now=now)
    mode = "sandbox: recorded, nothing spent" if ctx.plugins.settings.sandbox else "live"
    ctx.log("Hook tester", f"test started: {res['tests']} hooks, equal daily budget ({mode})")
    queue.enqueue(ctx.conn, "testing.evaluate", {"video_id": video_id, "as_of": payload.get("as_of")},
                  profile_id=ctx.profile_id, is_demo=ctx.is_demo, idempotency_key=f"testing.evaluate:{video_id}:first")
    return res


@handler("testing.evaluate", "testing")
def evaluate(ctx, payload):
    video_id, now = payload["video_id"], _now(payload)
    rows = ctx.plugins.ads.read_stats(ctx.conn, video_id, as_of=now)
    if not rows:
        return {"tests": 0}
    hours, simulated = rows[0]["hours"], any(r["is_simulated"] for r in rows)
    for r in rows:
        ctx.conn.execute(
            "insert into ad_stats(test_id, profile_id, as_of, hours, impressions, views_3s, clicks, spend_usd, hold_3s, ctr, "
            "is_simulated, is_demo) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) on conflict (test_id, as_of) do nothing",
            (r["test_id"], ctx.profile_id, now, round(hours, 2), r["impressions"], r["views_3s"], r["clicks"], r["spend_usd"],
             r["hold_3s"], r["ctr"], r["is_simulated"], ctx.is_demo))
    verdicts = hookstats.evaluate({r["test_id"]: (r["views_3s"], r["impressions"]) for r in rows}, hours, seed=video_id)
    counts = {"winner": 0, "testing": 0, "paused": 0}
    for r in rows:
        v = verdicts[r["test_id"]]
        counts[v.state] += 1
        ctx.conn.execute(
            "update ad_tests set hold_3s=%s, ctr=%s, impressions=%s, views_3s=%s, clicks=%s, spend_usd=%s, state=%s, "
            "win_prob=%s, ci_low=%s, ci_high=%s, is_simulated=%s, evidence=%s, updated_at=%s where id=%s",
            (r["hold_3s"], r["ctr"], r["impressions"], r["views_3s"], r["clicks"], r["spend_usd"], v.state, v.p_better,
             v.ci_low, v.ci_high, r["is_simulated"],
             Jsonb({"reason": v.reason, "p_better": round(v.p_better, 4), "p_worse": round(v.p_worse, 4),
                    "baseline": round(v.baseline, 4), "hours": round(hours, 1), "is_simulated": r["is_simulated"],
                    "rule": {"min_impressions": hookstats.MIN_IMPRESSIONS, "min_hours": hookstats.MIN_HOURS,
                             "lift": hookstats.LIFT, "win_prob": hookstats.WIN_PROB}}), now, r["test_id"]))
    tag = " (simulated stats)" if simulated else ""
    ctx.log("Hook tester", f"{len(rows)} hooks measured at {hours:.0f} h{tag}")
    ctx.log("Winner picker", f"{counts['winner']} winners, {counts['testing']} testing, {counts['paused']} paused{tag}")
    proposed = _propose(ctx, video_id, simulated, hours, now)
    applied = apply_approved_moves(ctx, now)
    if hours < EVAL_UNTIL_H and not payload.get("as_of"):
        nxt = now + timedelta(hours=EVAL_EVERY_H)
        queue.enqueue(ctx.conn, "testing.evaluate", {"video_id": video_id}, profile_id=ctx.profile_id, is_demo=ctx.is_demo,
                      run_after=nxt, idempotency_key=f"testing.evaluate:{video_id}:{int(hours // EVAL_EVERY_H) + 1}")
    return {**counts, "proposal": proposed, "applied": applied}


def remaining_days(ends_at: datetime | None, now: datetime) -> float:
    """Days of spend a daily-budget change can still cause: the rest of the test window, at least one day."""
    if ends_at is None:
        return 1.0
    return max(1.0, round((ends_at - now).total_seconds() / 86400, 3))


def proposal_summary(winners: int, extra_per_day: float, max_total: float, pauses: int, frees_per_day: float,
                     remaining_h: float) -> str:
    text = (f"{winners} winner{'s' if winners != 1 else ''} want ${extra_per_day:.0f} more ad spend per day "
            f"(at most ${max_total:.0f} in total over the remaining {remaining_h:.0f} h of the test)")
    if pauses:
        text += (f"; approving also pauses {pauses} losing ad{'s' if pauses != 1 else ''} "
                 f"(frees ${frees_per_day:.0f} a day)")
    return text


def _propose(ctx, video_id: int, simulated: bool, hours: float, now: datetime) -> int | None:
    """Budget mover, step 1: write a proposal. Never touches the adapter."""
    tests = ctx.conn.execute(
        "select t.id, t.state, t.budget_usd, t.ends_at, v.label from ad_tests t join variants v on v.id=t.variant_id "
        "where v.video_id=%s and t.phase='running' order by t.id", (video_id,)).fetchall()
    win = [t for t in tests if t["state"] == "winner"]
    pause = [t for t in tests if t["state"] == "paused" and float(t["budget_usd"]) > 0]
    if not win:
        ctx.log("Budget mover", "no budget to move")
        return None
    days = remaining_days(max((t["ends_at"] for t in tests if t["ends_at"]), default=None), now)
    moves = ([{"test_id": t["id"], "variant": t["label"], "kind": "boost", "from_usd": float(t["budget_usd"]),
               "to_usd": float(t["budget_usd"]) + BOOST_USD, "extra_usd_per_day": BOOST_USD,
               "max_extra_total_usd": round(BOOST_USD * days, 2)} for t in win]
             + [{"test_id": t["id"], "variant": t["label"], "kind": "pause", "from_usd": float(t["budget_usd"]), "to_usd": 0.0,
                 "extra_usd_per_day": 0.0, "max_extra_total_usd": 0.0}
                for t in pause])
    extra = len(win) * BOOST_USD
    frees = sum(float(t["budget_usd"]) for t in pause)
    max_total = round(sum(m["max_extra_total_usd"] for m in moves), 2)
    payload = {"video_id": video_id, "winners": len(win), "extra_usd": extra, "extra_usd_per_day": extra,
               "max_total_usd": max_total, "remaining_days": days, "remaining_hours": round(days * 24, 1),
               "winner_test_ids": [t["id"] for t in win], "pauses": len(pause), "paused_variants": [t["label"] for t in pause],
               "frees_usd_per_day": frees, "moves": moves, "unit": "per_day",
               "units": {"extra_usd": "usd per day", "extra_usd_per_day": "usd per day", "frees_usd_per_day": "usd per day",
                         "max_total_usd": "usd in total until the test ends"},
               "spends_money": True, "simulated": simulated, "evidence_hours": round(hours, 1),
               "summary": proposal_summary(len(win), extra, max_total, len(pause), frees, days * 24)}
    rows = ctx.conn.execute("select id, state, payload from approvals where profile_id=%s and kind='budget_move' "
                            "and (payload->>'video_id')::bigint=%s order by id", (ctx.profile_id, video_id)).fetchall()
    same = [r for r in rows if sorted((r["payload"] or {}).get("winner_test_ids", [])) == payload["winner_test_ids"]]
    if same:                       # already proposed for these winners, in any state: do not nag or double-count
        return same[-1]["id"]
    pending = [r for r in rows if r["state"] == "pending"]
    if pending:                    # the winners changed before the owner decided: update the open proposal
        ctx.conn.execute("update approvals set payload=%s where id=%s", (Jsonb(payload), pending[-1]["id"]))
        approval_id = pending[-1]["id"]
    else:
        approval_id = ctx.insert("approvals", kind="budget_move", payload=payload)
    ctx.log("Budget mover", payload["summary"], "waiting_for_you")
    return approval_id


def apply_approved_moves(ctx, now: datetime) -> list[dict]:
    """Budget mover, step 2: only approved proposals, once each. The adapter re-checks the approval for every move."""
    out = []
    for a in ctx.conn.execute("select * from approvals where profile_id=%s and kind='budget_move' and state='approved' "
                              "and executed_at is null order by id", (ctx.profile_id,)).fetchall():
        results = []
        for m in (a["payload"] or {}).get("moves", []):
            try:
                results.append(ctx.plugins.ads.change_budget(ctx.conn, m["test_id"], m["to_usd"], approval_id=a["id"], now=now))
            except Refusal as exc:
                results.append({"test_id": m["test_id"], "state": "refused", "reason": type(exc).__name__})
        sandbox = ctx.plugins.settings.sandbox
        ctx.conn.execute("update approvals set executed_at=%s, executed_result=%s where id=%s",
                         (now, Jsonb({"sandbox": sandbox, "results": results}), a["id"]))
        extra = float((a["payload"] or {}).get("extra_usd") or 0)
        ctx.conn.execute("insert into budget_moves(profile_id, approval_id, amount_usd, status, sandbox, is_demo) "
                         "values (%s,%s,%s,'approved',%s,%s) on conflict (approval_id) where approval_id is not null do nothing",
                         (ctx.profile_id, a["id"], extra, sandbox, ctx.is_demo))
        ctx.log("Budget mover", f"approved move applied: {len(results)} changes ({'sandbox: recorded only' if sandbox else 'live'})")
        out.append({"approval_id": a["id"], "results": results})
    return out


@handler("testing.apply_budgets", "testing")
def apply_budgets(ctx, payload):
    return {"applied": apply_approved_moves(ctx, _now(payload))}
