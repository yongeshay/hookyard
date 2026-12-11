"""Daily trend scan on the live database (pipeline-smoke.yml `trends-daily`, through the DATABASE_URL secret).

For every real profile that has a brand kit (demo profiles are skipped unless include_demo), fetch trends from the
configured source (seed library, plus YouTube / Meta Ad Library when their keys exist) and add the rows the profile
does not have yet today. No LLM call, no pipeline start, no Modal: the Map's Trends view and the next batch's
hook writer read these rows.
"""
from __future__ import annotations

import psycopg
from psycopg.types.json import Jsonb

from . import clock
from .brandkit import load_brief
from .registry import PluginSet


def scan_all(conn: psycopg.Connection, plugins: PluginSet, *, include_demo: bool = False, limit: int = 40) -> dict:
    profiles = conn.execute(
        "select p.* from profiles p where exists (select 1 from brand_kits b where b.profile_id=p.id) "
        "and (%s or not p.is_demo) order by p.id", (include_demo,)).fetchall()
    out = {"profiles": 0, "added": 0, "skipped_existing": 0, "by_source": {}}
    day_start, day_end = clock.day_bounds(clock.today())    # the UTC day, as aware bounds (no session-zone cast)
    for p in profiles:
        items = plugins.trends.fetch(p, limit=limit, brief=load_brief(conn, p["id"]))
        out["profiles"] += 1
        for it in items:
            src = it.get("source", "unknown")
            dup = conn.execute("select 1 from trends where profile_id=%s and kind=%s and title=%s and source=%s "
                               "and created_at >= %s and created_at < %s", (p["id"], it["kind"], it["title"], src, day_start, day_end)).fetchone()
            if dup:
                out["skipped_existing"] += 1
                continue
            conn.execute("insert into trends(profile_id, kind, title, evidence_url, score, source, evidence, observed, data, "
                         "is_demo, created_at) values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                         (p["id"], it["kind"], it["title"], it.get("evidence_url"), it.get("score"), src, it.get("evidence"),
                          Jsonb(it["observed"]) if isinstance(it.get("observed"), (dict, list)) else it.get("observed"),
                          Jsonb(it.get("data", {})), p["is_demo"], clock.now()))
            out["added"] += 1
            out["by_source"][src] = out["by_source"].get(src, 0) + 1
    out["source_status"] = plugins.trends.status()
    return out
