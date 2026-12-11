#!/usr/bin/env python3
"""M6 sandbox run: schedule, publish (recorded only), simulated 48 h hook test, winner picking, budget proposal, approval.

Usage: python ci/m6_sandbox.py <status.json>
Env: DATABASE_URL (a throwaway database; the script works in its own schema and drops it at the end).
Nothing here can post or spend: HOOKYARD_SANDBOX is forced on, there are no tokens, and the run counts any attempt to open
a network connection from Python (expected: 0). Data is a fictional demo brand; stats are simulated and flagged.
The status file holds counts, plans (method and url only) and error class names, never a token.
"""
import json
import os
import pathlib
import socket
import sys
import time
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone

os.environ["HOOKYARD_SANDBOX"] = "1"
sys.path[:0] = ["engine", ".", "ci"]

from psycopg.errors import UniqueViolation  # noqa: E402
from psycopg.types.json import Jsonb  # noqa: E402

from hookyard_engine import approvals, departments, queue  # noqa: E402,F401
from hookyard_engine.config import load_settings  # noqa: E402
from hookyard_engine.db import apply_migrations, connect, create_profile  # noqa: E402
from hookyard_engine.platforms import scheduler, simstats  # noqa: E402
from hookyard_engine.platforms.errors import (ApprovalRequired, DisclosureRequired, DuplicatePost,  # noqa: E402
                                              OrganicRuleViolation)
from hookyard_engine.registry import PluginSet  # noqa: E402
from hookyard_engine.worker import run_until_idle  # noqa: E402

NOW = datetime(2026, 12, 14, 6, 0, tzinfo=timezone.utc)
VIDEOS, VARIANTS = 6, 20
ACCOUNTS = {"tiktok": 2, "reels": 2, "shorts": 2}
HOOKS = [  # fictional demo brand, presenter-voice lines, no testimonials, no claims
    "Here is the one thing to check before you buy a trail flask.", "Three seconds: this is how the lid works.",
    "Most people pack their flask wrong. Watch this.", "A flask, a hill and a stopwatch. Here is what happened.",
    "Stop scrolling if you carry a bottle every day.", "This is what is inside a trail flask, piece by piece.",
    "Here is a packing list for a day hike.", "One question to ask before you buy any flask.",
    "Why is the lid shaped like that? Let me show you.", "Three flask myths, checked on camera.",
    "The cup holder test, start to finish.", "Look at the lid before you look at the price.",
    "Here is how I pick a flask for a commute.", "What changes when you rinse it the right way.",
    "Ten seconds to set up your flask for the week.", "A quick tour of the parts nobody talks about.",
    "Do this once and your flask lasts longer.", "The flask question I get asked most.",
    "Here is the side by side, no edits.", "Before you gift a flask, read this."]


def main(out_path: str) -> int:
    t0 = time.time()
    status = {"ok": False, "sandbox": True, "error_classes": []}
    net = {"attempts": 0}
    real_urlopen, real_connect = urllib.request.urlopen, socket.socket.connect

    def blocked_urlopen(*a, **k):
        net["attempts"] += 1
        raise RuntimeError("network blocked in m6_sandbox")

    def counting_connect(self, address, *a):
        if isinstance(address, tuple) and address and address[0] not in ("127.0.0.1", "localhost", "::1"):
            net["attempts"] += 1
            raise RuntimeError("network blocked in m6_sandbox")
        return real_connect(self, address, *a)

    urllib.request.urlopen, socket.socket.connect = blocked_urlopen, counting_connect
    conn = connect()
    schema = "m6_" + uuid.uuid4().hex[:8]
    try:
        conn.execute(f"create schema {schema}")
        conn.execute(f"set search_path to {schema}")
        apply_migrations(conn)
        run(conn, status, net)
    except Exception as exc:  # noqa: BLE001 - report, never print details that could hold secrets
        status["ok"] = False
        status["error_classes"] = sorted(set(status.get("error_classes", [])) | {type(exc).__name__})
    finally:
        urllib.request.urlopen, socket.socket.connect = real_urlopen, real_connect
        try:
            conn.execute(f"drop schema {schema} cascade")
        except Exception:  # noqa: BLE001
            pass
    status["seconds"] = round(time.time() - t0, 1)
    pathlib.Path(out_path).write_text(json.dumps(status, indent=1, default=str))
    print(json.dumps({k: status.get(k) for k in ("ok", "checks_failed", "error_classes", "seconds")}))
    return 0 if status["ok"] else 1


