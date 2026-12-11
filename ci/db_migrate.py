#!/usr/bin/env python3
"""Apply db/migrations/*.sql in order, once each, and record them in schema_migrations.

Usage: python ci/db_migrate.py [--out result.json]

Reads DATABASE_URL_UNPOOLED, else DATABASE_URL. With neither (an unset GitHub secret arrives as an empty
string) it writes {"ok": true, "skipped": "no DATABASE_URL secret"} and exits 0.
Never prints the connection string or any server message that could contain it.

The migration files are written to be re-runnable, so a database that was set up by hand before this
tracking existed simply gets every file recorded on the first run.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).resolve().parents[1] / "db" / "migrations"
LOCK_KEY = 727001  # arbitrary; serialises concurrent runs (transaction-level, safe behind a pooler)

TRACKING_DDL = """
create table if not exists schema_migrations (
    filename   text primary key,
    checksum   text not null,
    applied_at timestamptz not null default now()
)
"""


def database_url(env=None) -> str:
    env = os.environ if env is None else env
    return (env.get("DATABASE_URL_UNPOOLED") or env.get("DATABASE_URL") or "").strip()


def safe_error(exc: BaseException) -> dict:
    """Class name and SQLSTATE only: server messages can carry host names."""
    return {"type": type(exc).__name__, "sqlstate": getattr(exc, "sqlstate", None)}


def table_counts(conn) -> dict[str, int]:
    # table_name is of type sql_identifier, which some driver versions hand back as bytes: cast it and decode anyway
    names = [bytes(r[0]).decode() if isinstance(r[0], (bytes, bytearray, memoryview)) else str(r[0])
             for r in conn.execute(
        "select table_name::text from information_schema.tables "
        "where table_schema = current_schema() and table_type = 'BASE TABLE' order by table_name").fetchall()]
    counts = {}
    for name in names:
        counts[name] = conn.execute(f'select count(*) from "{name}"').fetchone()[0]
    return counts


def apply_migrations(conn, directory: Path = MIGRATIONS_DIR) -> dict:
    """Apply every pending file, each in its own transaction. Returns what was applied and what changed."""
    conn.execute(TRACKING_DDL)
    done = {r[0]: r[1] for r in conn.execute("select filename, checksum from schema_migrations").fetchall()}
    applied, skipped, changed = [], [], []
    for path in sorted(directory.glob("*.sql")):
        sql = path.read_text(encoding="utf-8")
        checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
        if path.name in done:
            skipped.append(path.name)
            if done[path.name] != checksum:
                changed.append(path.name)  # edited after it was applied: reported, never re-run
            continue
        with conn.transaction():
            conn.execute("select pg_advisory_xact_lock(%s)", (LOCK_KEY,))
            conn.execute(sql)
            conn.execute("insert into schema_migrations(filename, checksum) values (%s, %s) on conflict do nothing",
                         (path.name, checksum))
        applied.append(path.name)
    return {"applied": applied, "already_applied": skipped, "changed_after_apply": changed}


def run(env=None) -> dict:
    url = database_url(env)
    result: dict = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if not url:
        return {**result, "ok": True, "skipped": "no DATABASE_URL secret", "applied": [], "tables": {}}
    try:
        import psycopg
        with psycopg.connect(url, autocommit=True, connect_timeout=20) as conn:
            result.update(apply_migrations(conn))
            result["tables"] = table_counts(conn)
        result["ok"] = True
    except Exception as exc:  # noqa: BLE001 - reported without the message
        result.update({"ok": False, "error": safe_error(exc), "applied": result.get("applied", []), "tables": {}})
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None, help="write the JSON result here as well")
    args = ap.parse_args(argv)
    result = run()
    text = json.dumps(result, indent=2, sort_keys=True)
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
