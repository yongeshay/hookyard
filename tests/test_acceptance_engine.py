"""Acceptance review fix 5: the product can start the engine (pipeline.start_brief job, engine-run workflow, the
daily trend scan on the live database) and the schedules protect the free Actions minutes."""
import pathlib
from datetime import timedelta
import re
import sys

import pytest

from hookyard_engine import budgets, clock, departments, queue  # noqa: F401
from hookyard_engine.brandkit import create_brand_kit
from hookyard_engine.config import load_settings
from hookyard_engine.db import create_profile
from hookyard_engine.registry import PluginSet
from hookyard_engine.trend_scan import scan_all
from hookyard_engine.worker import run_until_idle

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ci"))


def brand(conn, slug="real", is_demo=False):
    pid = create_profile(conn, slug, "Real brand", ["Fits standard cup holders"], is_demo=is_demo)
    create_brand_kit(conn, pid, product_name="Trail Flask", audience="hikers", voice_notes="plain", is_demo=is_demo)
    return pid


def dashboard_click(conn, pid, day=None):
    """Exactly what the dashboard inserts for "Start making videos" (the documented job contract)."""
    day = day or clock.day_key()           # the dashboard's key uses the UTC day, like the engine
    return queue.enqueue(conn, "pipeline.start_brief", {"profile_id": pid}, profile_id=pid,
                         idempotency_key=f"start_brief:{pid}:{day}")


def test_start_brief_job_starts_the_pipeline_once_per_profile_per_day(conn, tmp_path):
    pid = brand(conn)
    a, b = dashboard_click(conn, pid), dashboard_click(conn, pid)
    assert a == b                                                        # a double click is one job
    plugins = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path)}))
    run_until_idle(conn, plugins)
    assert conn.execute("select count(*) n from trends where profile_id=%s", (pid,)).fetchone()["n"] == 40
    assert conn.execute("select count(*) n from variants where profile_id=%s", (pid,)).fetchone()["n"] == 20
    assert conn.execute("select count(*) n from approvals where profile_id=%s and kind='post_batch'", (pid,)).fetchone()["n"] == 1
    res = conn.execute("select result from jobs where type='pipeline.start_brief'").fetchone()["result"]
    assert res["started"] is True
    # the next day: a new batch from the same brief
    tomorrow = clock.day_key(clock.now() + timedelta(days=1))
    dashboard_click(conn, pid, day=tomorrow)
    conn.execute("update jobs set payload = payload || jsonb_build_object('day', %s::text) where idempotency_key = %s",
                 (tomorrow, f"start_brief:{pid}:{tomorrow}"))
    run_until_idle(conn, plugins, types=["pipeline.start_brief", "trends.scan"])
    assert conn.execute("select count(distinct payload->>'batch_key') n from jobs where type='trends.scan'").fetchone()["n"] == 2


def test_start_brief_without_a_brand_kit_says_so(conn, tmp_path):
    pid = create_profile(conn, "nokit", "No kit", [])
    dashboard_click(conn, pid)
    run_until_idle(conn, PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path)})))
    assert conn.execute("select result from jobs").fetchone()["result"] == {"started": False, "reason": "no brand kit"}
    assert conn.execute("select count(*) n from jobs where type='trends.scan'").fetchone()["n"] == 0


def test_engine_run_runs_due_jobs_and_parks_presenter_work_when_modal_is_not_allowed(conn, tmp_path, monkeypatch):
    import engine_run
    monkeypatch.setenv("HOOKYARD_STORAGE_DIR", str(tmp_path))
    monkeypatch.delenv("MODAL_TOKEN_ID", raising=False)
    pid = brand(conn)
    dashboard_click(conn, pid)
    p = engine_run.plan(conn)
    assert p["due"] == 1 and p["modal"]["allowed"] is False and p["needs_media_tools"] is False
    st = engine_run.run(conn, minutes=2, max_jobs=500)
    assert st["jobs_run"] > 5 and st["released_from_gpu_wait"] == 0
    assert conn.execute("select count(*) n from posts where profile_id=%s and state='awaiting_approval'", (pid,)).fetchone()["n"] == 3
    # a parked presenter job is released only when the Modal budget allows it and the tokens exist
    jid = queue.enqueue(conn, "creators.render", {}, profile_id=pid)
    conn.execute("update jobs set status=%s where id=%s", (budgets.WAITING_FOR_GPU, jid))
    assert engine_run.plan(conn)["waiting_for_gpu_budget"] == 1
    monkeypatch.setenv("MODAL_TOKEN_ID", "x")
    monkeypatch.setenv("MODAL_TOKEN_SECRET", "y")
    monkeypatch.delenv("HOOKYARD_MODAL_PAUSED_UNTIL", raising=False)
    ok, _ = engine_run.modal_allowed(conn)
    assert ok is True
    monkeypatch.setenv("HOOKYARD_MODAL_PAUSED_UNTIL", "2999-01-01")
    assert engine_run.modal_allowed(conn)[0] is False