def run(conn, status, net):
    settings = load_settings({"HOOKYARD_PUBLISH": "router", "HOOKYARD_ADS": "meta"})   # the real adapters, sandbox on
    assert settings.sandbox
    plugins = PluginSet(settings)
    refusals, checks = {}, {}

    def refused(name, exc):
        refusals[name] = type(exc).__name__
        status["error_classes"] = sorted(set(status["error_classes"]) | {type(exc).__name__})

    # ---- demo profile, accounts, one base video of 20 variants each (metadata only, no rendering) ----------
    pid = create_profile(conn, "m6-demo", "Hookyard M6 sandbox (demo)", [], is_demo=True)
    accounts = {}
    for platform, n in ACCOUNTS.items():
        for i in range(1, n + 1):
            accounts[f"demo_{platform}_{i}"] = conn.execute(
                "insert into platform_accounts(profile_id, platform, handle, status, is_demo) values (%s,%s,%s,'not_connected',true) "
                "returning id", (pid, platform, f"demo_{platform}_{i}")).fetchone()["id"]
    conn.execute("insert into ad_accounts(profile_id, provider, status, is_demo) values (%s,'meta','not_connected',true)", (pid,))
    hook_ids = [conn.execute("insert into hooks(profile_id, batch_key, text, angle, is_demo) values (%s,'m6',%s,'curiosity',true) returning id",
                             (pid, t)).fetchone()["id"] for t in HOOKS]
    video_ids = []
    for b in range(VIDEOS):
        v = conn.execute("insert into videos(profile_id, state, duration_s, is_demo) values (%s,'made',25,true) returning id", (pid,)).fetchone()["id"]
        video_ids.append(v)
        for i in range(VARIANTS):
            conn.execute("insert into variants(profile_id, video_id, hook_id, label, letter, storage_uri, meta, is_demo) "
                         "values (%s,%s,%s,%s,%s,%s,%s,true)",
                         (pid, v, hook_ids[i], f"Hook {chr(65 + i)}", chr(65 + i), f"stub://m6/video{v}/variant{i}.mp4",
                          Jsonb({"size_bytes": 3_000_000, "metadata_only": True})))
    status["feed"] = {"base_videos": VIDEOS, "variants_per_video": VARIANTS, "accounts": ACCOUNTS}

    def drain():
        return run_until_idle(conn, plugins)

    # ---- 1. schedule ----------------------------------------------------------------------------------------
    for v in video_ids:
        queue.enqueue(conn, "publishing.queue", {"video_id": v, "as_of": NOW.isoformat()}, profile_id=pid, is_demo=True,
                      idempotency_key=f"m6:queue:{v}")
    drain()
    drain()   # idempotent: nothing new
    checks["queued_one_post_per_account_per_video"] = conn.execute(
        "select count(*) as n from posts").fetchone()["n"] == VIDEOS * sum(ACCOUNTS.values())
    checks["nothing_recorded_before_approval"] = plugins.recorder.entries == []
    status["posts_per_account_per_day"] = per_account_day(conn)
    checks["organic_cap_respected"] = all(d["posts"] <= d["cap"] for a in status["posts_per_account_per_day"] for d in a["days"])

    # ---- 2. refusals -------------------------------------------------------------------------------------------
    first = conn.execute("select p.id, p.video_id from posts p join platform_accounts a on a.id=p.account_id "
                         "where a.handle='demo_tiktok_1' order by p.scheduled_for limit 1").fetchone()
    for label, aid in (("no_approval_id", None), ("pending_approval", conn.execute(
            "select id from approvals where kind='post_batch' and (payload->>'video_id')::bigint=%s", (first["video_id"],)).fetchone()["id"])):
        try:
            plugins.publish.publish_post(conn, first["id"], approval_id=aid, now=NOW)
            checks[f"refused_{label}"] = False
        except ApprovalRequired as exc:
            refused(label, exc)
            checks[f"refused_{label}"] = True

    # ---- 3. approve every base video; creatives, test start, releases ---------------------------------------------
    for v in video_ids:   # the organic posts and the paid test are two separate approvals
        for kind in ("post_batch", "ad_test"):
            aid = conn.execute("select id from approvals where kind=%s and (payload->>'video_id')::bigint=%s", (kind, v)).fetchone()["id"]
            approvals.decide(conn, aid, "approved")
    conn.execute("update jobs set payload = payload || %s where type in ('publishing.post_approved','publishing.ad_test_approved')",
                 (Jsonb({"as_of": NOW.isoformat()}),))
    drain()
    checks["every_variant_became_a_test_creative"] = conn.execute("select count(*) as n from ad_tests where creative_ref is not null").fetchone()["n"] == VIDEOS * VARIANTS
    checks["tests_started_equal_budget"] = conn.execute(
        "select count(distinct budget_usd) as b, count(*) filter (where phase='running') as r from ad_tests").fetchone() == {"b": 1, "r": VIDEOS * VARIANTS}

    # disclosure refusal on a queued post
    conn.execute("update posts set ai_label=false where id=%s", (first["id"],))
    appr = conn.execute("select approval_id from posts where id=%s", (first["id"],)).fetchone()["approval_id"]
    try:
        plugins.publish.publish_post(conn, first["id"], approval_id=appr, now=NOW)
        checks["refused_missing_ai_disclosure"] = False
    except DisclosureRequired as exc:
        refused("missing_ai_disclosure", exc)
        checks["refused_missing_ai_disclosure"] = True
    conn.execute("update posts set ai_label=true where id=%s", (first["id"],))

    # rate limit: one account capped at 1 a day, two of its posts released at the same moment
    two = conn.execute("select p.id from posts p join platform_accounts a on a.id=p.account_id where a.handle='demo_tiktok_2' "
                       "order by p.scheduled_for limit 2").fetchall()
    conn.execute("update platform_accounts set organic_daily_cap=1 where handle='demo_tiktok_2'")
    outs = [plugins.publish.publish_post(conn, r["id"], approval_id=conn.execute("select approval_id from posts where id=%s", (r["id"],)).fetchone()["approval_id"], now=NOW) for r in two]
    checks["second_post_same_day_rate_limited"] = [o.state for o in outs] == ["sandboxed", "rate_limited"]
    refusals["rate_limit"] = {"state": outs[1].state, "retry_at": outs[1].retry_at.astimezone(timezone.utc).isoformat() if outs[1].retry_at else None}
    status["error_classes"] = sorted(set(status["error_classes"]) | {"RateLimited"})
    conn.execute("update platform_accounts set organic_daily_cap=null where handle='demo_tiktok_2'")

    # release day by day on a simulated clock
    for d in range(0, 5):
        queue.enqueue(conn, "publishing.tick", {"as_of": (NOW + timedelta(days=d, hours=16)).isoformat()}, profile_id=pid,
                      is_demo=True, idempotency_key=f"m6:tick:{d}")
        drain()
    states = {r["state"]: r["n"] for r in conn.execute("select state, count(*)::int as n from posts group by 1")}
    checks["all_posts_sandboxed"] = states == {"sandboxed": VIDEOS * sum(ACCOUNTS.values())}
    status["post_states"] = states

    # duplicate and organic-rule refusals
    done = conn.execute("select id, approval_id, account_id, video_id, variant_id from posts where state='sandboxed' limit 1").fetchone()
    try:
        plugins.publish.publish_post(conn, done["id"], approval_id=done["approval_id"], now=NOW + timedelta(days=6))
        checks["refused_duplicate"] = False
    except DuplicatePost as exc:
        refused("duplicate_post", exc)
        checks["refused_duplicate"] = True
    acct = conn.execute("select * from platform_accounts where id=%s", (done["account_id"],)).fetchone()
    other = conn.execute("select id from variants where video_id=%s and id<>%s limit 1", (done["video_id"], done["variant_id"])).fetchone()
    try:
        scheduler.add_post(conn, acct, other, done["video_id"], NOW + timedelta(days=9), "second variant", True)
        checks["refused_second_variant_same_account"] = False
    except OrganicRuleViolation as exc:
        refused("second_variant_same_account", exc)
        checks["refused_second_variant_same_account"] = True
    try:
        conn.execute("insert into posts(profile_id, variant_id, video_id, platform, account_id) values (%s,%s,%s,%s,%s)",
                     (pid, other["id"], done["video_id"], acct["platform"], acct["id"]))
        checks["database_index_blocks_second_variant"] = False
    except UniqueViolation:
        checks["database_index_blocks_second_variant"] = True
        status["error_classes"] = sorted(set(status["error_classes"]) | {"UniqueViolation"})
    status["refusals"] = refusals

    # ---- 4. simulated 48 h test, winner picking, budget proposal ---------------------------------------------------
    starts = {r["video_id"]: r["started_at"] for r in conn.execute(
        "select v.video_id, min(t.started_at) as started_at from ad_tests t join variants v on v.id=t.variant_id group by 1")}
    snapshots = []
    for h in (12, 24, 36, 48):
        for v in video_ids:
            queue.enqueue(conn, "testing.evaluate", {"video_id": v, "as_of": (starts[v] + timedelta(hours=h)).isoformat()},
                          profile_id=pid, is_demo=True, idempotency_key=f"m6:eval:{v}:{h}")
        drain()
        c = {r["state"]: r["n"] for r in conn.execute("select state, count(*)::int as n from ad_tests group by 1")}
        snapshots.append({"hours": h, "winner": c.get("winner", 0), "testing": c.get("testing", 0), "paused": c.get("paused", 0),
                          "avg_impressions": int(conn.execute("select avg(impressions) as a from ad_tests").fetchone()["a"] or 0)})
    status["test_snapshots"] = snapshots
    checks["nothing_decided_before_enough_evidence"] = snapshots[0]["winner"] == 0 and snapshots[1]["winner"] == 0 and snapshots[1]["paused"] == 0
    cfg = simstats.SimConfig(seed=int(os.environ.get("HOOKYARD_SIM_SEED", "1")))
    tp = fp = fn = 0
    for v in video_ids:
        ids = [r["id"] for r in conn.execute("select t.id from ad_tests t join variants x on x.id=t.variant_id where x.video_id=%s", (v,))]
        truth = simstats.truth(ids, cfg, group=f"video{v}")
        picked = {r["id"] for r in conn.execute("select t.id from ad_tests t join variants x on x.id=t.variant_id where x.video_id=%s and t.state='winner'", (v,))}
        real = {k for k, x in truth.items() if x["kind"] == "winner"}
        tp, fp, fn = tp + len(picked & real), fp + len(picked - real), fn + len(real - picked)
    status["winner_check_vs_simulated_truth"] = {"true_winners": tp + fn, "picked": tp + fp, "correct": tp, "false_winners": fp, "missed": fn}
    checks["no_false_winners"] = fp == 0
    checks["most_true_winners_found"] = tp >= 0.8 * (tp + fn) if tp + fn else False
    status["test_table"] = {
        "rows": conn.execute("select count(*) as n from ad_tests").fetchone()["n"],
        "by_state": {r["state"]: r["n"] for r in conn.execute("select state, count(*)::int as n from ad_tests group by 1")},
        "all_rows_flagged_simulated": conn.execute("select bool_and(is_simulated) as b from ad_tests").fetchone()["b"],
        "stat_rows": conn.execute("select count(*) as n from ad_stats").fetchone()["n"],
        "stat_rows_flagged_simulated": conn.execute("select bool_and(is_simulated) as b from ad_stats").fetchone()["b"],
        "daily_budget_usd_each": float(conn.execute("select max(budget_usd) as b from ad_tests").fetchone()["b"]),
        "sample_winner": dict(conn.execute("select v.label, t.hold_3s, t.ctr, t.impressions, t.win_prob, t.ci_low, t.ci_high, t.is_simulated "
                                           "from ad_tests t join variants v on v.id=t.variant_id where t.state='winner' order by t.win_prob desc limit 1").fetchone() or {}),
    }
    checks["rows_flagged_simulated"] = status["test_table"]["all_rows_flagged_simulated"] and status["test_table"]["stat_rows_flagged_simulated"]
    props = conn.execute("select id, state, payload from approvals where kind='budget_move' order by id").fetchall()
    status["budget_proposals"] = [{"approval_id": p["id"], "state": p["state"], "winners": p["payload"]["winners"], "extra_usd_per_day": p["payload"]["extra_usd"],
                                   "pauses": p["payload"]["pauses"], "simulated": p["payload"]["simulated"]} for p in props]
    checks["one_proposal_per_video_no_money_moved"] = len(props) == VIDEOS and all(p["state"] == "pending" for p in props) and \
        not [e for e in plugins.recorder.entries if e["action"] == "move_budget"]
    wt = conn.execute("select id from ad_tests where state='winner' limit 1").fetchone()["id"]
    try:
        plugins.ads.change_budget(conn, wt, 15.0, approval_id=props[0]["id"], now=NOW)
        checks["refused_budget_change_without_approval"] = False
    except ApprovalRequired as exc:
        refused("budget_change_without_approval", exc)
        checks["refused_budget_change_without_approval"] = True

    # ---- 5. approve the proposals, re-run -----------------------------------------------------------------------------
    for p in props:
        approvals.decide(conn, p["id"], "approved")
    queue.enqueue(conn, "testing.apply_budgets", {"as_of": (NOW + timedelta(days=8)).isoformat()}, profile_id=pid, is_demo=True, idempotency_key="m6:apply1")
    drain()
    moved = len([e for e in plugins.recorder.entries if e["action"] == "move_budget"])
    for v in video_ids:   # re-run everything: no new proposal, no second application
        queue.enqueue(conn, "testing.evaluate", {"video_id": v, "as_of": (starts[v] + timedelta(hours=60)).isoformat()},
                      profile_id=pid, is_demo=True, idempotency_key=f"m6:eval2:{v}")
    queue.enqueue(conn, "testing.apply_budgets", {"as_of": (NOW + timedelta(days=9)).isoformat()}, profile_id=pid, is_demo=True, idempotency_key="m6:apply2")
    drain()
    moved2 = len([e for e in plugins.recorder.entries if e["action"] == "move_budget"])
    checks["approved_moves_recorded_not_sent"] = moved > 0 and not any(e["executed"] for e in plugins.recorder.entries)
    checks["rerun_is_idempotent"] = moved2 == moved and conn.execute("select count(*) as n from approvals where kind='budget_move'").fetchone()["n"] == VIDEOS
    status["budget_moves"] = {"recorded_changes": moved, "after_rerun": moved2,
                              "applied_approvals": conn.execute("select count(*) as n from approvals where executed_at is not null").fetchone()["n"],
                              "budget_moves_rows_sandbox": conn.execute("select count(*) as n from budget_moves where sandbox").fetchone()["n"]}

    # ---- 6. summaries ------------------------------------------------------------------------------------------------
    status["adapters"] = {"publish": settings.plugin_name("publish"), "ads": settings.plugin_name("ads")}
    status["would_be_calls"] = summarize_calls(plugins.recorder.entries)
    status["network_attempts"] = net["attempts"]
    checks["no_network_attempts"] = net["attempts"] == 0
    checks["nothing_executed"] = not any(e["executed"] for e in plugins.recorder.entries)
    checks["no_token_in_records"] = "Bearer " not in json.dumps(plugins.recorder.entries, default=str)
    status["limits"] = {"organic_default_cap_per_account_per_day": 3, "tiktok_platform_per_day": 15,
                        "instagram_platform_per_day": 50, "youtube_project_per_day": 100}
    status["jobs"] = {r["status"]: r["n"] for r in conn.execute("select status, count(*)::int as n from jobs group by 1")}
    checks["no_dead_jobs"] = "dead" not in status["jobs"]
    status["checks"] = checks
    status["checks_failed"] = sorted(k for k, v in checks.items() if not v)
    status["ok"] = not status["checks_failed"]


