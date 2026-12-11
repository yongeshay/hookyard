#!/usr/bin/env python3
"""Engine tick: a short, bounded worker run against the real database, so decisions made on the Map are acted on.

  python ci/engine_tick.py --seconds 240 --status engine-tick.json

What it does, in order, and nothing else:
  1. Sweep: an approved post batch with no `publishing.post_approved` job gets one (same idempotency key the Map uses);
     an approved ad test gets `publishing.ad_test_approved`; an approved budget move that was not applied yet gets a
     `testing.apply_budgets` job. All idempotent.
  2. Run due jobs of these types only: publishing.post_approved, publishing.ad_test_approved, publishing.tick,
     publishing.post_one, testing.start,
     testing.evaluate, testing.apply_budgets. Never the filming, voice, edit or writing stages, and this process has no
     Modal or Gemini keys, so it cannot spend on its own. Stops when nothing is due, after --seconds, or after 200 jobs.
Sandbox is forced on: approved posts and budget moves are recorded, nothing is sent. With no work it only reads.
The status file holds counts and error class names only (never the connection string).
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
sys.path[:0] = [str(ROOT / "engine"), str(ROOT)]
os.environ["HOOKYARD_SANDBOX"] = "1"
for k in ("HOOKYARD_AVATAR", "HOOKYARD_VOICE", "HOOKYARD_BRAIN", "HOOKYARD_RENDER"):
    os.environ.pop(k, None)              # stubs only: this process must never film, speak or write

from hookyard_engine import approvals, departments, queue  # noqa: E402,F401
from hookyard_engine.config import load_settings  # noqa: E402
from hookyard_engine.db import connect  # noqa: E402
from hookyard_engine.registry import PluginSet  # noqa: E402
from hookyard_engine.worker import run_for  # noqa: E402

TYPES = ["publishing.post_approved", "publishing.ad_test_approved", "publishing.tick", "publishing.post_one", "testing.start", "testing.evaluate",
         "testing.apply_budgets"]


def sweep(conn) -> dict:
    """Approvals decided on the Map that the engine has not acted on yet -> their job (idempotent, same keys as
    approvals.follow_up). post_batch -> publishing.post_approved, ad_test -> publishing.ad_test_approved,
    budget_move (not applied yet) -> testing.apply_budgets."""
    made = {"post_approved": 0, "ad_test_approved": 0, "apply_budgets": 0, "claims_review_approved": 0}
    names = {"post_batch": "post_approved", "ad_test": "ad_test_approved", "budget_move": "apply_budgets",
             "claims_review": "claims_review_approved"}
    for a in conn.execute(
            "select a.* from approvals a where a.state='approved' and a.kind = any(%s) "
            "and (a.kind <> 'budget_move' or a.executed_at is null)", (list(approvals.FOLLOW_UP),)).fetchall():
        job_type, key = approvals.FOLLOW_UP[a["kind"]]
        if conn.execute("select 1 from jobs where idempotency_key=%s", (key.format(id=a["id"]),)).fetchone():
            continue
        if approvals.follow_up(conn, a) is not None:
            made[names[a["kind"]]] += 1
    return made


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=240)
    ap.add_argument("--status", default="engine-tick.json")
    a = ap.parse_args(argv)
    st = {"workflow": "engine-tick", "ok": False, "sandbox": True, "at": datetime.now(timezone.utc).isoformat(),
          "error_classes": []}
    t0 = time.monotonic()
    if not os.environ.get("DATABASE_URL"):
        st.update(ok=True, skipped="no DATABASE_URL secret")
    else:
        try:
            conn = connect()
            st["swept"] = sweep(conn)
            due = conn.execute("select count(*)::int as n from jobs where status='queued' and run_after <= now() and type = any(%s)",
                               (TYPES,)).fetchone()["n"]
            st["due_before"] = due
            st["jobs_run"] = run_for(conn, PluginSet(load_settings()), a.seconds, types=TYPES) if due else 0
            st["by_status"] = {r["status"]: r["n"] for r in conn.execute(
                "select status, count(*)::int as n from jobs where type = any(%s) and updated_at > now() - interval '1 hour' group by 1",
                (TYPES,)).fetchall()}
            st["recorded_not_sent"] = True
            st["ok"] = True
        except Exception as exc:  # noqa: BLE001 - class names only
            st["error_classes"].append(type(exc).__name__)
    st["wall_s"] = round(time.monotonic() - t0, 1)
    Path(a.status).write_text(json.dumps(st, indent=2, sort_keys=True))
    print(json.dumps(st, sort_keys=True))
    return 0 if st["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
