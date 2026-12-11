"""The brand kit: what a brand gives the Scripts department. Stored in brand_kits (+ profiles.allowed_claims).

brand_kits.extra holds: {"description", "audience", "category", "price_note", "reviews": [{"quote","author","source","url"}]}
"""
from __future__ import annotations

import psycopg
from psycopg.types.json import Jsonb


def create_brand_kit(conn: psycopg.Connection, profile_id: int, *, product_name: str, audience: str,
                     voice_notes: str, description: str = "", category: str = "", price_note: str = "",
                     reviews: list[dict] | None = None, product_url: str | None = None, is_demo: bool = False) -> int:
    extra = {"description": description, "audience": audience, "category": category, "price_note": price_note,
             "reviews": reviews or []}
    return conn.execute(
        "insert into brand_kits(profile_id, product_name, product_url, voice_notes, extra, is_demo) "
        "values (%s,%s,%s,%s,%s,%s) returning id",
        (profile_id, product_name, product_url, voice_notes, Jsonb(extra), is_demo)).fetchone()["id"]


def load_brief(conn: psycopg.Connection, profile_id: int) -> dict:
    """The newest brand kit for the profile as the `brief` dict the departments and the brain use."""
    row = conn.execute("select * from brand_kits where profile_id=%s order by id desc limit 1", (profile_id,)).fetchone()
    if row is None:
        raise LookupError(f"profile {profile_id} has no brand kit")
    extra = row["extra"] or {}
    brief = {"product": row["product_name"], "brand_voice": row["voice_notes"], "audience": extra.get("audience", ""),
             "description": extra.get("description", ""), "category": extra.get("category", ""),
             "price_note": extra.get("price_note", ""), "reviews": extra.get("reviews", []),
             # spec-test and tone settings (hookyard_engine/brands.py): tone rules reach the writer and the reviewer,
             # banned_categories the deterministic gate, call_to_action replaces the writer's own CTA
             "tone_rules": extra.get("tone_rules") or [], "banned_categories": extra.get("banned_categories") or [],
             "call_to_action": extra.get("call_to_action", ""), "spec_test": bool(extra.get("spec_test")),
             "how_it_works": extra.get("how_it_works") or []}
    return {k: v for k, v in brief.items() if v not in ("", None, [], False)}