def per_account_day(conn) -> list[dict]:
    rows = conn.execute(
        "select a.handle, a.platform, a.organic_daily_cap, (p.scheduled_for at time zone 'UTC')::date as d, count(*)::int as n "
        "from posts p join platform_accounts a on a.id=p.account_id group by 1,2,3,4 order by 1,4").fetchall()
    out = {}
    for r in rows:
        cap = scheduler.effective_cap({"organic_daily_cap": r["organic_daily_cap"]}, r["platform"])
        e = out.setdefault(r["handle"], {"account": r["handle"], "platform": r["platform"], "cap": cap,
                                         "platform_limit": scheduler.PLATFORM_DAILY_MAX[r["platform"]], "days": []})
        e["days"].append({"date": str(r["d"]), "posts": r["n"], "cap": cap})
    return list(out.values())


def summarize_calls(entries) -> dict:
    out = {}
    for e in entries:
        p = e["payload"]
        key = {"publish": p.get("platform"), "upload_creative": "meta_ads", "create_test": "meta_ads", "move_budget": "meta_ads"}.get(e["action"], e["action"])
        s = out.setdefault(key, {"actions": {}, "requests": 0, "sample_plan": None})
        s["actions"][e["action"]] = s["actions"].get(e["action"], 0) + 1
        reqs = p.get("requests", [])
        s["requests"] += len(reqs)
        if s["sample_plan"] is None and reqs:
            s["sample_plan"] = {"action": e["action"], "steps": [f"{r['method']} {r['url'].split('?')[0]}" for r in reqs[:8]],
                                "ai_disclosure": p.get("ai_disclosure")}
    return out


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "m6-status.json"))
