#!/usr/bin/env python3
"""Insert the fictional demo brand (Fernlight Supply Co.) and a realistic week of demo rows, all flagged is_demo.

Usage: python ci/seed_demo.py [--out result.json] [--reset]

- Idempotent. The demo profile carries a seed version (settings key `demo_seed_version`). Same version: nothing is
  touched. Older or missing version (a profile seeded by an earlier script): that one profile's rows are replaced, in
  place, keeping its id. `--reset` forces the replacement. Only rows of the demo profile are ever deleted; other
  profiles are never touched, and a profile that is not flagged is_demo is refused.
- Reads DATABASE_URL_UNPOOLED, else DATABASE_URL. With neither it reports "skipped": "no DATABASE_URL secret".
- Mirrors what the engine really does (and the Map's demo provider, apps/map/lib/data/demo.ts):
  23 named agents (one per role); trends are the built-in seed list (no numbers, no live scan); music is off;
  8 presenters; one organic post per account per base video with 3 accounts per platform; the 20 variants of each
  base video go to ad tests; every ad test and budget move is sandbox, with ad stats flagged is_simulated;
  approvals in the engine's kinds as migration 008 defines them: post_batch (organic posts only), a separate ad_test
  approval per base video (daily_usd_each, total_daily_usd, hours, max_total_usd, unit "per_day"), budget_move (boosts
  and pauses, extra_usd_per_day, max_total_usd, unit "per_day") and a claims_review approval (hook_ids and lines).
  Seed version 3 replaces the pre-008 payload shapes in place.
Never prints the connection string.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

from db_migrate import database_url, safe_error

SLUG = "fernlight"
NAME = "Fernlight Supply Co."
PRODUCT = "Fernlight Trail Flask"
NOUN = "trail flask"
ALLOWED = [
    "Keeps drinks cold for 24 hours (lab test on file)",
    "Dishwasher-safe lid",
    "Fits standard cup holders",
    "Lifetime warranty on the steel body",
]
SHORT_CLAIMS = ["cold for 24 hours", "a dishwasher-safe lid", "it fits standard cup holders",
                "a lifetime warranty on the steel body"]  # index-aligned with ALLOWED
UNAPPROVED = ["leak-proof in any bag", "the best flask on the market"]
BRIEF = ("Launch the Fernlight Trail Flask, a 750 ml insulated steel bottle for day hikes and commutes. "
         "Show the cold-hold test, the lid and the cup-holder fit. Fictional demo brand.")
VOICE = "Plain, outdoorsy, a little dry. Short sentences. No hype words."
CATEGORIES = ["Proof demo", "Side by side", "Spec breakdown", "Packing list", "Unboxing", "Myth vs fact", "Gift idea", "Day out"]
TREND_SPACE = "outdoor gear"
BASE_VIDEOS = 62
LETTERS = "ABCDEFGHIJKLMNOPQRST"
PLATFORMS = ["tiktok", "reels", "shorts"]
ACCOUNTS_PER_PLATFORM = 3  # one organic post per account per base video, never every variant everywhere
SEED_VERSION = 3  # bump when the seeded content changes: a re-run then replaces the demo profile's rows
TEST_DAILY_USD = 5.0
TEST_HOURS = 48
BOOST_USD = 10.0

HOOK_TEMPLATES = [
    ("Proof demo", ["Watch this: {c}. Here is the test, start to finish.", "Here is {p} put through the same test three times.",
                    "One timer, one {n}, and a straight answer: {c}.", "This is what '{c}' looks like on camera.",
                    "Before the claim, the test. Here is {p}."]),
    ("Problem first", ["If your {n} lets you down by lunch, watch this.",
                       "Three things that go wrong with most {n}s, and how {p} handles them.",
                       "The most common {n} complaint, answered in 20 seconds.",
                       "Stop guessing which {n} to buy. Here is a checklist.", "Here is why {p} is {u}."]),
    ("Spec breakdown", ["Every spec on {p}, explained in plain words.", "What the numbers on the box actually mean.",
                        "{p}: the three specs worth knowing.", "Here is what is inside {p}, piece by piece.",
                        "Spec sheet, read out loud: {c}."]),
    ("Myth vs fact", ["Myth or fact: a {n} cannot do it all. Let us check.", "Two {n} myths, tested on {p}.",
                      "You have heard this about {n}s. Here is what the test says.", "Myth or fact: {p} is {u}.",
                      "Fact check, one take: {c}."]),
    ("Side by side", ["{p} next to a plain {n}. Same test.", "Side by side, no edits: {p} versus the usual.",
                      "Split screen: what changes with {p}.", "Two {n}s, one shelf, one fair comparison.",
                      "Same day, same bag, two {n}s."]),
    ("Unboxing", ["Here is everything that comes in the {p} box.", "Unboxing {p}: no music, just the parts.",
                  "First look at {p}: what is in the box and why.", "Opening {p} and checking each part.",
                  "What you get for the price, laid out on a table."]),
    ("Routine", ["Packing for a day out? Here is where {p} fits.", "A full day, one {n}: here is the routine.",
                 "Five things on the list, and {p} is one.", "Here is a packing list that starts with {p}.",
                 "Morning to night with {p}, in 25 seconds."]),
    ("Gift angle", ["Need a gift on a budget? Here is {p}.", "Three reasons {p} works as a gift.",
                    "Gift guide, one pick: {p}.", "Here is a gift that gets used every day.",
                    "Last-minute gift? {p}, explained in 15 seconds."]),
    ("Before you buy", ["Before you buy a {n}, check these three things.", "Watch this before choosing a {n}.",
                        "Questions to ask any {n}, answered for {p}.", "Here is who {p} is for, and who it is not for.",
                        "The fine print, read out: {c}."]),
    ("Quick tip", ["One tip that makes any {n} work better.", "The 10-second test for a {n}.",
                   "Here is the setting most people skip on {p}.", "A quick way to check {c}.",
                   "Three small things {p} gets right."]),
]

TRENDS = {
    "format": ["Split-screen side-by-side test", "Silent demo with burned-in captions", "Countdown: three reasons",
               "One-take spec read", "Desk-level close-up unboxing", "Timer overlay endurance test",
               "Flat-lay packing list", "Explainer over the product page", "Reply to a comment question",
               "Drawer reveal before and after", "Point-of-view checklist", "'Let us test that' response",
               "Slow push-in hero shot", "Text-wall myth buster", "Day-out montage with map pins",
               "Three-shot rhythm cut"],
    "hook": ["Watch this before you buy a ...", "What the spec actually means", "Same test, three times",
             "Is it worth it? Let us check", "Three things to look for in ...", "If you own a ..., stop scrolling",
             "The 10-second test", "One shelf, two picks", "Fact check in one take", "Here is the fine print",
             "The checklist to use", "Gift guide, one pick", "What is in the box", "Who this is not for"],
    "sound": ["Lo-fi clap loop", "Upbeat ukulele bed", "Minimal tick-tock timer", "Soft synth pad",
              "Acoustic strum, 92 bpm", "Clean drum break", "Whistle melody loop", "Ambient room tone",
              "Bass pulse, 120 bpm", "Bright piano stabs"],
}
DELIVERIES = ["Calm, steady delivery", "Upbeat, quick pace", "Dry humour, deadpan", "Warm explainer tone",
              "Crisp newsreader style", "Playful, high energy"]
SETS = ["kitchen counter set", "outdoor trail set", "studio desk", "bright loft", "workshop bench", "bookshelf backdrop"]

# One log line per named agent. Agents not named in a "meaningful" line below get a running line (working).
ROLES = {
    "trends": ["Trend scanner", "Hook miner", "Format spotter", "Ad library reader"],
    "scripts": ["Hook writer", "Script writer", "Claims checker"],
    "creators": ["Avatar caster", "Set dresser", "Lip sync check"],
    "voice": ["Voice caster", "Read director", "Pacing check"],
    "edit": ["Cutter", "Caption burner", "B-roll picker", "Music matcher"],
    "variants": ["Hook swapper"],
    "publishing": ["Scheduler", "Ad uploader"],
    "testing": ["Hook tester", "Winner picker", "Budget mover"],
}
DEPT_OF = {role: dept for dept, roles in ROLES.items() for role in roles}


def build_hooks(rng: random.Random):
    hooks = []
    for angle, lines in HOOK_TEMPLATES:
        for line in lines:
            ci = rng.randrange(len(SHORT_CLAIMS))
            unapproved = rng.choice(UNAPPROVED)
            flagged = "{u}" in line
            text = (line.replace("{p}", PRODUCT).replace("{n}", NOUN).replace("{c}", SHORT_CLAIMS[ci])
                    .replace("{u}", unapproved))
            text = text[0].upper() + text[1:]
            hooks.append({
                "angle": angle, "text": text, "claim_index": ci, "flagged": unapproved if flagged else None,
                "uses_claim": "{c}" in line,
            })
    return hooks


def script_body(h: dict) -> str:
    proof = "the claim under review" if h["flagged"] else SHORT_CLAIMS[h["claim_index"]]
    return "\n".join([
        f"Hook (0-3 s): {h['text']}",
        f"Body: presenter on set shows {PRODUCT} close up and walks through the point in plain words.",
        f"Proof: on-screen caption states {proof}, matching the allowed claims list.",
        "Close: full specs on the product page. AI-generated presenter label stays on screen.",
    ])


# Every table that has profile_id, children first. Only the demo profile's rows are deleted from each.
PROFILE_TABLES = ["ad_stats", "ad_tests", "posts", "budget_moves", "approvals", "variants", "videos", "voice_tracks",
                  "scripts", "hooks", "avatars", "trends", "agent_log", "jobs", "platform_credentials",
                  "platform_accounts", "ad_accounts", "cost_ledger", "settings", "brand_kits"]


def clear_profile(conn, pid: int) -> None:
    """Delete the rows of one demo profile (the profile row itself stays, so its id does not change)."""
    is_demo = conn.execute("select is_demo from profiles where id = %s", (pid,)).fetchone()
    if not is_demo or not is_demo[0]:
        raise RuntimeError("profile exists but is not flagged is_demo; refusing to replace it")
    for table in PROFILE_TABLES:
        conn.execute(f"delete from {table} where profile_id = %s", (pid,))  # noqa: S608 (fixed table names)


def seed(conn, now: datetime, reset: bool) -> dict:
    existing = conn.execute("select id, is_demo from profiles where slug = %s", (SLUG,)).fetchone()
    from psycopg.types.json import Jsonb
    if existing:
        if not existing[1]:
            raise RuntimeError("profile exists but is not flagged is_demo; refusing to touch it")
        row = conn.execute("select value from settings where profile_id = %s and key = 'demo_seed_version'", (existing[0],)).fetchone()
        have = row[0] if row else None
        if have == SEED_VERSION and not reset:
            return {"seeded": False, "already_seeded": True, "seed_version": have}
        clear_profile(conn, existing[0])
        conn.execute("update profiles set name = %s, allowed_claims = %s where id = %s", (NAME, Jsonb(ALLOWED), existing[0]))
        pid = existing[0]
        replaced = True
    else:
        pid = conn.execute("insert into profiles(slug, name, allowed_claims, is_demo) values (%s,%s,%s,true) returning id",
                           (SLUG, NAME, Jsonb(ALLOWED))).fetchone()[0]
        replaced = False
    rng = random.Random(20261210)
    conn.execute("insert into settings(profile_id, key, value) values (%s,'demo_seed_version',%s)", (pid, Jsonb(SEED_VERSION)))
    extra = {"brief": BRIEF, "description": BRIEF, "audience": "Day hikers and commuters", "category": "outdoor gear",
             "price_note": "", "reviews": [], "timezone": "UTC"}
    conn.execute("insert into brand_kits(profile_id, product_name, product_url, voice_notes, extra, is_demo) "
                 "values (%s,%s,%s,%s,%s,true)",
                 (pid, PRODUCT, "https://example.com/fernlight/trail-flask", VOICE, Jsonb(extra)))

    # --- trends: the built-in seed list, exactly as the engine stores it (no numbers, no live source) ---------
    for kind, titles in TRENDS.items():
        for title in titles:
            conn.execute(
                "insert into trends(profile_id, kind, title, score, data, source, evidence, observed, is_demo, created_at) "
                "values (%s,%s,%s,null,%s,'seed','seed',null,true,%s)",
                (pid, kind, title, Jsonb({}), now - timedelta(minutes=70)))

    # --- hooks, scripts ---------------------------------------------------------------------------
    hooks = build_hooks(rng)
    batch = "demo-batch-1"
    first_of_angle = {}
    for i, h in enumerate(hooks):
        reasons = ([f"Mentions \"{h['flagged']}\", which is not on the allowed claims list"] if h["flagged"] else [])
        claims = [ALLOWED[h["claim_index"]]] if h["uses_claim"] and not h["flagged"] else []
        hid = conn.execute(
            "insert into hooks(profile_id, batch_key, text, angle, claims, status, reject_reasons, source, "
            "rewrite_attempted, stages, is_demo, created_at) "
            "values (%s,%s,%s,%s,%s,%s,%s,'generated',%s,%s,true,%s) returning id",
            (pid, batch, h["text"], h["angle"], Jsonb(claims), "rejected" if h["flagged"] else "approved",
             Jsonb(reasons), bool(h["flagged"]), Jsonb({"regex": {"passed": not h["flagged"]}}),
             now - timedelta(minutes=46))).fetchone()[0]
        h["id"] = hid
        if not h["flagged"] and h["angle"] not in first_of_angle:
            first_of_angle[h["angle"]] = (hid, h)
    script_ids = []
    for angle, (hid, h) in first_of_angle.items():
        body = script_body(h)
        sid = conn.execute(
            "insert into scripts(profile_id, hook_id, body, claims, status, angle, hook_text, body_text, cta_text, "
            "word_count, est_seconds, is_demo, created_at) values (%s,%s,%s,%s,'approved',%s,%s,%s,%s,%s,%s,true,%s) "
            "returning id",
            (pid, hid, body, Jsonb([ALLOWED[h["claim_index"]]] if h["uses_claim"] else []), angle, h["text"],
             body.split("\n")[1], body.split("\n")[3], len(body.split()), round(len(body.split()) / 2.6, 1),
             now - timedelta(minutes=40))).fetchone()[0]
        script_ids.append(sid)
    approved_hooks = [h["id"] for h in hooks if not h["flagged"]]

    # --- presenters (the engine's gallery has 8) and one voice per presenter ---------------------------------
    avatar_ids, picked_idx = [], [2, 5]
    for i in range(8):
        n = f"{i + 1:02d}"
        avatar_ids.append(conn.execute(
            "insert into avatars(profile_id, external_id, name, picked_by_user, meta, is_demo) "
            "values (%s,%s,%s,%s,%s,true) returning id",
            (pid, f"demo-avatar-{n}", f"Avatar {n}", i in picked_idx,
             Jsonb({"description": f"{rng.choice(DELIVERIES)}; {rng.choice(SETS)}. Synthetic presenter.",
                    "hue": rng.randrange(360), "voice_group": "woman" if i % 2 == 0 else "man"}))).fetchone()[0])
    picked = [avatar_ids[i] for i in picked_idx]
    voice_of = {a: f"demo-voice-{k + 1}" for k, a in enumerate(picked)}
    tracks: dict[tuple[int, int], int] = {}

    # --- videos, variants ---------------------------------------------------------------------------------
    words = [{"word": w, "start": round(k * 0.4, 2), "end": round(k * 0.4 + 0.3, 2)} for k, w in enumerate(("demo " * 60).split())]
    video_ids, video_times, video_avatar = [], [], []
    for b in range(BASE_VIDEOS):
        sid = script_ids[b % len(script_ids)]
        av = rng.choice(picked)
        t = now - timedelta(minutes=(BASE_VIDEOS - b) * 50)
        if (sid, av) not in tracks:
            tracks[(sid, av)] = conn.execute(
                "insert into voice_tracks(profile_id, script_id, voice_id, duration_s, is_demo) values (%s,%s,%s,%s,true) returning id",
                (pid, sid, voice_of[av], round(rng.uniform(23.5, 27.5), 1))).fetchone()[0]
        video_times.append(t)
        video_avatar.append(av)
        video_ids.append(conn.execute(
            "insert into videos(profile_id, script_id, avatar_id, voice_track_id, duration_s, state, meta, is_demo, created_at) "
            "values (%s,%s,%s,%s,%s,'made',%s,true,%s) returning id",
            (pid, sid, av, tracks[(sid, av)], round(rng.uniform(24, 28), 1),
             Jsonb({"music": {"music": "off"}, "words": words}), t)).fetchone()[0])

    variant_rows = []  # (video index, letter index, id)
    with conn.cursor() as cur:
        params = [(pid, video_ids[b], approved_hooks[(b * 7 + li) % len(approved_hooks)], f"Hook {LETTERS[li]}", LETTERS[li],
                   video_times[b] + timedelta(minutes=li)) for b in range(BASE_VIDEOS) for li in range(20)]
        cur.executemany("insert into variants(profile_id, video_id, hook_id, label, letter, state, is_demo, created_at) "
                        "values (%s,%s,%s,%s,%s,'done',true,%s) returning id",
                        [(p[0], p[1], p[2], p[3], p[4], p[5]) for p in params], returning=True)
        ids = []
        while True:
            ids.append(cur.fetchone()[0])
            if not cur.nextset():
                break
    for k, vid in enumerate(ids):
        variant_rows.append((k // 20, k % 20, vid))
    variant_of = {(b, li): vid for b, li, vid in variant_rows}

    # --- accounts and organic posts: 3 accounts per platform, one variant per account per base video -----------
    accounts = []
    for plat in PLATFORMS:
        for n in range(1, ACCOUNTS_PER_PLATFORM + 1):
            aid = conn.execute(
                "insert into platform_accounts(profile_id, platform, handle, status, display_name, is_demo) "
                "values (%s,%s,%s,'not_connected',%s,true) returning id",
                (pid, plat, f"demo-{plat}-{n}", f"Demo {plat} account {n} (not connected)")).fetchone()[0]
            accounts.append((aid, plat))
    waiting = {BASE_VIDEOS - 1, BASE_VIDEOS - 2}  # the two newest base videos wait for the owner
    budget_base = BASE_VIDEOS - 3                 # newest base with ad-test results: winners want more budget
    post_params = []
    for b in range(BASE_VIDEOS):
        for k, (aid, plat) in enumerate(accounts):
            vid = variant_of[(b, (b * 3 + k) % 20)]
            wait = b in waiting
            ext = None if wait else "sandbox-" + hashlib.sha256(f"{vid}|{aid}".encode()).hexdigest()[:12]
            post_params.append((pid, vid, video_ids[b], aid, plat, "awaiting_approval" if wait else "sandboxed", ext,
                                not wait, video_times[b]))
    with conn.cursor() as cur:
        cur.executemany("insert into posts(profile_id, variant_id, video_id, account_id, platform, state, external_id, "
                        "is_simulated, is_demo, created_at) values (%s,%s,%s,%s,%s,%s,%s,%s,true,%s)", post_params)

    # --- ad tests: all 20 variants of every released base video, simulated (3 winners, 14 testing, 3 paused) -----
    test_params = []
    for b in range(BASE_VIDEOS):
        if b in waiting:
            continue
        order = list(range(20))
        rng.shuffle(order)
        kind = {li: ("winner" if k < 3 else "paused" if k < 6 else "testing") for k, li in enumerate(order)}
        for li in range(20):
            state = kind[li]
            hold = (0.52 + rng.random() * 0.2 if state == "winner" else 0.28 + rng.random() * 0.24
                    if state == "testing" else 0.12 + rng.random() * 0.16)
            ctr = (0.021 + rng.random() * 0.018 if state == "winner" else 0.008 + rng.random() * 0.012
                   if state == "testing" else 0.002 + rng.random() * 0.006)
            open_proposal = b == budget_base
            budget = (TEST_DAILY_USD + BOOST_USD if state == "winner" and not open_proposal else
                      0.0 if state == "paused" and not open_proposal else TEST_DAILY_USD)
            test_params.append((pid, variant_of[(b, li)], round(hold, 3), round(ctr, 4), budget, state, video_times[b]))
    with conn.cursor() as cur:
        cur.executemany("insert into ad_tests(profile_id, variant_id, platform, ad_platform, phase, hold_3s, ctr, budget_usd, "
                        "state, is_simulated, sandbox, is_demo, started_at) "
                        "values (%s,%s,'reels','meta','running',%s,%s,%s,%s,true,true,true,%s)", test_params)
    tests = {r[1]: (r[0], r[2].decode() if isinstance(r[2], bytes) else r[2]) for r in conn.execute(
        "select id, variant_id, state from ad_tests where profile_id = %s", (pid,)).fetchall()}

    def winners_of(b):
        return [(li, tests[variant_of[(b, li)]][0]) for li in range(20) if variant_of[(b, li)] in tests
                and tests[variant_of[(b, li)]][1] == "winner"]

    def paused_of(b):
        return [(li, tests[variant_of[(b, li)]][0]) for li in range(20) if variant_of[(b, li)] in tests
                and tests[variant_of[(b, li)]][1] == "paused"]

    # --- approvals, budget moves ------------------------------------------------------------------------------
    def approval(kind, payload, minutes_ago, state="pending"):
        ts = now - timedelta(minutes=minutes_ago)
        aid = conn.execute("insert into approvals(profile_id, kind, payload, state, decided_at, is_demo, created_at) "
                           "values (%s,%s,%s,%s,%s,true,%s) returning id",
                           (pid, kind, Jsonb(payload), state, ts if state != "pending" else None, ts)).fetchone()[0]
        return aid

    def budget_payload(b, pause_ids):
        win = winners_of(b)
        extra = len(win) * BOOST_USD
        max_total = round(extra * TEST_HOURS / 24, 2)
        return {"video_id": video_ids[b], "winners": len(win), "extra_usd": extra, "extra_usd_per_day": extra,
                "max_total_usd": max_total, "remaining_days": TEST_HOURS / 24, "remaining_hours": float(TEST_HOURS),
                "summary": f"{len(win)} winners get ${BOOST_USD:.0f} a day more; {len(pause_ids)} paused variants free "
                           f"${len(pause_ids) * TEST_DAILY_USD:.2f} a day; at most ${max_total:.2f} in total",
                "paused_variants": [f"Hook {LETTERS[li]}" for li, _ in pause_ids], "spends_money": True,
                "units": {"extra_usd": "usd per day", "extra_usd_per_day": "usd per day", "frees_usd_per_day": "usd per day",
                          "max_total_usd": "usd in total until the test ends"},
                "winner_test_ids": [t for _, t in win], "pauses": len(pause_ids),
                "frees_usd_per_day": len(pause_ids) * TEST_DAILY_USD,
                "moves": [{"test_id": t, "variant": f"Hook {LETTERS[li]}", "kind": "boost", "from_usd": TEST_DAILY_USD,
                           "to_usd": TEST_DAILY_USD + BOOST_USD, "extra_usd_per_day": BOOST_USD,
                           "max_extra_total_usd": round(BOOST_USD * TEST_HOURS / 24, 2)} for li, t in win]
                + [{"test_id": t, "variant": f"Hook {LETTERS[li]}", "kind": "pause", "from_usd": TEST_DAILY_USD, "to_usd": 0.0,
                    "extra_usd_per_day": 0.0, "max_extra_total_usd": 0.0}
                   for li, t in pause_ids],
                "unit": "per_day", "simulated": True, "evidence_hours": float(TEST_HOURS)}

    approval("budget_move", budget_payload(budget_base, paused_of(budget_base)), 12)
    for k, b in enumerate([6, 20, 34]):  # earlier proposals this week: approved in sandbox, applied (recorded only)
        aid = approval("budget_move", budget_payload(b, []), 60 * (40 - 10 * k), state="approved")
        conn.execute("insert into budget_moves(profile_id, approval_id, amount_usd, status, sandbox, is_demo, created_at) "
                     "values (%s,%s,%s,'approved',true,true,%s)", (pid, aid, 3 * BOOST_USD, now - timedelta(hours=40 - 10 * k)))
    organic = len(accounts)
    total_daily = round(20 * TEST_DAILY_USD, 2)
    cap = round(total_daily * TEST_HOURS / 24, 2)
    for b, minutes in ((BASE_VIDEOS - 1, 31), (BASE_VIDEOS - 2, 33)):
        approval("post_batch", {                      # organic posts only: approving it never starts paid ads
            "video_id": video_ids[b], "variants": 20, "platforms": PLATFORMS, "organic_posts": organic, "spends_money": False,
            "summary": f"{organic} organic posts of one video (one variant per account); no ad spend",
            "organic": [{"platform": plat, "account": f"demo-{plat}-{(k % ACCOUNTS_PER_PLATFORM) + 1}",
                         "variant": f"Hook {LETTERS[(b * 3 + k) % 20]}"} for k, (_, plat) in enumerate(accounts)]},
            minutes)
        approval("ad_test", {                         # the paid hook test is its own approval, spend stated per day and in total
            "video_id": video_ids[b], "variants": 20, "daily_usd_each": TEST_DAILY_USD, "total_daily_usd": total_daily,
            "hours": float(TEST_HOURS), "max_total_usd": cap, "unit": "per_day",
            "units": {"daily_usd_each": "usd per day per variant", "total_daily_usd": "usd per day, all variants",
                      "max_total_usd": "usd in total for the whole test"},
            "spends_money": True,
            "summary": (f"Paid hook test: 20 variants at ${TEST_DAILY_USD:.2f} a day each (${total_daily:.2f} a day) for "
                        f"{TEST_HOURS:.0f} h: at most ${cap:.2f} in total")},
            minutes - 1)
    review = [h for h in hooks if not h["flagged"]][-4:]   # passed the fixed rules, no reviewer verdict: the owner checks them
    approval("claims_review", {
        "batch_key": batch, "hook_ids": [h["id"] for h in review], "lines": [h["text"] for h in review],
        "reason": "the claims reviewer gave no verdict for these lines; they passed the fixed rules",
        "summary": f"{len(review)} hook lines need your claims check before they can be used"}, 35)

    # --- agent log: one line per named agent, the messages the engine's workers write ---------------------------
    test_total = len(test_params)
    win_total = sum(1 for t in test_params if t[5] == "winner")
    test_testing = sum(1 for t in test_params if t[5] == "testing")
    test_paused = sum(1 for t in test_params if t[5] == "paused")
    n_flagged = sum(1 for h in hooks if h["flagged"])
    latest_base = f"base video {BASE_VIDEOS}"
    formats, hook_structs = len(TRENDS["format"]), len(TRENDS["hook"])
    n_trends = sum(len(v) for v in TRENDS.values())
    lines = [  # (minutes ago, agent, message, status)
        (1, "Cutter", f"Cutting {latest_base}", "running"),
        (2, "Hook swapper", f"Made 20 hook variants of {latest_base}", "done"),
        (6, "Caption burner", "captions burned in, word error rate 0.021", "done"),
        (8, "Music matcher", "music off", "done"),
        (12, "Budget mover", f"3 winners want ${3 * BOOST_USD:.0f} more ad spend", "waiting_for_you"),
        (19, "Winner picker", f"{win_total} winners, {test_testing} testing, {test_paused} paused (simulated stats)", "done"),
        (21, "Hook tester", "20 variants under test (simulated stats, sandbox)", "done"),
        (24, "Voice caster", "voice cast for presenter Avatar 03", "done"),
        (25, "Read director", "read direction set: presenter voice, upbeat, direct; one take per line", "done"),
        (26, "Pacing check", "25.1s read, 2.6 words/s, 60 word timings", "done"),
        (28, "Lip sync check", f"Checking lip sync on {latest_base}", "running"),
        (31, "Scheduler", f"{organic} organic posts planned, one variant per account; waiting for your approval", "waiting_for_you"),
        (33, "Scheduler", f"{organic} organic posts planned, one variant per account; waiting for your approval", "waiting_for_you"),
        (36, "Ad uploader", "sandbox: 20 ad creatives recorded, nothing uploaded", "done"),
        (38, "Avatar caster", "presenter Avatar 03 cast", "done"),
        (40, "Set dresser", "set and background applied", "done"),
        (41, "B-roll picker", "no product media in the brand kit, skipped", "done"),
        (46, "Script writer", f"{len(script_ids)} scripts written, one per angle group", "done"),
        (47, "Hook writer", f"Wrote {len(hooks)} hooks from 1 brief", "done"),
        (54, "Claims checker", f"{len(hooks) - n_flagged} of {len(hooks)} hooks passed; {n_flagged} held back", "done"),
        (63, "Format spotter", f"{formats} formats", "done"),
        (64, "Hook miner", f"{hook_structs} hook structures", "done"),
        (66, "Ad library reader", "no ad source active", "done"),
        (71, "Trend scanner", f"{n_trends} items from 1 sources (0 live, {n_trends} seed library)", "done"),
    ]
    assert {a for _, a, _, _ in lines} == set(DEPT_OF), "every named agent needs a line"
    for minutes_ago, role, message, status in lines:
        conn.execute("insert into agent_log(ts, profile_id, agent, department, message, status, is_demo) "
                     "values (%s,%s,%s,%s,%s,%s,true)",
                     (now - timedelta(minutes=minutes_ago) + timedelta(seconds=1 if status == "waiting_for_you" else 0),
                      pid, role, DEPT_OF[role], message, status))
    return {"seeded": True, "already_seeded": False, "replaced": replaced, "seed_version": SEED_VERSION,
            "ad_tests": test_total}


def profile_counts(conn) -> dict[str, int]:
    row = conn.execute("select id from profiles where slug = %s", (SLUG,)).fetchone()
    if not row:
        return {}
    out = {}
    for t in ["trends", "hooks", "scripts", "avatars", "voice_tracks", "videos", "variants", "posts", "ad_tests",
              "approvals", "budget_moves", "agent_log", "platform_accounts"]:
        out[t] = conn.execute(f"select count(*) from {t} where profile_id = %s", (row[0],)).fetchone()[0]
    return out


def table_counts(conn) -> dict[str, int]:
    """Row counts per table; table names are decoded in case the driver returns catalogue names as bytes."""
    names = []
    for (n,) in conn.execute("select table_name from information_schema.tables "
                             "where table_schema = current_schema() and table_type = 'BASE TABLE' order by table_name"):
        names.append(n.decode() if isinstance(n, (bytes, bytearray)) else str(n))
    return {n: conn.execute(f'select count(*) from "{n}"').fetchone()[0] for n in names}


def run(env=None, reset: bool = False) -> dict:
    url = database_url(env)
    result: dict = {"generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
    if not url:
        return {**result, "ok": True, "skipped": "no DATABASE_URL secret"}
    try:
        import psycopg
        with psycopg.connect(url, connect_timeout=20) as conn:  # one transaction: all rows or none
            result.update(seed(conn, datetime.now(timezone.utc).replace(microsecond=0), reset))
            result["demo_rows"] = profile_counts(conn)
            conn.commit()
            conn.autocommit = True
            result["tables"] = table_counts(conn)
        result["ok"] = True
    except Exception as exc:  # noqa: BLE001
        result.update({"ok": False, "error": safe_error(exc)})
    return result


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None)
    ap.add_argument("--reset", action="store_true", help="delete and rebuild the demo profile")
    args = ap.parse_args(argv)
    result = run(reset=args.reset)
    text = json.dumps(result, indent=2, sort_keys=True, default=str)
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
