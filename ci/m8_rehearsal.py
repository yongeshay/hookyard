#!/usr/bin/env python3
"""M8 rehearsal: one brief through every real stage, small on purpose (CPU lip-sync is expensive).

  python ci/m8_rehearsal.py --mode dev|real --out out --status m8-rehearsal.json --usage usage.json [--redo-from STAGE]

real  writes to the database in DATABASE_URL (the live one, from the GitHub secret) under a NEW demo profile
      `m8-rehearsal` ("M8 rehearsal: Fernwick Lamp Co (DEMO, fictional)"); every row it writes is is_demo; simulated
      ad stats are is_simulated. The seeded demo profile is never touched (every job claim is limited to this profile).
dev   same chain in a throwaway schema (dropped at the end), stub brain, and the `dev_mix` presenter: only the first clip
      (the 3 s hook) is lip-synced on Modal, every other clip is the offline placeholder.
Both: sandbox forced on (nothing is posted, nothing is spent on ads), presenter estimate checked against
HOOKYARD_MODAL_MAX_USD before any Modal call. The run is resumable: running it again continues where it stopped, and
filmed clips are reused from storage. --redo-from edit|variants|publishing remakes that stage and everything after it.

Shape of the real run: 1 base video (~20-25 s, real Kokoro voice, real MuseTalk presenter on Modal CPU) + 3 real
alternative hooks -> 3 real variants. The other 17 variants of the plan's 20 are NOT made and NOT faked.
The post batch is approved by this script as a sandbox-only stand-in (recorded as such; refused for any live send),
so the simulated 48 h test can run; the budget proposal it produces is left PENDING for the owner.
Output: status JSON (counts, timings, gates, sync, Modal seconds and cost, rows per table, media keys, error class
names; no secrets, no connection string), a usage file for the Modal ledger, and samples (base, variants, contact sheet).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import threading
import time
import traceback
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "engine"), str(ROOT), str(ROOT / "ci")]
os.environ["HOOKYARD_SANDBOX"] = "1"

import psycopg  # noqa: E402
from psycopg.types.json import Jsonb  # noqa: E402

from hookyard_engine import approvals, departments, queue  # noqa: E402,F401
from hookyard_engine.brandkit import create_brand_kit, load_brief  # noqa: E402
from hookyard_engine.config import load_settings  # noqa: E402
from hookyard_engine.db import apply_migrations, connect, create_profile  # noqa: E402
from hookyard_engine.pipeline import start_brief  # noqa: E402
from hookyard_engine.registry import PluginSet  # noqa: E402
from hookyard_engine.worker import run_once  # noqa: E402

SLUG, NAME = "m8-rehearsal", "M8 rehearsal: Fernwick Lamp Co (DEMO, fictional)"
CLAIMS = ["Rechargeable over USB-C", "Clips onto desks, shelves and bed frames", "Three brightness levels",
          "Warm and cool light modes", "Folds flat to fit in a bag", "Priced under $30"]
KIT = dict(product_name="Fernwick Clip Lamp", category="clip-on reading lamps",
           description="A small rechargeable clip-on lamp for desks, shelves and bed frames.",
           audience="students and night-time readers who share a room",
           voice_notes="Friendly, plain and a little dry. Short sentences. No hype.", price_note="under $30")
N_HOOKS, VARIANTS, MAX_SCRIPTS = 12, 3, 3
PLAN_VARIANTS = 20
STAGE_ORDER = ["trends.scan", "scripts.hooks", "scripts.scripts", "creators.cast", "voice.synthesize", "creators.render",
               "edit.compose", "variants.make", "publishing.queue", "publishing.post_approved", "publishing.ad_test_approved", "testing.start",
               "publishing.tick", "publishing.post_one", "testing.evaluate", "testing.apply_budgets"]
REDO = {"edit": "edit.compose", "variants": "variants.make", "publishing": "publishing.queue"}
CONTENT_TABLES = ["brand_kits", "trends", "hooks", "scripts", "avatars", "voice_tracks", "videos", "variants",
                  "platform_accounts", "posts", "ad_tests", "ad_stats", "approvals", "budget_moves", "agent_log",
                  "cost_ledger", "jobs", "rate_events"]
SECRETISH = re.compile(r"(postgres(ql)?://\S+|ak-\w+|as-\w+|AIza[\w-]+|hf_\w+|gh[pso]_\w+)")


def now() -> datetime:
    return datetime.now(timezone.utc)


def scrub(text: str) -> str:
    return SECRETISH.sub("[redacted]", str(text))[:300]


# ------------------------------------------------------------------------------------------------ demo product media
def demo_media(out: Path) -> list[dict]:
    """Three synthetic product stills, each labelled DEMO: a stand-in for the brand's own product photos."""
    from PIL import Image, ImageDraw, ImageFont
    out.mkdir(parents=True, exist_ok=True)

    def font(size):
        for f in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf"):
            if os.path.exists(f):
                return ImageFont.truetype(f, size)
        return ImageFont.load_default()

    specs = [("lamp_bedframe.png", "Clips onto a bed frame", ["lamp", "clip", "bed", "frame", "desk", "shelf", "clips"], (46, 58, 74)),
             ("lamp_folded.png", "Folds flat for a bag", ["fold", "folds", "flat", "bag", "pack", "carry", "small"], (74, 52, 46)),
             ("lamp_usbc.png", "Charges over USB-C", ["usb", "charge", "charges", "cable", "rechargeable", "battery", "light", "warm", "cool", "brightness"], (40, 70, 56))]
    items = []
    for name, caption, tags, bg in specs:
        im = Image.new("RGB", (1080, 1350), bg)
        d = ImageDraw.Draw(im)
        for y in range(0, 1350, 6):              # soft vertical gradient so it is not a flat card
            d.line([(0, y), (1080, y)], fill=tuple(min(255, c + y // 40) for c in bg))
        # a simple clip lamp: clamp, arm, head, warm cone of light
        d.polygon([(380, 980), (700, 980), (680, 1060), (400, 1060)], fill=(30, 30, 34))
        d.rectangle([520, 620, 556, 990], fill=(210, 210, 214))
        d.ellipse([400, 470, 720, 640], fill=(236, 236, 240))
        d.polygon([(450, 610), (670, 610), (860, 930), (260, 930)], fill=(255, 226, 150))
        d.ellipse([400, 470, 720, 640], outline=(120, 120, 128), width=6)
        if "USB" in caption:
            d.rounded_rectangle([600, 1000, 900, 1040], 18, fill=(20, 20, 20))
        d.rectangle([0, 0, 1080, 150], fill=(0, 0, 0))
        d.text((540, 75), "DEMO PRODUCT IMAGE (fictional)", font=font(52), fill=(255, 210, 60), anchor="mm")
        d.text((540, 1230), caption, font=font(64), fill=(255, 255, 255), anchor="mm")
        p = out / name
        im.save(p)
        items.append({"path": str(p), "kind": "image", "tags": tags, "label": f"DEMO: {caption}"})
    return items


# ------------------------------------------------------------------------------------------------ driver
class Rehearsal:
    def __init__(self, args):
        self.a = args
        self.out = Path(args.out)
        (self.out / "samples").mkdir(parents=True, exist_ok=True)
        self.st: dict = {"workflow": "m8-rehearsal", "mode": args.mode, "ok": False, "sandbox": True, "error_classes": [],
                         "started_at": now().isoformat(), "commit": os.environ.get("GITHUB_SHA"), "notes": []}
        self.stage_runs: list[dict] = []
        self.schema: str | None = None
        self.pid: int | None = None
        self.settings = load_settings()
        self.plugins = PluginSet(self.settings)
        self.conn = None
        self._stop = threading.Event()

    # ---------------------------------------------------------------- connection
    def connect(self):
        self.conn = connect()
        if self.schema:
            self.conn.execute(f"set search_path to {self.schema}")
        return self.conn

    def keepalive(self):
        """A second connection pinging once a minute so the database stays awake while Modal films (the main connection
        sits idle between clips)."""
        def loop():
            try:
                c = connect()
            except Exception:  # noqa: BLE001
                return
            while not self._stop.wait(60):
                try:
                    c.execute("select 1")
                except Exception:  # noqa: BLE001
                    try:
                        c = connect()
                    except Exception:  # noqa: BLE001
                        pass
            try:
                c.close()
            except Exception:  # noqa: BLE001
                pass
        threading.Thread(target=loop, daemon=True).start()

    def q(self, sql: str, args=()):
        return self.conn.execute(sql, args).fetchall()

    def one(self, sql: str, args=()):
        return self.conn.execute(sql, args).fetchone()

    # ---------------------------------------------------------------- setup
    def setup(self):
        self.connect()
        if self.a.mode == "dev":
            self.schema = "m8dev_" + uuid.uuid4().hex[:8]
            self.conn.execute(f"create schema {self.schema}")
            self.conn.execute(f"set search_path to {self.schema}")
            apply_migrations(self.conn)
            # storage keys contain the profile id and the Modal Volume is shared: keep dev ids far from real ones
            self.conn.execute(f"alter table profiles alter column id restart with {900000 + int(uuid.uuid4().int % 90000)}")
        else:
            self.st["migrations_seen"] = [r["filename"] for r in self.q("select filename from schema_migrations order by filename")]
        row = self.one("select id from profiles where slug=%s", (SLUG,))
        if row:
            self.pid = row["id"]
            self.st["profile"] = {"id": self.pid, "slug": SLUG, "created": False}
        else:
            self.pid = create_profile(self.conn, SLUG, NAME, CLAIMS, is_demo=True)
            create_brand_kit(self.conn, self.pid, is_demo=True, **KIT)
            store = self.plugins.storage
            media = [{**m, "path": store.put(f"profiles/{self.pid}/media/{Path(m['path']).name}", Path(m["path"]).read_bytes())}
                     for m in demo_media(self.out / "media")]
            self.conn.execute("update brand_kits set extra = extra || %s where profile_id=%s",
                              (Jsonb({"media": media, "label_position": "top-left"}), self.pid))
            self.st["profile"] = {"id": self.pid, "slug": SLUG, "created": True}
        self.st["profile"]["name"] = NAME
        demo = self.one("select count(*)::int as n from profiles where is_demo and slug<>%s", (SLUG,))["n"]
        self.st["other_demo_profiles_untouched"] = demo
        if self.a.redo_from:
            self.redo(REDO[self.a.redo_from])
        # a previous run that died mid-job: release its locks (only this profile's jobs)
        self.conn.execute("update jobs set status='queued', locked_at=null, locked_by=null, last_error='released by rehearsal restart' "
                          "where profile_id=%s and status='running'", (self.pid,))
        self.conn.execute("update jobs set status='queued', attempts=0, run_after=now() where profile_id=%s and status='dead'", (self.pid,))

    def redo(self, job_type: str):
        """Remake one stage and everything after it: delete the rows those stages wrote, drop their later jobs, and queue
        the stage's job again. Filmed clips stay in storage and are reused."""
        later = STAGE_ORDER[STAGE_ORDER.index(job_type) + 1:]
        p = self.pid
        if job_type == "edit.compose":
            self.conn.execute("delete from videos where profile_id=%s", (p,))
        if job_type in ("edit.compose", "variants.make"):
            self.conn.execute("delete from variants where profile_id=%s", (p,))
        for t in ("budget_moves", "approvals", "ad_stats", "ad_tests", "posts"):
            self.conn.execute(f"delete from {t} where profile_id=%s", (p,))
        self.conn.execute("delete from jobs where profile_id=%s and type = any(%s)", (p, later))
        self.conn.execute("update jobs set status='queued', attempts=0, run_after=now(), last_error=null where profile_id=%s and type=%s",
                          (p, job_type))
        self.st["redo_from"] = job_type

    # ---------------------------------------------------------------- the worker loop
    def drain(self, max_jobs: int = 200):
        for _ in range(max_jobs):
            nxt = self.one("select id, type from jobs where profile_id=%s and status='queued' and run_after <= now() "
                           "order by run_after, id limit 1", (self.pid,))
            if nxt is None:      # a retry waiting out its backoff (e.g. an overloaded LLM): wait for it, up to 10 minutes
                soon = self.one("select extract(epoch from (min(run_after) - now()))::float as s from jobs where profile_id=%s "
                                "and status='queued'", (self.pid,))["s"]
                if soon is not None and 0 < soon <= 600:
                    time.sleep(soon + 1)
                    continue
                return
            t0 = time.monotonic()
            try:
                run_once(self.conn, self.plugins, profile_id=self.pid)
            except psycopg.OperationalError as exc:
                self.st["notes"].append(f"database connection dropped during {nxt['type']}; reconnected")
                self.st["error_classes"].append("OperationalError")
                self.connect()
                for c in getattr(exc, "hk_costs", []):
                    self.conn.execute("insert into cost_ledger(profile_id, slot, plugin, amount_usd, note, is_demo) "
                                      "values (%s,%s,%s,%s,%s,true)", (self.pid, c["slot"], c["plugin"], c["amount_usd"],
                                                                        c["note"] + " (connection dropped)"))
                self.conn.execute("update jobs set status='queued', locked_at=null, locked_by=null where id=%s and status='running'",
                                  (nxt["id"],))
                continue
            job = self.one("select status, attempts, last_error from jobs where id=%s", (nxt["id"],))
            self.stage_runs.append({"type": nxt["type"], "job_id": nxt["id"], "wall_s": round(time.monotonic() - t0, 2),
                                    "status": job["status"], "attempts": job["attempts"],
                                    "error_class": (job["last_error"] or "").split(":")[0] or None if job["status"] != "done" else None})
            if job["status"] != "done":
                self.st["error_classes"].append((job["last_error"] or "Error").split(":")[0])
                if nxt["type"] in ("creators.render",):      # never retry the paid stage blindly in the same run
                    self.conn.execute("update jobs set status='dead' where id=%s and status='queued'", (nxt["id"],))
        self.st["notes"].append("drain stopped at max_jobs")

    # ---------------------------------------------------------------- the run
    def run(self):
        brief = load_brief(self.conn, self.pid)
        start_brief(self.conn, self.pid, brief, n_hooks=N_HOOKS, base_videos=1, variants=VARIANTS, max_scripts=MAX_SCRIPTS)
        self.keepalive()
        self.drain()
        video = self.one("select * from videos where profile_id=%s order by id desc limit 1", (self.pid,))
        if video is None:
            raise RuntimeError("no base video was made")
        appr = self.one("select * from approvals where profile_id=%s and kind='post_batch' order by id desc limit 1", (self.pid,))
        if appr is None:
            raise RuntimeError("no post batch approval was created")
        if self.a.owner_decides:
            # leave the post batch for the owner: the Map's Approve tap queues publishing.post_approved and the engine tick
            # records the posts in sandbox and starts the (simulated) test on the real clock
            self.st["post_batch_left_for_owner"] = appr["id"]
            return
        t0 = now()
        test_appr = self.one("select * from approvals where profile_id=%s and kind='ad_test' and (payload->>'video_id')::bigint=%s "
                             "order by id desc limit 1", (self.pid, video["id"]))
        for a in [appr] + ([test_appr] if test_appr else []):
            if a["state"] != "pending":
                continue
            # sandbox-only stand-in decision, so the simulated test can run; refused for any live send (guard.require_live)
            self.conn.execute("update approvals set payload = payload || %s where id=%s",
                              (Jsonb({"sandbox_only": True, "decided_by": "M8 rehearsal script (sandbox stand-in, not the owner)"}), a["id"]))
            approvals.decide(self.conn, a["id"], "approved")
        self.conn.execute("update jobs set payload = payload || %s where profile_id=%s and status='queued' "
                          "and type in ('publishing.post_approved','publishing.ad_test_approved')",
                          (Jsonb({"as_of": t0.isoformat()}), self.pid))
        self.drain()
        for d in range(0, 6):                 # release the planned organic posts day by day on a simulated clock
            queue.enqueue(self.conn, "publishing.tick", {"as_of": (t0 + timedelta(days=d, hours=16)).isoformat()}, profile_id=self.pid,
                          is_demo=True, idempotency_key=f"m8:tick:{video['id']}:{d}")
            self.drain()
        start = self.one("select min(t.started_at) as s from ad_tests t join variants v on v.id=t.variant_id where v.video_id=%s",
                         (video["id"],))["s"] or t0
        snaps = []
        for h in (12, 24, 36, 48):           # the simulated 48 h test
            queue.enqueue(self.conn, "testing.evaluate", {"video_id": video["id"], "as_of": (start + timedelta(hours=h)).isoformat()},
                          profile_id=self.pid, is_demo=True, idempotency_key=f"m8:eval:{video['id']}:{h}")
            self.drain()
            c = {r["state"]: r["n"] for r in self.q("select t.state, count(*)::int as n from ad_tests t join variants v on v.id=t.variant_id "
                                                    "where v.video_id=%s group by 1", (video["id"],))}
            snaps.append({"hours": h, **{k: c.get(k, 0) for k in ("winner", "testing", "paused")}})
        self.st["test_snapshots"] = snaps

    # ---------------------------------------------------------------- report
    def report(self):
        p = self.pid
        st = self.st
        video = self.one("select * from videos where profile_id=%s order by id desc limit 1", (p,))
        variants = self.q("select * from variants where profile_id=%s order by letter", (p,))
        render_job = self.one("select result from jobs where profile_id=%s and type='creators.render' and status='done' order by id desc limit 1", (p,))
        rres = (render_job or {}).get("result") or {}
        stages: dict[str, dict] = {}
        for r in self.stage_runs:
            s = stages.setdefault(r["type"], {"runs": 0, "wall_s": 0.0, "failed": 0})
            s["runs"] += 1
            s["wall_s"] = round(s["wall_s"] + r["wall_s"], 2)
            s["failed"] += r["status"] != "done"
        st["stages"] = {k: stages[k] for k in STAGE_ORDER if k in stages}
        st["jobs"] = {r["type"]: {"status": r["status"], "attempts": r["attempts"], "error_class": (r["last_error"] or "").split(":")[0] or None,
                                  "error": scrub(r["last_error"]) if r["last_error"] and r["status"] != "done" else None}
                      for r in self.q("select distinct on (type) type, status, attempts, last_error from jobs where profile_id=%s "
                                      "order by type, id desc", (p,))}
        rows = {}
        for t in CONTENT_TABLES:
            try:
                rows[t] = self.one(f"select count(*)::int as n from {t} where profile_id=%s", (p,))["n"]
            except psycopg.Error:
                self.conn.rollback() if self.conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE else None
        st["rows_written"] = rows
        flags = {}
        for t in [x for x in CONTENT_TABLES if x not in ("jobs", "rate_events", "brand_kits")] + ["jobs", "brand_kits"]:
            try:
                flags[t] = self.one(f"select coalesce(bool_and(is_demo), true) as b from {t} where profile_id=%s", (p,))["b"]
            except psycopg.Error:
                pass
        st["all_rows_is_demo"] = all(flags.values())
        st["is_demo_by_table"] = flags
        st["simulated_flags"] = {
            "ad_tests": self.one("select coalesce(bool_and(is_simulated), true) as b from ad_tests where profile_id=%s", (p,))["b"],
            "ad_stats": self.one("select coalesce(bool_and(is_simulated), true) as b from ad_stats where profile_id=%s", (p,))["b"]}
        hooks = self.one("select count(*) filter (where status='approved')::int as a, count(*)::int as n from hooks where profile_id=%s", (p,))
        scripts = self.q("select id, status, word_count, est_seconds, angle from scripts where profile_id=%s order by id", (p,))
        done_variants = [v for v in variants if v["state"] == "done"]
        st["counts"] = {
            "hooks_written": hooks["n"], "hooks_approved": hooks["a"],
            "scripts": len(scripts), "scripts_approved": sum(1 for s in scripts if s["status"] == "approved"),
            "base_videos": 1 if video else 0, "variants_made": len(done_variants),
            "finished_videos": (1 if video and video["gates_ok"] else 0) + sum(1 for v in done_variants if v["gates_ok"]),
            "variants_planned_per_base": PLAN_VARIANTS, "variants_not_made": PLAN_VARIANTS - len(done_variants),
            "note": f"deliberately small: {len(done_variants)} real variants; the other {PLAN_VARIANTS - len(done_variants)} of the plan's "
                    f"{PLAN_VARIANTS} were not made and are not faked"}
        if video:
            g = video["gates"] or {}
            meta = video["meta"] or {}
            st["base_video"] = {"id": video["id"], "duration_s": float(video["duration_s"]), "gates_ok": video["gates_ok"],
                                "failed_gates": g.get("failed", []), "attempts": len(meta.get("attempts", [])),
                                "gates": {k: (v.get("ok") if isinstance(v, dict) else v) for k, v in (g.get("gates") or {}).items()},
                                "measured": g.get("measured"), "wer": meta.get("wer"), "broll": meta.get("broll"),
                                "ai_label": video["ai_label"], "media_url_set": bool(meta.get("media_url")),
                                "edit_timings": (meta.get("timings") or {}).get("steps")}
        st["variants"] = [{"letter": v["letter"], "state": v["state"], "gates_ok": v["gates_ok"], "hook_id": v["hook_id"],
                           "duration_s": (v["meta"] or {}).get("duration_s"), "hook_s": (v["meta"] or {}).get("hook_s"),
                           "join_ok": ((v["meta"] or {}).get("join") or {}).get("ok"), "failed_gates": (v["gates"] or {}).get("failed"),
                           "error": scrub(v["error"]) if v["error"] else None} for v in variants]
        st["presenter"] = {k: rres.get(k) for k in ("engine", "face", "footage_all_s", "hooks_dropped_unfilmed", "clips", "filmed", "cached", "footage_s", "footage_filmed_s",
                                                    "estimate_usd", "modal_seconds", "modal_usd", "batches", "clip_timings")}
        st["presenter"]["chunks"] = [{"start": c["start"], "end": c["end"], "beats": c["beats"]} for c in rres.get("chunks", [])]
        st["sync_score"] = rres.get("sync")
        if (not st["sync_score"] or st["sync_score"].get("error")) and rres.get("footage_uri"):
            st["sync_score_proxy"] = self.proxy_sync(rres["footage_uri"])
        usage = self.plugins.avatar.usage() if "avatar" in self.plugins._cache else []
        st["modal"] = {"seconds_this_run": round(sum(u["seconds"] for u in usage), 1),
                       "est_usd_this_run": round(sum(u["usd"] for u in usage), 4),
                       "calls": [{k: u.get(k) for k in ("what", "seconds", "usd", "clips", "done", "footage_s")} for u in usage],
                       "cost_ledger_rows_usd": float(self.one("select coalesce(sum(amount_usd),0) as s from cost_ledger where profile_id=%s", (p,))["s"])}
        st["approvals"] = [{"id": a["id"], "kind": a["kind"], "state": a["state"],
                            "decided_by": (a["payload"] or {}).get("decided_by", "owner" if a["state"] != "pending" else None),
                            "summary": {k: (a["payload"] or {}).get(k) for k in ("winners", "extra_usd", "variants", "organic_posts", "simulated")}}
                           for a in self.q("select * from approvals where profile_id=%s order by id", (p,))]
        st["approvals_pending_for_owner"] = sum(1 for a in st["approvals"] if a["state"] == "pending")
        st["posts"] = {r["state"]: r["n"] for r in self.q("select state, count(*)::int as n from posts where profile_id=%s group by 1", (p,))}
        st["ad_tests"] = [dict(r) for r in self.q(
            "select v.letter, t.state, t.impressions, t.views_3s, t.hold_3s::float as hold_3s, t.ctr::float as ctr, t.budget_usd::float as budget_usd, "
            "round(t.win_prob::numeric, 4)::float as win_prob, t.is_simulated from ad_tests t join variants v on v.id=t.variant_id "
            "where t.profile_id=%s order by v.letter", (p,))]
        st["media"] = {"base": {"key": (video["meta"] or {}).get("media_key") if video else None, "url_set": bool(video and str(video["storage_uri"]).startswith("http"))},
                       "variants": {v["letter"]: {"key": (v["meta"] or {}).get("media_key"), "url_set": str(v["storage_uri"] or "").startswith("http")}
                                    for v in done_variants},
                       "storage_plugin": self.settings.plugin_name("storage")}
        brain = self.plugins._cache.get("brain")
        st["llm"] = {"plugin": self.settings.plugin_name("brain"), "calls": getattr(brain, "calls", 0), "retries": getattr(brain, "retries", 0)}
        st["plugins"] = {s: self.settings.plugin_name(s) for s in ("brain", "trends", "voice", "avatar", "render", "storage", "publish", "ads")}
        ok_video = bool(video and video["gates_ok"])
        st["checks"] = {
            "base_video_passed_gates": ok_video,
            "variants_all_passed": bool(done_variants) and all(v["gates_ok"] for v in done_variants) and not [v for v in variants if v["state"] != "done"],
            "variants_planned_for_rehearsal": VARIANTS,
            "media_urls_on_rows": st["media"]["base"]["url_set"] and all(x["url_set"] for x in st["media"]["variants"].values())
                                  if self.settings.plugin_name("storage") == "modal_volume" else None,
            "posts_all_sandboxed": (set(st["posts"]) <= {"sandboxed"} and bool(st["posts"])) if not self.a.owner_decides
                                   else set(st["posts"]) <= {"awaiting_approval"},
            "budget_proposal_pending": any(a["kind"] == "budget_move" and a["state"] == "pending" for a in st["approvals"]),
            "all_rows_is_demo": st["all_rows_is_demo"],
            "simulated_stats_flagged": all(st["simulated_flags"].values()),
            "nothing_sent": not any(e.get("executed") for e in self.plugins.recorder.entries),
        }
        st["ok"] = bool(ok_video and st["checks"]["variants_all_passed"] and st["checks"]["posts_all_sandboxed"]
                        and st["all_rows_is_demo"] and st["checks"]["simulated_stats_flagged"] and st["checks"]["nothing_sent"])
        return video, done_variants

    # ---------------------------------------------------------------- capacity (real measurement -> settings + json)
    def capacity(self) -> dict | None:
        """Weekly capacity from what filming really cost: every container-second of every presenter batch of this rehearsal
        (HOOKYARD_PRIOR_BATCHES holds batches of earlier, interrupted runs, as recorded in their cost_ledger rows) over the
        seconds of footage they produced. Cold starts are taken from the batch whose clips report their own render time."""
        from gpu import capacity as cap
        p = self.st.get("presenter") or {}
        if self.settings.plugin_name("avatar") != "modal_presenter":
            return None
        batches = [b for b in (p.get("batches") or []) if b.get("clips")]
        try:
            prior = json.loads(os.environ.get("HOOKYARD_PRIOR_BATCHES") or "[]")
        except ValueError:
            prior = []
        timings = [t for t in (p.get("clip_timings") or []) if t.get("render_s")]
        if not batches and not prior:
            return None
        total_s = sum(float(b["seconds"]) for b in batches) + sum(float(b["seconds"]) for b in prior)
        footage = float(p.get("footage_all_s") or p.get("footage_s") or 0)     # body chunks + hook clips
        if footage <= 0:
            return None
        n_batches = len(batches) + len(prior)
        cold = 70.0
        if timings and batches:
            cold = max(sum(float(b["seconds"]) for b in batches) - sum(t["render_s"] for t in timings), 0.0) / max(len(batches), 1)
        warm = max(total_s - cold * n_batches, 1.0) / footage
        storage_gib = float(os.environ.get("HOOKYARD_CAPACITY_STORAGE_GIB") or 3.712)   # the winner's weights (M3 convention)
        return {"measured_at": now().isoformat(), "source": "M8 rehearsal (real run, all presenter batches)", "engine": p.get("engine"),
                "device": "cpu", "footage_s": round(footage, 2), "container_s_total": round(total_s, 1), "batches": n_batches,
                "warm_container_s_per_footage_s": round(warm, 2), "cold_start_s": round(cold, 1),
                "storage_gib_assumed": storage_gib,
                "assumptions": "1 base video = 25 s + 20 hooks x 3 s = 85 s of footage, one container start per base video; Modal list prices + 10%",
                "at_5_usd": cap.capacity(None, warm, cold, 5.0, storage_gib), "at_30_usd": cap.capacity(None, warm, cold, 30.0, storage_gib),
                "gpu": "unmeasured: the Modal account has no payment method, so it cannot run any GPU function"}

    def proxy_sync(self, uri: str) -> dict:
        """Free fallback when the SyncNet scorer cannot run on Modal: mouth opening vs voice loudness on the raw presenter
        footage (ci/m3_sync_score.py; a weak proxy, M3 found it disagrees with SyncNet on MuseTalk)."""
        try:
            from m3_sync_score import score_video
            p = self.out / "footage_for_score.mp4"
            p.write_bytes(self.plugins.storage.read_uri(uri))
            return score_video(str(p))
        except Exception as exc:  # noqa: BLE001
            return {"error": type(exc).__name__}

    def write_capacity(self, c: dict):
        a5, a30 = c["at_5_usd"], c["at_30_usd"]
        value = {"videos": int(a5["finished_videos_per_week"]), "measured_at": c["measured_at"],
                 "note": (f"Upper bound, CPU only (no GPU without a Modal payment method): $5/mo ~{a5['base_videos_per_week']} base, "
                          f"{int(a5['finished_videos_per_week'])} finished/wk; $30/mo ~{a30['base_videos_per_week']} base, "
                          f"{int(a30['finished_videos_per_week'])} finished. GPU unmeasured.")[:200],
                 "cpu_5_usd": a5, "cpu_30_usd": a30, "gpu": c["gpu"], "source": c["source"]}
        self.conn.execute("insert into settings(profile_id, key, value) values (null, 'engine_weekly_capacity', %s) "
                          "on conflict (key) where profile_id is null do update set value=excluded.value, updated_at=now()", (Jsonb(value),))
        return value

    # ---------------------------------------------------------------- samples
    def samples(self, video, variants):
        store = self.plugins.storage
        sd = self.out / "samples"
        files = []
        if video:
            b = sd / "base.mp4"
            b.write_bytes(store.read_uri(video["storage_uri"]))
            files.append(b)
        for v in variants:
            f = sd / f"variant_{v['letter']}.mp4"
            f.write_bytes(store.read_uri(v["storage_uri"]))
            files.append(f)
        if files:
            contact_sheet(files, sd / "contact_sheet.jpg")
        self.st["samples"] = sorted(x.name for x in sd.iterdir())

    def close(self):
        self._stop.set()
        if self.a.mode == "dev" and self.schema and self.conn is not None and not self.a.keep_schema:
            try:
                self.conn.execute(f"drop schema {self.schema} cascade")
            except Exception:  # noqa: BLE001
                pass


def _dur(path: Path) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                         capture_output=True, text=True, check=True).stdout.strip()
    return float(out)


def contact_sheet(files: list[Path], out: Path) -> None:
    """Row 1: the base video at 6 moments. One row per variant: 4 moments in its new hook and 2 in the shared body."""
    import tempfile

    from PIL import Image, ImageDraw, ImageFont
    tw, th, cols = 270, 480, 6
    font = ImageFont.load_default()
    rows: list[list] = []
    with tempfile.TemporaryDirectory() as d:
        def grab(src: Path, t: float, label: str):
            p = Path(d) / f"{sum(len(r) for r in rows)}-{len(rows[-1])}.png"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(src), "-frames:v", "1", "-vf", f"scale={tw}:{th}", str(p)], check=True)
            im = Image.open(p).convert("RGB")
            ImageDraw.Draw(im).rectangle([0, th - 22, tw, th], fill=(0, 0, 0))
            ImageDraw.Draw(im).text((6, th - 18), label, fill=(255, 255, 255), font=font)
            rows[-1].append(im)
        base = files[0]
        bd = _dur(base)
        rows.append([])
        for i in range(cols):
            t = 0.4 + i * (bd - 0.8) / (cols - 1)
            grab(base, t, f"base {t:.1f}s")
        for v in files[1:]:
            rows.append([])
            for t in (0.3, 1.0, 1.8, 2.6, 6.0, min(14.0, _dur(v) - 0.5)):
                grab(v, t, f"{v.stem.replace('variant_', 'hook ')} {t:.1f}s")
    sheet = Image.new("RGB", (cols * tw, len(rows) * th), (20, 20, 20))
    for r, row in enumerate(rows):
        for c, im in enumerate(row):
            sheet.paste(im, (c * tw, r * th))
    sheet.save(out, quality=82)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["dev", "real"], required=True)
    ap.add_argument("--out", default="out")
    ap.add_argument("--status", default="m8-rehearsal.json")
    ap.add_argument("--usage", default="usage.json")
    ap.add_argument("--capacity-out", default="capacity.json")
    ap.add_argument("--redo-from", choices=sorted(REDO), default=None)
    ap.add_argument("--keep-schema", action="store_true", help="dev: keep the throwaway schema for debugging")
    ap.add_argument("--owner-decides", action="store_true", help="leave the post batch pending for the owner (no stand-in, no simulated test)")
    a = ap.parse_args(argv)
    r = Rehearsal(a)
    t0 = time.monotonic()
    video = variants = None
    try:
        r.setup()
        r.run()
    except Exception as exc:  # noqa: BLE001 - report class names and a scrubbed message only
        r.st["error_classes"].append(type(exc).__name__)
        r.st["error"] = {"class": type(exc).__name__, "message": scrub(exc),
                         "where": [f"{os.path.basename(f.filename)}:{f.lineno}" for f in traceback.extract_tb(exc.__traceback__)[-4:]]}
    try:
        if r.pid is not None:
            if r.conn is None or r.conn.closed:
                r.connect()
            video, variants = r.report()
            cap = r.capacity() if a.mode == "real" else None
            if cap:
                r.st["capacity"] = {"cpu_5_usd": cap["at_5_usd"], "cpu_30_usd": cap["at_30_usd"],
                                    "warm_container_s_per_footage_s": cap["warm_container_s_per_footage_s"],
                                    "cold_start_s": cap["cold_start_s"], "container_s_total": cap["container_s_total"], "footage_s": cap["footage_s"], "gpu": cap["gpu"]}
                r.st["capacity"]["setting_written"] = r.write_capacity(cap)["videos"]
                Path(a.capacity_out).write_text(json.dumps(cap, indent=2, sort_keys=True))
            r.samples(video, variants or [])
    except Exception as exc:  # noqa: BLE001
        r.st["error_classes"].append(type(exc).__name__)
        r.st.setdefault("report_error", {"class": type(exc).__name__, "message": scrub(exc),
                                         "where": [f"{os.path.basename(f.filename)}:{f.lineno}" for f in traceback.extract_tb(exc.__traceback__)[-4:]]})
        r.st["ok"] = False
    finally:
        usage = r.plugins.avatar.usage() if "avatar" in r.plugins._cache else []
        Path(a.usage).write_text(json.dumps({"calls": [{"gpu": u.get("gpu"), "seconds": u["seconds"], "cores": u.get("cores", 8.0),
                                                        "mem_gib": u.get("mem_gib", 24.0), "what": u["what"]} for u in usage],
                                             "note": f"m8-rehearsal {a.mode}"}, indent=2))
        r.close()
    r.st["error_classes"] = sorted(set(r.st["error_classes"]))
    r.st["wall_s"] = round(time.monotonic() - t0, 1)
    r.st["finished_at"] = now().isoformat()
    Path(a.status).write_text(json.dumps(r.st, indent=2, sort_keys=True, default=str))
    print(json.dumps({k: r.st.get(k) for k in ("ok", "mode", "counts", "checks", "error_classes", "modal", "sync_score")}, default=str, indent=1))
    return 0 if r.st["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
