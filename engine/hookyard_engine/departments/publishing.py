"""Publishing: Scheduler (organic posts) and Ad uploader (test creatives). Nothing posts and no ad runs until a human
approves; with sandbox on (default) approved posts are recorded, never sent.

Flow: variants -> publishing.queue (organic posts planned; TWO approvals: `post_batch` for the organic posts and
`ad_test` for the paid hook test with its maximum spend) -> owner approves each one separately ->
publishing.post_approved (organic posts released to the queue; no ads) -> publishing.tick (finds due posts) ->
publishing.post_one (one post per job, outside any transaction, claim committed before the send).
Separately: ad_test approved -> publishing.ad_test_approved (Ad uploader sends every variant as a test creative) ->
testing.start.
"""
from __future__ import annotations

import os
from datetime import datetime

from ..agents import handler
from ..platforms import guard, publisher, scheduler
from ..platforms.errors import Refusal
from ..platforms.http import FileBody
from ..slots import Publish
from .. import clock, queue

TEST_DAILY_USD = float(os.environ.get("HOOKYARD_TEST_DAILY_USD", "5.0"))   # per variant per day, equal for all
TEST_HOURS = float(os.environ.get("HOOKYARD_TEST_HOURS", "48"))


def _now(payload) -> datetime:
    raw = (payload or {}).get("as_of")
    return clock.parse(raw) if raw else clock.now()


def _loader(ctx):
    def load(fb: FileBody) -> bytes:
        return ctx.plugins.storage.read_uri(fb.uri)[fb.start:fb.end + 1]
    return load


def ad_test_terms(n_variants: int) -> dict:
    """What an ad test can spend, stated per day and in total. Goes into the ad_test approval word for word."""
    total_daily = round(n_variants * TEST_DAILY_USD, 2)
    return {"variants": n_variants, "daily_usd_each": TEST_DAILY_USD, "total_daily_usd": total_daily, "hours": TEST_HOURS,
            "max_total_usd": round(total_daily * TEST_HOURS / 24, 2), "unit": "per_day",
            "units": {"daily_usd_each": "usd per day per variant", "total_daily_usd": "usd per day, all variants",
                      "max_total_usd": "usd in total for the whole test"},
            "spends_money": True}


@handler("publishing.queue", "publishing")
def queue_posts(ctx, payload):
    guard.require_not_spec_test(ctx.conn, ctx.profile_id, "publishing.queue")
    video_id, now = payload["video_id"], _now(payload)
    n_variants = ctx.conn.execute("select count(*) as n from variants where video_id=%s", (video_id,)).fetchone()["n"]
    if ctx.plugins.settings.sandbox:
        scheduler.ensure_placeholder_accounts(ctx.conn, ctx.profile_id, ctx.is_demo, Publish.PLATFORMS)
    made = scheduler.schedule_video(ctx.conn, ctx.profile_id, video_id, now, ctx.is_demo)
    posts = ctx.conn.execute("select p.platform, p.scheduled_for, a.handle, v.label from posts p "
                             "join platform_accounts a on a.id=p.account_id join variants v on v.id=p.variant_id "
                             "where p.video_id=%s order by p.id", (video_id,)).fetchall()

    def existing(kind):
        r = ctx.conn.execute("select id from approvals where profile_id=%s and kind=%s and renewed_from is null "
                             "and (payload->>'video_id')::bigint=%s order by id limit 1", (ctx.profile_id, kind, video_id)).fetchone()
        return r["id"] if r else None

    # 1. organic posts only: approving this never starts paid ads
    approval_id = existing(guard.POST_KIND) or ctx.insert("approvals", kind=guard.POST_KIND, payload={
        "video_id": video_id, "variants": n_variants, "platforms": list(Publish.PLATFORMS),
        "organic_posts": len(posts), "spends_money": False,
        "summary": f"{len(posts)} organic posts of one video (one variant per account); no ad spend",
        "organic": [{"platform": p["platform"], "account": p["handle"], "variant": p["label"],
                     "at": p["scheduled_for"].isoformat() if p["scheduled_for"] else None} for p in posts]})
    # 2. the paid hook test is its own approval, with its maximum spend stated per day and in total
    terms = ad_test_terms(n_variants)
    test_id = None
    if n_variants:
        test_id = existing(guard.AD_TEST_KIND) or ctx.insert("approvals", kind=guard.AD_TEST_KIND, payload={
            "video_id": video_id, **terms,
            "summary": (f"Paid hook test: {n_variants} variants at ${TEST_DAILY_USD:.2f} a day each "
                        f"(${terms['total_daily_usd']:.2f} a day) for {TEST_HOURS:.0f} h: at most "
                        f"${terms['max_total_usd']:.2f} in total")})
    ctx.log("Scheduler", f"{len(made)} organic posts planned ({len(posts)} for this video, one variant per account); "
                         f"waiting for your approval", "waiting_for_you")
    if test_id:
        ctx.log("Ad uploader", f"paid test of {n_variants} hooks proposed: at most ${terms['max_total_usd']:.2f} in total "
                               f"(${terms['total_daily_usd']:.2f} a day); waiting for its own approval", "waiting_for_you")
    return {"posts": len(posts), "new": len(made), "approval_id": approval_id, "ad_test_approval_id": test_id}


def _approval_for(ctx, payload, kind, video_id):
    aid = payload.get("approval_id") or guard.find_approval(ctx.conn, kind, ctx.profile_id, video_id)
    return guard.require_approval(ctx.conn, aid, kind, ctx.profile_id, video_id,
                                  live=not ctx.plugins.settings.sandbox)["id"]


