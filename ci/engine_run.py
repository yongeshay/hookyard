#!/usr/bin/env python3
"""Engine run: the scheduled worker that makes videos on the live database (engine-run.yml, every 6 hours).

  python ci/engine_run.py plan --out plan.json        # cheap: what is due, does this run need the media tools?
  python ci/engine_run.py run --minutes 25 --status engine-run.json

What `run` does, in order:
  1. Sweep approvals decided on the Map into their jobs (same as ci/engine_tick.py).
  2. Modal: read this month's Modal ledger against HOOKYARD_MODAL_MONTHLY_USD (hookyard_engine/budgets.py). Only when
     the budget allows it AND the Modal tokens exist are jobs parked in `waiting_for_gpu_budget` released; otherwise
     presenter jobs that come up are parked there (the worker refuses the Modal call before it is made).
  3. Run due jobs of every pipeline type (pipeline.start_brief from the dashboard, trends, scripts, creators, voice,
     edit, variants, publishing, testing) until nothing is due, the minutes run out, or --max-jobs.
Hard limits per run: --minutes (wall clock), --max-jobs, HOOKYARD_LLM_MAX_CALLS (Gemini calls, enforced in the brain
plug-in), HOOKYARD_MODAL_GPU_S and HOOKYARD_MODAL_MAX_USD (Modal, enforced in the presenter plug-in and Creators).
Sandbox is forced on: nothing is posted and no ad money is spent. The status file holds counts and error class names
only (never the connection string or a key).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "engine"), str(ROOT), str(ROOT / "ci")]
os.environ["HOOKYARD_SANDBOX"] = "1"

from hookyard_engine import budgets, departments, queue  # noqa: E402,F401
from hookyard_engine.agents import HANDLERS  # noqa: E402
from hookyard_engine.config import load_settings  # noqa: E402
from hookyard_engine.db import connect  # noqa: E402

MEDIA_TYPES = ("voice.synthesize", "creators.render", "edit.compose", "variants.make")
MODAL_TYPES = ("creators.render",)
MIN_MODAL_LEFT_USD = 0.05


def due_counts(conn) -> dict[str, int]:
    return {r["type"]: r["n"] for r in conn.execute(
        "select type, count(*)::int as n from jobs where status='queued' and run_after <= now() group by 1").fetchall()}


def modal_allowed(conn, env=None) -> tuple[bool, dict]:
    env = os.environ if env is None else env
    st = budgets.modal_status(conn, load_settings(env).cost_cap_usd, env)
    tokens = bool(env.get("MODAL_TOKEN_ID") and env.get("MODAL_TOKEN_SECRET"))
    ok = tokens and st["exhausted_until"] is None and st["left_ledger_usd"] >= MIN_MODAL_LEFT_USD
    return ok, {**st, "tokens_present": tokens, "allowed": ok}


def plan(conn) -> dict:
    due = due_counts(conn)
    waiting = conn.execute("select count(*)::int n from jobs where status=%s", (budgets.WAITING_FOR_GPU,)).fetchone()["n"]
    ok, modal = modal_allowed(conn)
    media = any(due.get(t) for t in MEDIA_TYPES) or (ok and waiting > 0)
    return {"due": sum(due.values()), "by_type": due, "waiting_for_gpu_budget": waiting, "needs_media_tools": bool(media),
            "modal": modal}


def run(conn, minutes: float, max_jobs: int) -> dict:
    import engine_tick
    from hookyard_engine.registry import PluginSet
    from hookyard_engine.worker import run_for
    st: dict = {"swept": engine_tick.sweep(conn)}
    ok, st["modal"] = modal_allowed(conn)
    st["released_from_gpu_wait"] = queue.release_waiting(conn, budgets.WAITING_FOR_GPU) if ok else 0
    if not ok:     # make sure nothing below can reach Modal, whatever the budget arithmetic says
        os.environ.setdefault("HOOKYARD_MODAL_PAUSED_UNTIL", "9999-12-31")
    st["due_before"] = due_counts(conn)
    plugins = PluginSet(load_settings())
    types = sorted(HANDLERS)
    st["jobs_run"] = run_for(conn, plugins, minutes * 60, types=types, max_jobs=max_jobs)
    st["due_after"] = due_counts(conn)
    st["by_status"] = {r["status"]: r["n"] for r in conn.execute(
        "select status, count(*)::int as n from jobs where updated_at > now() - make_interval(mins => %s) group by 1",
        (int(minutes) + 5,)).fetchall()}
    st["waiting_for_gpu_budget"] = conn.execute("select count(*)::int n from jobs where status=%s",
                                                (budgets.WAITING_FOR_GPU,)).fetchone()["n"]
    brain = plugins._cache.get("brain")
    st["llm_calls"] = getattr(brain, "calls", None) if brain is not None else 0
    return st


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("action", choices=["plan", "run"])
    ap.add_argument("--out", default="plan.json")
    ap.add_argument("--status", default="engine-run.json")
    ap.add_argument("--minutes", type=float, default=25)
    ap.add_argument("--max-jobs", type=int, default=200)
    ap.add_argument("--outputs", default="", help="plan: also write due= / media= / modal= lines for GITHUB_OUTPUT")
    a = ap.parse_args(argv)
    path = Path(a.out if a.action == "plan" else a.status)
    st = {"workflow": "engine-run", "action": a.action, "ok": False, "sandbox": True,
          "at": datetime.now(timezone.utc).isoformat(), "error_classes": []}
    t0 = time.monotonic()
    if not os.environ.get("DATABASE_URL"):
        st.update(ok=True, skipped="no DATABASE_URL secret", due=0, needs_media_tools=False)
    else:
        try:
            conn = connect()
            st.update(plan(conn) if a.action == "plan" else run(conn, a.minutes, a.max_jobs))
            st["ok"] = True
        except Exception as exc:  # noqa: BLE001 - class names only
            st["error_classes"].append(type(exc).__name__)
    st["wall_s"] = round(time.monotonic() - t0, 1)
    path.write_text(json.dumps(st, indent=2, sort_keys=True, default=str))
    if a.action == "plan" and a.outputs:
        Path(a.outputs).write_text(f"due={int(st.get('due') or 0)}\n"
                                   f"media={str(bool(st.get('needs_media_tools'))).lower()}\n"
                                   f"modal={str(bool((st.get('modal') or {}).get('allowed'))).lower()}\n")
    print(json.dumps({k: st[k] for k in st if k not in ("modal",)}, sort_keys=True, default=str))
    return 0 if st["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
