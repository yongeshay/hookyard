"""Postgres connection and migrations (psycopg 3)."""
from __future__ import annotations

import os
from pathlib import Path

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

MIGRATIONS_DIR = Path(__file__).resolve().parents[2] / "db" / "migrations"


def connect(url: str | None = None) -> psycopg.Connection:
    """Autocommit connection returning dict rows. Uses DATABASE_URL if no url is given."""
    url = url or os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is not set")
    return psycopg.connect(url, autocommit=True, row_factory=dict_row)


def apply_migrations(conn: psycopg.Connection, directory: Path = MIGRATIONS_DIR) -> list[str]:
    applied = []
    for path in sorted(directory.glob("*.sql")):
        conn.execute(path.read_text(encoding="utf-8"))
        applied.append(path.name)
    return applied


def create_profile(conn: psycopg.Connection, slug: str, name: str, allowed_claims: list[str] | None = None,
                   is_demo: bool = False) -> int:
    row = conn.execute(
        "insert into profiles(slug, name, allowed_claims, is_demo) values (%s,%s,%s,%s) returning id",
        (slug, name, Jsonb(allowed_claims or []), is_demo),
    ).fetchone()
    return row["id"]


__all__ = ["connect", "apply_migrations", "create_profile", "Jsonb"]
