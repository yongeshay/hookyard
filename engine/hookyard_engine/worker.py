"""Worker loop: claim a job, find its handler by type, run it, record the outcome."""
from __future__ import annotations

import argparse
import os
import socket
import time

import psycopg

from . import budgets, departments, queue  # noqa: F401  (importing departments registers the handlers)
from .agents import HANDLERS
from .db import connect
from .registry import PluginSet
from .runtime import Context, write_heartbeat


def _write_costs(conn: psycopg.Connection, ctx: Context, outcome: str) -> None:
    for c in ctx.costs:
        conn.execute("insert into cost_ledger(profile_id, slot, plugin, amount_usd, note, is_demo) values (%s,%s,%s,%s,%s,%s)",
                     (ctx.profile_id, c["slot"], c["plugin"], c["amount_usd"],
                      c["note"] + ("" if outcome == "done" else f" (stage {outcome})"), ctx.is_demo))
    ctx.costs.clear()


def run_once(conn: psycopg.Connection, plugins: PluginSet | None = None, worker_id: str | None = None,
             types: list[str] | None = None, profile_id: int | None = None) -> bool:
    """Run at most one job. Returns False when nothing was due."""
    plugins = plugins or PluginSet()
    worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}"
    job = queue.claim(conn, worker_id, types, profile_id)
    if job is None:
        return False
    plugins.tracker.conn = conn     # Modal and cash limits read the ledger through this connection
    profile = conn.execute("select * from profiles where id=%s", (job["profile_id"],)).fetchone() if job["profile_id"] else None
    ctx = Context(conn=conn, profile=profile or {"id": None, "is_demo": job["is_demo"]}, plugins=plugins, job_id=job["id"],
                  job_type=job["type"], worker_id=worker_id)
    beat = {"job_id": job["id"], "job_type": job["type"], "profile_id": job["profile_id"], "worker": worker_id,
            "is_demo": bool(job["is_demo"])}
    write_heartbeat(conn, {**beat, "state": "running"})
    outcome = "done"
    try:
        h = HANDLERS.get(job["type"])
        if h is None:
            raise LookupError(f"no handler for job type {job['type']!r}")
        if h.long_running:   # slow remote work outside any transaction; the handler commits and completes itself
            result = h.fn(ctx, job["payload"])
            queue.complete(conn, job["id"], result)   # no-op when the handler already completed it
        else:
            with conn.transaction():  # a failed handler leaves no half-written rows behind
                result = h.fn(ctx, job["payload"])
                queue.complete(conn, job["id"], result)
    except psycopg.OperationalError as exc:
        exc.hk_costs = list(ctx.costs)   # money spent before the connection broke: the caller books it after reconnecting
        exc.hk_profile = (ctx.profile_id, ctx.is_demo)
        raise                       # the connection is gone: the caller reconnects; the job's lock goes stale and is retried
    except budgets.ModalBudgetExhausted as exc:   # not a failure: the job waits until the Modal budget allows it
        outcome = budgets.WAITING_FOR_GPU
        if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
            conn.rollback()
        queue.park(conn, job["id"], budgets.WAITING_FOR_GPU, f"{type(exc).__name__}: {exc}")
        if ctx.profile_id is not None:
            ctx.log("Set dresser", f"waiting for GPU budget: {exc}"[:500], "waiting_for_you")
    except Exception as exc:  # noqa: BLE001 - any handler error becomes a retry
        outcome = "failed"
        if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
            conn.rollback()
        queue.fail(conn, job["id"], f"{type(exc).__name__}: {exc}")
    _write_costs(conn, ctx, outcome)
    write_heartbeat(conn, {**beat, "state": outcome})
    return True


def run_until_idle(conn: psycopg.Connection, plugins: PluginSet | None = None, max_jobs: int = 10_000,
                   types: list[str] | None = None) -> int:
    plugins = plugins or PluginSet()
    n = 0
    while n < max_jobs and run_once(conn, plugins, types=types):
        n += 1
    return n


def run_for(conn: psycopg.Connection, plugins: PluginSet, seconds: float, types: list[str] | None = None,
            max_jobs: int = 500) -> int:
    """Bounded loop for scheduled runs: stop when nothing is due, after `seconds`, or after `max_jobs`."""
    end, n = time.monotonic() + seconds, 0
    while n < max_jobs and time.monotonic() < end and run_once(conn, plugins, types=types):
        n += 1
    return n


def main() -> None:
    ap = argparse.ArgumentParser(description="Hookyard worker")
    ap.add_argument("--once", action="store_true", help="run one job and exit")
    ap.add_argument("--drain", action="store_true", help="run until no job is due, then exit")
    ap.add_argument("--poll", type=float, default=5.0, help="seconds between polls when idle (default loop mode)")
    ap.add_argument("--stale-after", type=float, default=300.0)
    args = ap.parse_args()
    conn = connect()
    plugins = PluginSet()
    if args.once:
        run_once(conn, plugins)
    elif args.drain:
        queue.resume_stale(conn, args.stale_after)
        print(f"ran {run_until_idle(conn, plugins)} jobs")
    else:
        while True:
            queue.resume_stale(conn, args.stale_after)
            if not run_once(conn, plugins):
                time.sleep(args.poll)


if __name__ == "__main__":
    main()
