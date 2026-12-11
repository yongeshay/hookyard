"""Job queue over Postgres. Safe for many workers: claim uses FOR UPDATE SKIP LOCKED."""
from __future__ import annotations

from datetime import datetime

import psycopg
from psycopg.types.json import Jsonb

BACKOFF_BASE_S = 30
BACKOFF_MAX_S = 3600


def enqueue(conn: psycopg.Connection, type: str, payload: dict | None = None, *, profile_id: int | None = None,
            idempotency_key: str | None = None, run_after: datetime | None = None, max_attempts: int = 3,
            is_demo: bool = False) -> int:
    """Add a job. If idempotency_key already exists, return the existing job's id and add nothing."""
    with conn.transaction():
        row = conn.execute(
            """insert into jobs(type, payload, profile_id, idempotency_key, run_after, max_attempts, is_demo)
               values (%s, %s, %s, %s, coalesce(%s, now()), %s, %s)
               on conflict (idempotency_key) do nothing returning id""",
            (type, Jsonb(payload or {}), profile_id, idempotency_key, run_after, max_attempts, is_demo),
        ).fetchone()
        if row is None:
            row = conn.execute("select id from jobs where idempotency_key = %s", (idempotency_key,)).fetchone()
    return row["id"]


def claim(conn: psycopg.Connection, worker_id: str, types: list[str] | None = None,
          profile_id: int | None = None) -> dict | None:
    """Atomically take the oldest due job (optionally only of these types / this profile), or return None."""
    return conn.execute(
        """update jobs set status = 'running', locked_at = now(), locked_by = %s,
                  attempts = attempts + 1, updated_at = now()
           where id = (select id from jobs
                       where status = 'queued' and run_after <= now()
                         and (%s::text[] is null or type = any(%s::text[]))
                         and (%s::bigint is null or profile_id = %s::bigint)
                       order by run_after, id
                       for update skip locked limit 1)
           returning *""",
        (worker_id, types, types, profile_id, profile_id),
    ).fetchone()


def complete(conn: psycopg.Connection, job_id: int, result: dict | None = None) -> None:
    conn.execute(
        """update jobs set status = 'done', result = %s, locked_at = null, locked_by = null,
                  last_error = null, updated_at = now()
           where id = %s and status = 'running'""",
        (Jsonb(result or {}), job_id),
    )


def fail(conn: psycopg.Connection, job_id: int, error: str) -> str | None:
    """Record a failure. Retries with exponential backoff until max_attempts, then marks the job 'dead'.
    Returns the new status ('queued' or 'dead'), or None if the job was not running."""
    row = conn.execute(
        """update jobs set
               status = case when attempts >= max_attempts then 'dead' else 'queued' end,
               run_after = case when attempts >= max_attempts then run_after
                           else now() + make_interval(secs => least(%s::float * power(2, attempts - 1), %s::float)) end,
               locked_at = null, locked_by = null, last_error = left(%s, 500), updated_at = now()
           where id = %s and status = 'running' returning status""",
        (BACKOFF_BASE_S, BACKOFF_MAX_S, error, job_id),
    ).fetchone()
    return row["status"] if row else None


def resume_stale(conn: psycopg.Connection, stale_after_s: float = 300) -> int:
    """Release jobs whose worker vanished (lock older than stale_after_s). Returns how many were touched."""
    cur = conn.execute(
        """update jobs set
               status = case when attempts >= max_attempts then 'dead' else 'queued' end,
               locked_at = null, locked_by = null, last_error = 'stale lock released', updated_at = now()
           where status = 'running' and locked_at < now() - make_interval(secs => %s::float)""",
        (stale_after_s,),
    )
    return cur.rowcount


def park(conn: psycopg.Connection, job_id: int, status: str, reason: str) -> None:
    """Set a running job aside in a waiting state (e.g. waiting_for_gpu_budget). The attempt does not count."""
    conn.execute(
        """update jobs set status = %s, attempts = greatest(attempts - 1, 0), locked_at = null, locked_by = null,
                  last_error = left(%s, 500), result = coalesce(result, '{}'::jsonb) || jsonb_build_object('state', %s::text),
                  updated_at = now()
           where id = %s and status = 'running'""", (status, f"{status}: {reason}", status, job_id))


def release_waiting(conn: psycopg.Connection, status: str) -> int:
    """Put every job parked in `status` back in the queue. Returns how many."""
    return conn.execute("update jobs set status='queued', run_after=now(), updated_at=now(), result = result - 'state' "
                        "where status=%s",
                        (status,)).rowcount
