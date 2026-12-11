"""Brand kit files -> a profile and its brand kit, idempotent by slug.

  python -m hookyard_engine.brands load brands/<slug>.json [--demo]     # DATABASE_URL from the environment
  python -m hookyard_engine.brands show <slug>

A brand file (see brands/sample-spec-test.json) holds: slug, name, product {name, url, what_it_is, how_it_works},
audience, brand_voice, tone_rules, allowed_claims, required_on_screen_disclaimer, reviews, media, cutaway_cards,
call_to_action, music, optional pronunciations {word: spoken form} and caption_hint (a short word list for the caption
transcriber, "" for none), and for a private spec test of a brand you are not affiliated with `spec_test: true` with a
`spec_note`. Kits are read from env HOOKYARD_BRANDS_DIR if set, else ./brands.

What is written (existing columns and jsonb fields only, no schema change):
- profiles: slug, name, allowed_claims, is_demo (false unless --demo: a brand file is real data)
- brand_kits (the newest kit of the profile is updated in place, or one is created): product_name, product_url,
  voice_notes, extra = {description, how_it_works, audience, category, reviews, media, music, spec_test, spec_note,
  tone_rules, banned_categories (from the tone rules, see claims.tone_categories), required_on_screen_disclaimer,
  cutaway_cards, call_to_action, pronunciations, caption_hint, source_file}
- settings (per profile): spec_test = true for a spec-test profile (the dashboard reads it); removed otherwise.
Loading the same file twice changes nothing.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import os
from pathlib import Path

import psycopg
from psycopg.types.json import Jsonb

from .claims import tone_categories

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")
SPEC_LABEL = "SPEC TEST · not affiliated with the brand"


class BrandFileError(ValueError):
    pass


def brands_dir() -> Path:
    """Directory the brand kits are read from: env HOOKYARD_BRANDS_DIR if set, else ./brands."""
    return Path(os.environ.get("HOOKYARD_BRANDS_DIR") or "brands")


def brand_path(slug: str) -> Path:
    if not SLUG_RE.match(str(slug)):
        raise BrandFileError(f"bad slug {slug!r}")
    return brands_dir() / f"{slug}.json"


def read_brand(path: str | Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    for k in ("slug", "name", "product", "allowed_claims"):
        if not data.get(k):
            raise BrandFileError(f"brand file is missing {k!r}")
    if not SLUG_RE.match(str(data["slug"])):
        raise BrandFileError(f"bad slug {data['slug']!r}")
    if not isinstance(data["product"], dict) or not data["product"].get("name"):
        raise BrandFileError("product.name is required")
    if data.get("spec_test") and not data.get("spec_note"):
        raise BrandFileError("a spec_test brand needs a spec_note (why it exists, not affiliated, never publish)")
    return data


def kit_extra(data: dict, source: str = "") -> dict:
    prod = data["product"]
    tone = [str(t) for t in data.get("tone_rules") or []]
    extra = {
        "description": prod.get("what_it_is", ""), "how_it_works": prod.get("how_it_works") or [],
        "audience": data.get("audience", ""), "category": data.get("category", ""), "price_note": "",
        "reviews": data.get("reviews") or [], "media": data.get("media") or [],
        "music": {"enabled": False} if str(data.get("music", "off")).lower() == "off" else data.get("music"),
        "tone_rules": tone, "banned_categories": tone_categories(tone, data.get("audience", "")),
        "required_on_screen_disclaimer": data.get("required_on_screen_disclaimer") or "",
        "cutaway_cards": [str(c) for c in data.get("cutaway_cards") or []],
        "call_to_action": data.get("call_to_action") or "",
        "pronunciations": data.get("pronunciations") or {},
        "caption_hint": data.get("caption_hint"),
        "spec_test": bool(data.get("spec_test")), "source_file": source,
    }
    if data.get("spec_test"):
        extra["spec_note"] = data.get("spec_note", "")
        extra["spec_label"] = SPEC_LABEL
    return extra


def load(conn: psycopg.Connection, data: dict, *, is_demo: bool = False, source: str = "") -> dict:
    """Create or update the profile and its newest brand kit. Returns {"profile_id", "created", "kit_id", "changed"}."""
    slug, name, allowed = data["slug"], data["name"], [str(c) for c in data["allowed_claims"]]
    prod = data["product"]
    extra = kit_extra(data, source)
    row = conn.execute("select * from profiles where slug=%s", (slug,)).fetchone()
    created = row is None
    changed = False
    if created:
        pid = conn.execute("insert into profiles(slug, name, allowed_claims, is_demo) values (%s,%s,%s,%s) returning id",
                           (slug, name, Jsonb(allowed), is_demo)).fetchone()["id"]
        changed = True
    else:
        pid = row["id"]
        if row["name"] != name or list(row["allowed_claims"] or []) != allowed or row["is_demo"] != is_demo:
            conn.execute("update profiles set name=%s, allowed_claims=%s, is_demo=%s where id=%s",
                         (name, Jsonb(allowed), is_demo, pid))
            changed = True
    kit = conn.execute("select * from brand_kits where profile_id=%s order by id desc limit 1", (pid,)).fetchone()
    vals = (prod["name"], prod.get("url"), data.get("brand_voice", ""))
    if kit is None:
        kid = conn.execute("insert into brand_kits(profile_id, product_name, product_url, voice_notes, extra, is_demo) "
                           "values (%s,%s,%s,%s,%s,%s) returning id", (pid, *vals, Jsonb(extra), is_demo)).fetchone()["id"]
        changed = True
    else:
        kid = kit["id"]
        if (kit["product_name"], kit["product_url"], kit["voice_notes"]) != vals or (kit["extra"] or {}) != extra \
                or kit["is_demo"] != is_demo:
            conn.execute("update brand_kits set product_name=%s, product_url=%s, voice_notes=%s, extra=%s, is_demo=%s "
                         "where id=%s", (*vals, Jsonb(extra), is_demo, kid))
            changed = True
    if data.get("spec_test"):
        cur = conn.execute("select value from settings where profile_id=%s and key='spec_test'", (pid,)).fetchone()
        if cur is None or cur["value"] is not True:
            conn.execute("insert into settings(profile_id, key, value) values (%s, 'spec_test', 'true'::jsonb) "
                         "on conflict (profile_id, key) where profile_id is not null do update set value='true'::jsonb, "
                         "updated_at=now()", (pid,))
            changed = True
    else:
        changed |= conn.execute("delete from settings where profile_id=%s and key='spec_test'", (pid,)).rowcount > 0
    return {"profile_id": pid, "created": created, "kit_id": kid, "changed": changed, "slug": slug,
            "spec_test": bool(data.get("spec_test")), "banned_categories": extra["banned_categories"]}


def is_spec_test(conn: psycopg.Connection, profile_id: int | None) -> bool:
    """True when the profile is a spec test (its settings row, or its newest brand kit says so). Fails closed: any
    trace of spec_test on either counts."""
    if profile_id is None:
        return False
    s = conn.execute("select value from settings where profile_id=%s and key='spec_test'", (profile_id,)).fetchone()
    if s is not None and s["value"] not in (False, None):
        return True
    k = conn.execute("select extra from brand_kits where profile_id=%s and coalesce((extra->>'spec_test')::boolean, false) "
                     "limit 1", (profile_id,)).fetchone()
    return k is not None


def main(argv=None) -> int:
    from .db import connect
    ap = argparse.ArgumentParser(prog="python -m hookyard_engine.brands")
    sub = ap.add_subparsers(dest="cmd", required=True)
    lp = sub.add_parser("load", help="create or update a profile and brand kit from a brand file")
    lp.add_argument("path")
    lp.add_argument("--demo", action="store_true", help="mark the rows is_demo (tests only; a brand file is real data)")
    sp = sub.add_parser("show")
    sp.add_argument("slug")
    a = ap.parse_args(argv)
    conn = connect()
    if a.cmd == "load":
        data = read_brand(a.path)
        with conn.transaction():
            res = load(conn, data, is_demo=a.demo, source=str(a.path))
        print(json.dumps(res))
        return 0
    row = conn.execute("select p.id, p.slug, p.name, p.is_demo, k.extra->>'spec_test' as spec_test from profiles p "
                       "left join brand_kits k on k.profile_id=p.id where p.slug=%s order by k.id desc limit 1",
                       (a.slug,)).fetchone()
    print(json.dumps(row, default=str))
    return 0 if row else 1


if __name__ == "__main__":
    sys.exit(main())
