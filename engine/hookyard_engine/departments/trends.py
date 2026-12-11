"""Trend Research: official-API sources plus a labelled seed library -> ranked formats and hooks with evidence."""
import os
from .. import clock
from ..agents import handler


def _int_env(name: str, default: int) -> int:
    try:
        return max(1, int(os.environ.get(name) or default))
    except ValueError:
        return default


@handler("pipeline.start_brief", "trends")
def start_brief_job(ctx, payload):
    """The product's "Start making videos" button. Payload {"profile_id": id}; the dashboard uses the idempotency key
    start_brief:<profile_id>:<YYYY-MM-DD>, so one click per profile per day starts at most one batch. Reads the
    profile's newest brand kit and enqueues the first stage (trends.scan) for a batch salted with the day."""
    from ..brandkit import load_brief
    from ..pipeline import start_brief
    pid = int(payload.get("profile_id") or ctx.profile_id or 0)
    profile = ctx.conn.execute("select * from profiles where id=%s", (pid,)).fetchone()
    if profile is None:
        return {"started": False, "reason": f"profile {pid} does not exist"}
    ctx.profile = profile
    try:
        brief = load_brief(ctx.conn, pid)
    except LookupError:
        ctx.log("Trend scanner", "cannot start: this brand has no brand kit yet (add the brief first)", "failed")
        return {"started": False, "reason": "no brand kit"}
    day = payload.get("day") or clock.day_key()
    job_id = start_brief(ctx.conn, pid, brief, n_hooks=_int_env("HOOKYARD_RUN_HOOKS", 50),
                         base_videos=_int_env("HOOKYARD_RUN_BASE_VIDEOS", 1), variants=_int_env("HOOKYARD_RUN_VARIANTS", 20),
                         max_scripts=_int_env("HOOKYARD_RUN_MAX_SCRIPTS", 8), salt=day)
    ctx.log("Trend scanner", f"start requested: a new batch for {brief.get('product', 'the product')} is queued")
    return {"started": True, "first_job": job_id, "day": day}


@handler("trends.scan", "trends")
def scan(ctx, payload):
    trends = ctx.plugins.trends
    items = trends.fetch(ctx.profile, limit=payload.get("limit", 40), brief=payload.get("brief"))
    for it in items:
        ctx.insert("trends", kind=it["kind"], title=it["title"], evidence_url=it.get("evidence_url"),
                   score=it.get("score"), source=it.get("source", "unknown"), evidence=it.get("evidence"),
                   observed=it.get("observed"), data=it.get("data", {}))
    kinds = {k: sum(1 for i in items if i["kind"] == k) for k in ("format", "hook", "sound", "ad")}
    sources: dict[str, int] = {}
    for i in items:
        sources[i.get("source", "unknown")] = sources.get(i.get("source", "unknown"), 0) + 1
    status = trends.status()
    live = sum(n for s, n in sources.items() if s not in ("seed", "stub"))
    ctx.log("Trend scanner", f"{len(items)} items from {len(sources)} sources ({live} live, {len(items) - live} seed library)")
    ctx.log("Hook miner", f"{kinds['hook']} hook structures")
    ctx.log("Format spotter", f"{kinds['format']} formats")
    ctx.log("Ad library reader", f"{kinds['ad']} ads read" if kinds["ad"] else "no ad source active", "done")
    ctx.next_job("scripts.hooks", {k: payload[k] for k in ("brief", "batch_key", "n_hooks", "base_videos", "variants", "max_scripts")
                                   if k in payload}, payload["batch_key"])
    return {"trends": len(items), "by_source": sources, "source_status": status}
