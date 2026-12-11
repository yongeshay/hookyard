"""What a handler gets: DB connection, the profile, plug-ins, logging and enqueue helpers."""
from __future__ import annotations

import os
import socket
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from . import clock, queue
from .agents import agent
from .registry import PluginSet

HEARTBEAT_KEY = "engine_heartbeat"


def write_heartbeat(conn: psycopg.Connection, value: dict) -> None:
    """Global setting `engine_heartbeat`: when the engine last did something and what. Engine state, not content."""
    conn.execute(
        "insert into settings(profile_id, key, value) values (null, %s, %s) "
        "on conflict (key) where profile_id is null do update set value = excluded.value, updated_at = now()",
        (HEARTBEAT_KEY, Jsonb({"at": clock.now().isoformat(), **value})))


@dataclass
class Context:
    conn: psycopg.Connection
    profile: dict
    plugins: PluginSet
    job_id: int | None = None
    job_type: str = ""
    worker_id: str = field(default_factory=lambda: f"{socket.gethostname()}:{os.getpid()}")
    costs: list[dict] = field(default_factory=list)

    @property
    def profile_id(self) -> int:
        return self.profile["id"]

    @property
    def is_demo(self) -> bool:
        return bool(self.profile["is_demo"])

    @property
    def allowed_claims(self) -> list[str]:
        return list(self.profile.get("allowed_claims") or [])

    def log(self, agent_name: str, message: str, status: str = "done") -> None:
        a = agent(agent_name)
        self.conn.execute(
            "insert into agent_log(profile_id, job_id, agent, department, message, status, is_demo) "
            "values (%s,%s,%s,%s,%s,%s,%s)",
            (self.profile_id, self.job_id, a.name, a.department, message, status, self.is_demo),
        )

    def insert(self, table: str, **cols: Any) -> int:
        """Insert a content row for this profile (adds profile_id and is_demo). Returns the new id."""
        cols = {**cols, "profile_id": self.profile_id, "is_demo": self.is_demo}
        names = ", ".join(cols)
        marks = ", ".join(["%s"] * len(cols))
        values = [Jsonb(v) if isinstance(v, (dict, list)) else v for v in cols.values()]
        return self.conn.execute(f"insert into {table} ({names}) values ({marks}) returning id", values).fetchone()["id"]

    def next_job(self, type: str, payload: dict, key: str) -> int:
        return queue.enqueue(self.conn, type, payload, profile_id=self.profile_id, is_demo=self.is_demo,
                             idempotency_key=f"{type}:{self.profile_id}:{key}")

    # --- money and liveness -------------------------------------------------
    def record_cost(self, slot: str, plugin: str, amount_usd: float, note: str) -> None:
        """Queue a cost_ledger row. The worker writes it after the job, outside the job's transaction, so money that
        was spent is booked even when the stage then fails and its other rows are rolled back."""
        self.costs.append({"slot": slot, "plugin": plugin, "amount_usd": round(float(amount_usd), 6), "note": note[:500]})

    def heartbeat(self, note: str = "") -> None:
        """Keep a long job's lock fresh (so no other worker thinks it died) and update the engine heartbeat.
        Only writes when no transaction is open on the connection (long-running handlers call it between remote calls)."""
        if self.conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
            return
        try:
            if self.job_id is not None:
                self.conn.execute("update jobs set locked_at = now(), updated_at = now() where id = %s and status = 'running'",
                                  (self.job_id,))
            write_heartbeat(self.conn, {"state": "running", "job_id": self.job_id, "job_type": self.job_type,
                                        "profile_id": self.profile_id, "worker": self.worker_id, "note": note[:200],
                                        "is_demo": self.is_demo})
        except psycopg.OperationalError:
            pass   # a dropped connection must not cancel remote work in flight; the stage's final write will report it

    @contextmanager
    def finish(self, result_holder: dict):
        """For long-running handlers: write the stage's rows and complete the job in ONE short transaction.
        Usage: `with ctx.finish(result) : ...inserts...` (result is the dict the job returns)."""
        with self.conn.transaction():
            yield
            if self.job_id is not None:
                queue.complete(self.conn, self.job_id, result_holder)
