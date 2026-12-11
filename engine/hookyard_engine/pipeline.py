"""Entry point: one brief in."""
from __future__ import annotations

import hashlib
import json

import psycopg

from . import queue


def start_brief(conn: psycopg.Connection, profile_id: int, brief: dict, *, n_hooks: int = 50,
                base_videos: int = 1, variants: int = 20, max_scripts: int | None = None, salt: str | None = None) -> int:
    """Enqueue the first job of the pipeline for this brief. Same brief twice = same batch, no duplicate work.
    `salt` (e.g. the day) makes a new batch from the same brief on another day."""
    key_src = [profile_id, brief] + ([salt] if salt else [])
    batch_key = hashlib.sha256(json.dumps(key_src, sort_keys=True).encode()).hexdigest()[:12]
    profile = conn.execute("select is_demo from profiles where id=%s", (profile_id,)).fetchone()
    payload = {"brief": brief, "batch_key": batch_key, "n_hooks": n_hooks, "base_videos": base_videos, "variants": variants}
    if max_scripts:
        payload["max_scripts"] = max_scripts       # scripts written per batch (one per angle group, at most this many)
    return queue.enqueue(
        conn, "trends.scan", payload,
        profile_id=profile_id, is_demo=profile["is_demo"], idempotency_key=f"trends.scan:{profile_id}:{batch_key}")