def test_daily_trend_scan_writes_real_profiles_once_a_day(conn):
    real, demo = brand(conn, "real"), brand(conn, "demo", is_demo=True)
    plugins = PluginSet(load_settings({}))
    first = scan_all(conn, plugins)
    assert first["profiles"] == 1 and first["added"] == 40
    again = scan_all(conn, plugins)
    assert again["added"] == 0 and again["skipped_existing"] == 40
    assert conn.execute("select count(*) n from trends where profile_id=%s", (demo,)).fetchone()["n"] == 0


def test_schedules_protect_the_actions_minutes_and_engine_run_guards_modal():
    tick = (ROOT / ".github/workflows/engine-tick.yml").read_text()
    run = (ROOT / ".github/workflows/engine-run.yml").read_text()
    smoke = (ROOT / ".github/workflows/pipeline-smoke.yml").read_text()
    assert re.search(r'cron: "7 \*/3 \* \* \*"', tick)
    assert re.search(r'cron: "41 \*/6 \* \* \*"', run) and "workflow_dispatch" in run and "push:" not in run
    assert "HOOKYARD_MODAL_PAUSED_UNTIL" in run and "steps.plan.outputs.modal == 'true' && secrets.MODAL_TOKEN_ID" in run
    assert 'HOOKYARD_LLM_MAX_CALLS: "30"' in run and "--minutes 25" in run and "timeout-minutes: 45" in run
    trends = smoke[smoke.index("  trends-daily:"):]
    assert "secrets.DATABASE_URL" in trends and "services:" not in trends and "--trends-live" in trends
    readme = (ROOT / "README.md").read_text()
    assert "pipeline.start_brief" in readme and "start_brief:<profile_id>:<YYYY-MM-DD>" in readme
    progress = (ROOT / "docs/PROGRESS.md").read_text()
    assert "Actions minutes" in progress


pytestmark = pytest.mark.filterwarnings("ignore")


# ---- 6. public media endpoint: misses are cheap ---------------------------------------------------------------------------
def test_random_token_flood_does_not_reload_the_volume_each_time():
    import secrets
    from gpu import miss_cache
    t = [0.0]
    c = miss_cache.MissCache(clock=lambda: t[0])
    reloads = 0
    for i in range(10_000):                     # 10,000 random well-formed tokens over 10 minutes
        t[0] = i * 0.06
        if c.should_reload(secrets.token_urlsafe(24)[:32]):
            reloads += 1
        c.remember(f"tok{i}")
    assert reloads <= 600 / miss_cache.RELOAD_MIN_INTERVAL_S + 1          # at most one reload per 30 s
    # a token that just missed is answered from memory, even after the reload window has passed
    c2 = miss_cache.MissCache(clock=lambda: t[0])
    t[0] = 0.0
    assert c2.should_reload("a")
    c2.remember("a")
    t[0] = 100.0
    assert not c2.should_reload("a") and c2.should_reload("b")
    # and never more than MAX_RELOADS_PER_HOUR reloads in an hour
    c3 = miss_cache.MissCache(clock=lambda: t[0])
    n = 0
    for i in range(10_000):
        t[0] = i * 31.0 / 100
        n += c3.should_reload(f"x{i}")
    assert n <= miss_cache.MAX_RELOADS_PER_HOUR * 2


def test_storage_endpoint_uses_the_miss_cache():
    src = (ROOT / "gpu/app_storage.py").read_text()
    assert "misses.should_reload(token)" in src and "misses.remember(token)" in src
    assert src.count("hk.DATA.reload()") == 1
