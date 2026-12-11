"""End to end on stub plug-ins: one brief in, rows out at every stage. Needs Postgres."""
import pytest

from hookyard_engine import approvals, queue
from hookyard_engine.agents import AGENTS, HANDLERS
from hookyard_engine.config import load_settings
from hookyard_engine.db import create_profile
from hookyard_engine.pipeline import start_brief
from hookyard_engine.registry import PluginSet
from hookyard_engine.worker import run_until_idle
from hookyard_engine import departments  # noqa: F401

CLAIMS = ["Gentle on sensitive skin", "Reduces the look of redness"]


def count(conn, table, where="true"):
    return conn.execute(f"select count(*) n from {table} where {where}").fetchone()["n"]


def test_agents_registered_for_every_department():
    assert len(AGENTS) == 23
    assert {a.department for a in AGENTS.values()} == {
        "trends", "scripts", "creators", "voice", "edit", "variants", "publishing", "testing"}
    assert {h.department for h in HANDLERS.values()} == {a.department for a in AGENTS.values()}


def test_brief_to_sandboxed_posts(conn, tmp_path):
    plugins = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path)}))
    pid = create_profile(conn, "demo", "Demo Brand (demo)", CLAIMS, is_demo=True)
    brief = {"product": "Demo Serum", "audience": "people with sensitive skin"}

    start_brief(conn, pid, brief)
    start_brief(conn, pid, brief)  # same brief twice: no duplicate work
    assert count(conn, "jobs") == 1
    run_until_idle(conn, plugins)

    assert count(conn, "trends") == 40
    assert count(conn, "hooks", "status='approved'") == 54 and count(conn, "hooks", "status='rejected'") == 4  # 46 of the first 50, then one top-up of 8
    rejected = conn.execute("select text, reject_reasons from hooks where status='rejected'").fetchall()
    assert all(r["reject_reasons"] for r in rejected)
    assert count(conn, "hooks", "rewritten") == 4 and count(conn, "hooks", "rewrite_attempted") == 8
    assert count(conn, "scripts") == 7 and count(conn, "scripts", "status='approved'") == 7  # one per angle group
    assert count(conn, "avatars") == 8
    assert count(conn, "voice_tracks") == 1 and count(conn, "videos") == 1
    assert count(conn, "variants") == 20
    # organic posting: one variant per account (3 placeholder accounts), never the 20 variants x 3 platforms
    assert count(conn, "posts", "state='awaiting_approval'") == 3 and count(conn, "ad_tests") == 0
    assert count(conn, "approvals", "state='pending' and kind='post_batch'") == 1
    assert count(conn, "approvals", "state='pending' and kind='ad_test'") == 1     # the paid test has its own approval
    assert plugins.recorder.entries == []  # nothing attempted before approval

    # approve the posts: sandbox records everything, nothing goes live, and no ad test starts
    appr = conn.execute("select id from approvals where kind='post_batch'").fetchone()["id"]
    approvals.decide(conn, appr, "approved")
    run_until_idle(conn, plugins)
    assert count(conn, "posts", "state='queued'") == 3 and count(conn, "ad_tests") == 0
    # approve the ad test separately: creatives uploaded, test started (sandbox)
    approvals.decide(conn, conn.execute("select id from approvals where kind='ad_test'").fetchone()["id"], "approved")
    run_until_idle(conn, plugins)
    assert count(conn, "ad_tests") == 20
    assert count(conn, "ad_tests", "phase='running' and campaign_ref is not null and is_simulated") == 20
    conn.execute("update posts set scheduled_for = now() - interval '1 minute'")   # the slots are in the future: make them due
    queue.enqueue(conn, "publishing.tick", {}, profile_id=pid, is_demo=False, idempotency_key="test-tick")
    run_until_idle(conn, plugins)
    assert count(conn, "posts", "state='sandboxed'") == 3
    actions = [e["action"] for e in plugins.recorder.entries]
    assert actions.count("publish") == 3 and actions.count("upload_creative") == 20 and actions.count("create_test") == 1
    assert not any(e["executed"] for e in plugins.recorder.entries)

    # every named worker ran and logged; all rows carry the demo flag and profile
    logged = {r["agent"] for r in conn.execute("select distinct agent from agent_log")}
    assert logged == set(AGENTS)
    assert count(conn, "agent_log", "status='waiting_for_you'") >= 1
    for t in ("trends", "hooks", "scripts", "videos", "variants", "posts", "ad_tests", "agent_log", "approvals"):
        assert count(conn, t, f"is_demo and profile_id={pid}") == count(conn, t), t
    assert count(conn, "jobs", "status <> 'done' and run_after <= now()") == 0  # only future ticks and re-evaluations wait


def test_failing_handler_retries_and_leaves_no_partial_rows(conn, tmp_path, monkeypatch):
    plugins = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path)}))
    pid = create_profile(conn, "p2", "P2", CLAIMS)
    monkeypatch.setattr(plugins.brain, "generate_hooks", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
    start_brief(conn, pid, {"product": "X"})
    run_until_idle(conn, plugins)
    assert count(conn, "hooks") == 0
    job = conn.execute("select * from jobs where type='scripts.hooks'").fetchone()
    assert job["status"] == "queued" and job["attempts"] == 1 and "RuntimeError" in job["last_error"]
    assert count(conn, "trends") == 40  # earlier stage kept