@handler("publishing.post_approved", "publishing")
def post_approved(ctx, payload):
    """Runs only after a post_batch approval. Releases the organic posts; never touches ads."""
    video_id = payload["video_id"]
    approval_id = _approval_for(ctx, payload, guard.POST_KIND, video_id)
    n = ctx.conn.execute("update posts set state='queued', approval_id=%s where video_id=%s "
                         "and state in ('awaiting_approval','queued','rate_limited')",
                         (approval_id, video_id)).rowcount
    mode = "sandbox: recorded, nothing went live" if ctx.plugins.settings.sandbox else "live"
    ctx.log("Scheduler", f"{n} posts released to the queue ({mode})")
    ctx.next_job("publishing.tick", {"as_of": payload.get("as_of")}, f"first:{video_id}:{approval_id}")
    return {"posts": n, "approval_id": approval_id}


@handler("publishing.ad_test_approved", "publishing")
def ad_test_approved(ctx, payload):
    """Runs only after an ad_test approval: every variant becomes a test creative, then the test starts."""
    video_id, now = payload["video_id"], _now(payload)
    approval_id = _approval_for(ctx, payload, guard.AD_TEST_KIND, video_id)
    ads = ctx.plugins.ads
    variants = ctx.conn.execute("select id from variants where video_id=%s and state='done' order by id", (video_id,)).fetchall()
    sent = 0
    for v in variants:
        ctx.conn.execute(
            "insert into ad_tests(profile_id, variant_id, platform, ad_platform, phase, budget_usd, is_demo, is_simulated, sandbox) "
            "values (%s,%s,'reels','meta','creative',%s,%s,%s,%s) on conflict (variant_id, platform) do nothing",
            (ctx.profile_id, v["id"], TEST_DAILY_USD, ctx.is_demo, ctx.plugins.settings.sandbox, ctx.plugins.settings.sandbox))
        t = ctx.conn.execute("select id, creative_ref from ad_tests where variant_id=%s and platform='reels'", (v["id"],)).fetchone()
        if t["creative_ref"]:
            continue
        ads.upload_creative(ctx.conn, t["id"], approval_id=approval_id, now=now, file_loader=_loader(ctx))
        sent += 1
    mode = "sandbox: recorded, nothing went live" if ctx.plugins.settings.sandbox else "live"
    ctx.log("Ad uploader", f"{sent} variants sent as test creatives ({mode})")
    ctx.next_job("testing.start", {"video_id": video_id, "as_of": payload.get("as_of"), "approval_id": approval_id},
                 str(video_id))
    return {"creatives": sent, "approval_id": approval_id}


@handler("publishing.tick", "publishing")
def tick(ctx, payload):
    """Find posts that are due and give each its own job (one live send per job, outside any transaction). Posts left
    in `publishing` by a worker that went quiet (stale heartbeat) get a job too: it reconciles, it never resends."""
    now = _now(payload)
    due = ctx.conn.execute(
        "select id, attempts, approval_id, state, coalesce(next_attempt_at, heartbeat_at) as mark from posts "
        "where profile_id=%s and ((state in ('queued','rate_limited') and coalesce(next_attempt_at, scheduled_for) <= %s) "
        "or (state='publishing' and coalesce(heartbeat_at, '-infinity') < clock_timestamp() - make_interval(secs => %s) "
        "    and coalesce(next_attempt_at, '-infinity') <= %s)) "
        "order by scheduled_for, id limit 200",
        (ctx.profile_id, now, publisher.VISIBILITY_TIMEOUT_S, now)).fetchall()
    for p in due:
        mark = p["mark"].isoformat() if p["mark"] else ""
        ctx.next_job("publishing.post_one", {"post_id": p["id"], "as_of": payload.get("as_of")},
                     f"{p['id']}:{p['attempts']}:{p['approval_id']}:{p['state']}:{mark}")
    nxt = ctx.conn.execute(
        "select min(coalesce(next_attempt_at, scheduled_for)) as t from posts where profile_id=%s "
        "and state in ('queued','rate_limited') and coalesce(next_attempt_at, scheduled_for) > %s", (ctx.profile_id, now)).fetchone()["t"]
    if nxt and not payload.get("as_of"):    # a simulated clock drives its own ticks
        queue.enqueue(ctx.conn, "publishing.tick", {}, profile_id=ctx.profile_id, is_demo=ctx.is_demo, run_after=nxt,
                      idempotency_key=f"publishing.tick:{ctx.profile_id}:{nxt.isoformat()}")
    return {"due": len(due)}


@handler("publishing.post_one", "publishing", long_running=True)
def post_one(ctx, payload):
    """Long-running on purpose: the live send must not sit inside the job's transaction (see platforms/publisher.py)."""
    now = _now(payload)
    post = ctx.conn.execute("select id, video_id, approval_id, platform from posts where id=%s", (payload["post_id"],)).fetchone()
    approval_id = post["approval_id"] or guard.find_approval(ctx.conn, guard.POST_KIND, ctx.profile_id, post["video_id"])
    try:
        out = ctx.plugins.publish.publish_post(ctx.conn, post["id"], approval_id=approval_id, now=now,
                                               file_loader=_loader(ctx), on_beat=ctx.heartbeat)
    except Refusal as exc:   # nothing was sent; the post row is left as it was
        ctx.log("Scheduler", f"post {post['id']} ({post['platform']}) refused: {type(exc).__name__}", "failed")
        return {"refused": type(exc).__name__}
    status = {"posted": "done", "sandboxed": "done", "needs_check": "waiting_for_you", "publishing": "done",
              "queued": "done"}.get(out.state, "failed")
    ctx.log("Scheduler", f"post {post['id']} ({post['platform']}): {out.state}"
                         + (f" ({out.issue})" if out.issue else ""), status)
    return {"state": out.state, "issue": out.issue}
