#!/usr/bin/env python3
"""Make ONE real video for a brand on GitHub Actions CPU runners, with no Modal: make-video.yml runs these steps.

  python ci/make_video.py prepare --slug S --state state --nonce N [--mode script|voice|full] [--shards auto] [--s-per-s X]
  python ci/make_video.py film    --state state --shard I --out clips          (one matrix job per shard)
  python ci/make_video.py finish  --state state --clips clips --status make-video.json

prepare  loads brands/<slug>.json into the database in DATABASE_URL as a real (non-demo) profile, then runs the real
         pipeline: trends (seed list) -> hooks and scripts on Gemini with both claims checks -> the best approved
         script -> casting -> Kokoro voice (word timings) and the alternative hook reads. It stops before filming and
         writes the film plan (every body chunk and hook clip, with the storage key its clip must land under) and the
         shard split. It estimates the runner minutes from the measured speed and refuses (exit 3) when one video
         would cost more than --max-runner-minutes. --mode script stops after the scripts (cheap; read them first); --mode voice stops after the voice (one Gemini speech request, no filming).
film     renders the clips of one shard with the plan's free avatar plug-in: local_motion (head motion, blinks,
         expression; body chunks are pieces of one motion timeline of the whole voice) or local_musetalk (mouth only).
finish   stores the clips under their keys, then the pipeline continues on its own: creators.render finds every clip
         in storage and films nothing, edit.compose (captions, typographic cutaway cards, AI label, spec-test label,
         disclaimer, all quality gates), variants.make, storage (repo_samples: files pushed to the samples branch,
         media_key on the rows, no media_url). A spec-test profile is never scheduled or published. Writes the status
         JSON, the cost_ledger row (runner minutes, $0), the engine_weekly_capacity setting and a contact sheet.
Storage between jobs: HOOKYARD_STORAGE_DIR (inside --state) travels as a workflow artifact.
No secret or connection string is ever printed or written; error messages are scrubbed.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "engine"), str(ROOT), str(ROOT / "ci")]
os.environ["HOOKYARD_SANDBOX"] = "1"

SECRETISH = re.compile(r"(postgres(ql)?://\S+|ak-\w+|as-\w+|AIza[\w-]+|hf_\w+|gh[pso]_\w+)")
PREP_TYPES = ["trends.scan", "scripts.hooks", "scripts.scripts", "creators.cast", "voice.synthesize"]
FINISH_TYPES = ["creators.render", "edit.compose", "variants.make"]
N_HOOKS, MAX_SCRIPTS, VARIANTS = 12, 3, 2
SETUP_MIN_PER_FILM_JOB = 4.0          # checkout, python, torch wheels, weights from cache (measured on the runner)
PREP_MIN, FINISH_MIN = 6.0, 9.0       # the other two jobs, estimated before the first full run


def now() -> datetime:
    return datetime.now(timezone.utc)


def remake_file(name: str) -> Path:
    """ci/remakes/<name>.json, or from HOOKYARD_REMAKES_DIR (a remake of a private kit's script stays outside the repo)."""
    p = Path(os.environ.get("HOOKYARD_REMAKES_DIR") or (ROOT / "ci" / "remakes")) / f"{name}.json"
    if not p.exists():
        raise FileNotFoundError(f"no remake file {p.name} in {p.parent}")
    return p


def brand_file(slug: str) -> Path:
    """The kit file a remake needs (HOOKYARD_BRANDS_DIR if set, else ./brands; hookyard_engine.brands.brand_path)."""
    from hookyard_engine.brands import brand_path
    p = brand_path(slug)
    if not p.exists():
        raise FileNotFoundError(f"no brand kit {p.name} in {p.parent} (set HOOKYARD_BRANDS_DIR)")
    return p


def scrub(text) -> str:
    return SECRETISH.sub("[redacted]", str(text))[:400]


def env_setup(state: Path, slug: str | None = None) -> None:
    """The plug-ins this workflow runs with (set before the engine reads its settings)."""
    os.environ.setdefault("HOOKYARD_STORAGE", "repo_samples")
    os.environ.setdefault("HOOKYARD_STORAGE_DIR", str(state / "storage"))
    os.environ.setdefault("HOOKYARD_SAMPLES_DIR", str(state / "samples"))
    if slug:
        os.environ.setdefault("HOOKYARD_SAMPLES_FOLDER", f"real/{slug}")
    os.environ.setdefault("HOOKYARD_AVATAR", "auto")                 # local_motion (full renderer), else local_musetalk; no Modal here
    os.environ.setdefault("HOOKYARD_AVATAR_AUTO", "local")
    os.environ.setdefault("HOOKYARD_MOTION_RENDERER", "full")
    os.environ.setdefault("HOOKYARD_MOTION_DOWNLOAD", "1")
    os.environ.setdefault("HOOKYARD_VOICE", "gemini_tts")             # Sulafat; falls back to kokoro_directed (af_heart) and says so
    os.environ.setdefault("HOOKYARD_RENDER", "ffmpeg")
    os.environ.setdefault("HOOKYARD_TRENDS", "seed")
    os.environ.setdefault("HOOKYARD_BRAIN", "gemini")


def plugins_and_conn():
    from hookyard_engine import departments  # noqa: F401 - registers the handlers
    from hookyard_engine.config import load_settings
    from hookyard_engine.db import connect
    from hookyard_engine.registry import PluginSet
    settings = load_settings()
    return PluginSet(settings), connect(), settings


def drain(conn, plugins, pid: int, types: list[str], runs: list[dict], max_jobs: int = 60, wait_s: int = 600) -> None:
    """Run this profile's due jobs of these types until none is left (waiting out a short retry backoff)."""
    import psycopg

    from hookyard_engine.worker import run_once
    for _ in range(max_jobs):
        nxt = conn.execute("select id, type from jobs where profile_id=%s and status='queued' and type = any(%s) "
                           "and run_after <= now() order by run_after, id limit 1", (pid, types)).fetchone()
        if nxt is None:
            soon = conn.execute("select extract(epoch from (min(run_after) - now()))::float as s from jobs where profile_id=%s "
                                "and status='queued' and type = any(%s)", (pid, types)).fetchone()["s"]
            if soon is not None and 0 < soon <= wait_s:
                time.sleep(soon + 1)
                continue
            return
        t0 = time.monotonic()
        try:
            run_once(conn, plugins, types=types, profile_id=pid)
        except psycopg.OperationalError:
            runs.append({"type": nxt["type"], "job_id": nxt["id"], "status": "connection dropped"})
            raise
        job = conn.execute("select status, attempts, last_error, result from jobs where id=%s", (nxt["id"],)).fetchone()
        runs.append({"type": nxt["type"], "job_id": nxt["id"], "wall_s": round(time.monotonic() - t0, 1), "status": job["status"],
                     "attempts": job["attempts"],
                     "error_class": (job["last_error"] or "").split(":")[0] or None if job["status"] != "done" else None,
                     "error": scrub(job["last_error"]) if job["status"] != "done" and job["last_error"] else None})


def voice_report(conn, pid: int, script_id: int) -> dict:
    """What the voice stage did, from its job result: engine, model, requests, timing source, fallback."""
    row = conn.execute("select result from jobs where profile_id=%s and type='voice.synthesize' and (payload->>'script_id')::bigint=%s "
                       "order by id desc limit 1", (pid, script_id)).fetchone()
    return dict(((row or {}).get("result") or {}).get("voice") or {})


def stage_summary(runs: list[dict]) -> dict:
    out: dict[str, dict] = {}
    for r in runs:
        s = out.setdefault(r["type"], {"runs": 0, "wall_s": 0.0, "failed": 0})
        s["runs"] += 1
        s["wall_s"] = round(s["wall_s"] + float(r.get("wall_s") or 0), 1)
        s["failed"] += r.get("status") != "done"
    return out


# ------------------------------------------------------------------------------------------------ choosing the script
def rank_scripts(conn, pid: int, batch_key: str) -> list[dict]:
    """Approved scripts of the batch, best first: a hook that does more than recite an allowed claim, the writer's own
    rank of the hook, then closeness to 62 spoken words
    (the low end of the allowed 55 to 80 keeps footage, and so runner minutes, down), then no rewrite needed."""
    rows = conn.execute(
        "select s.id, s.hook_id, s.angle, s.word_count, s.rewritten, s.hook_text, s.body, s.shots, h.stages "
        "from scripts s join hooks h on h.id=s.hook_id where s.profile_id=%s and h.batch_key=%s and s.status='approved' "
        "order by s.id", (pid, batch_key)).fetchall()

    allowed = [" ".join(str(c).lower().split()) for c in (conn.execute("select allowed_claims from profiles where id=%s",
                                                                          (pid,)).fetchone()["allowed_claims"] or [])]

    def key(r):
        w = ((r["stages"] or {}).get("writer") or {})
        rank = w.get("rank") if isinstance(w.get("rank"), int) else 99
        hook = " ".join(str(r["hook_text"] or "").lower().rstrip(".!?").split())
        recites = any(hook and (hook in a or a in hook) for a in allowed)   # a hook that only recites a claim is weak
        return (recites, rank, abs((r["word_count"] or 0) - 62), bool(r["rewritten"]), r["id"])
    return sorted([dict(r) for r in rows], key=key)


def recheck(conn, pid: int, batch_key: str, brief: dict) -> dict:
    """Run the CURRENT deterministic gate again over the batch's approved hooks and scripts (no LLM call). A line the
    gate now rejects (it was tightened after the batch was written) is marked rejected with its reasons, so it is
    neither filmed nor used as a variant."""
    from psycopg.types.json import Jsonb

    from hookyard_engine.claims import check_claims
    allowed = conn.execute("select allowed_claims from profiles where id=%s", (pid,)).fetchone()["allowed_claims"] or []
    banned = brief.get("banned_categories") or []
    out = {"hooks": [], "scripts": []}
    for r in conn.execute("select id, text from hooks where profile_id=%s and batch_key=%s and status='approved'", (pid, batch_key)).fetchall():
        res = check_claims(r["text"], allowed, [], [], banned)
        if not res.ok:
            conn.execute("update hooks set status='rejected', reject_reasons=%s where id=%s",
                         (Jsonb([f"re-check: {x}" for x in res.reasons]), r["id"]))
            out["hooks"].append({"id": r["id"], "text": r["text"], "why": res.reasons})
    for r in conn.execute("select s.id, s.body from scripts s join hooks h on h.id=s.hook_id where s.profile_id=%s and h.batch_key=%s "
                          "and s.status='approved'", (pid, batch_key)).fetchall():
        res = check_claims(r["body"], allowed, [], [], banned)
        if not res.ok:
            conn.execute("update scripts set status='rejected', reject_reasons=%s where id=%s",
                         (Jsonb([f"re-check: {x}" for x in res.reasons]), r["id"]))
            out["scripts"].append({"id": r["id"], "why": res.reasons})
    return out


def hooks_report(conn, pid: int, batch_key: str) -> dict:
    rows = conn.execute("select id, text, angle, status, reject_reasons, stages from hooks where profile_id=%s and batch_key=%s "
                        "order by id", (pid, batch_key)).fetchall()
    return {"approved": [{"id": r["id"], "text": r["text"], "angle": r["angle"]} for r in rows if r["status"] == "approved"],
            "rejected": [{"id": r["id"], "text": r["text"], "angle": r["angle"], "why": [scrub(x) for x in (r["reject_reasons"] or [])][:4]}
                         for r in rows if r["status"] != "approved"]}


def scripts_report(conn, pid: int, batch_key: str) -> list[dict]:
    rows = conn.execute("select s.id, s.status, s.angle, s.word_count, s.hook_text, s.body, s.shots, s.reject_reasons, s.rewritten "
                        "from scripts s join hooks h on h.id=s.hook_id where s.profile_id=%s and h.batch_key=%s order by s.id",
                        (pid, batch_key)).fetchall()
    return [{"id": r["id"], "status": r["status"], "angle": r["angle"], "words": r["word_count"], "rewritten": r["rewritten"],
             "text": r["body"], "beats": [{"beat": x.get("beat"), "line": x.get("line"), "shot": x.get("shot")} for x in (r["shots"] or [])],
             "reject_reasons": [scrub(x) for x in (r["reject_reasons"] or [])][:5]} for r in rows]


# ------------------------------------------------------------------------------------------------ prepare
def shard_plan(clips: list[dict], s_per_s: float, max_shard_min: float, max_shards: int) -> list[list[str]]:
    """Greedy longest-first split of the clips over as few shards as keep each shard's compute under max_shard_min."""
    total_min = sum(c["duration_s"] for c in clips) * s_per_s / 60
    n = max(1, min(max_shards, len(clips), math.ceil(total_min / max_shard_min)))
    shards: list[list[str]] = [[] for _ in range(n)]
    load = [0.0] * n
    for c in sorted(clips, key=lambda c: -c["duration_s"]):
        i = load.index(min(load))
        shards[i].append(c["key"])
        load[i] += c["duration_s"]
    return shards


def estimate(clips: list[dict], shards: list[list[str]], s_per_s: float, load_s: float) -> dict:
    by = {c["key"]: c["duration_s"] for c in clips}
    per = [SETUP_MIN_PER_FILM_JOB + (load_s + s_per_s * sum(by[k] for k in sh)) / 60 for sh in shards]
    billed = [math.ceil(m) for m in per]
    return {"s_per_footage_s": s_per_s, "footage_s": round(sum(by.values()), 2), "film_jobs_min": [round(m, 1) for m in per],
            "film_min_billed": sum(billed), "prepare_min": PREP_MIN, "finish_min": FINISH_MIN,
            "total_runner_min": round(sum(billed) + PREP_MIN + FINISH_MIN, 1)}


def reopen_for_reedit(conn, pid: int, script_id: int, batch: str) -> dict:
    """Second make-video for a batch that was already filmed (reuse_clips_run): open the chain again from filming so
    only edit and variants are redone. The finished video and variant rows of this script and their edit / variants
    jobs are removed; the creators.render job goes back to queued. creators.render then finds every clip in storage
    (finish puts the earlier run's clips there under the same keys) and films nothing."""
    vids = [r["id"] for r in conn.execute("select id from videos where profile_id=%s and script_id=%s", (pid, script_id)).fetchall()]
    n_jobs = conn.execute("delete from jobs where profile_id=%s and type in ('edit.compose','variants.make') "
                          "and payload->>'batch_key'=%s", (pid, batch)).rowcount
    conn.execute("delete from videos where id = any(%s)", (vids,))            # variants go with them (on delete cascade)
    n_render = conn.execute("update jobs set status='queued', attempts=0, run_after=now(), last_error=null, result=null "
                            "where profile_id=%s and type='creators.render' and (payload->>'script_id')::bigint=%s",
                            (pid, script_id)).rowcount
    return {"videos_removed": vids, "jobs_removed": n_jobs, "render_jobs_reopened": n_render}


def film_job(conn, plugins, pid: int, script_id: int, runs: list[dict], st: dict) -> dict:
    """The queued creators.render job of this script, with its voice files present in THIS run's storage. Files do
    not survive between workflow runs (only between the jobs of one run, as the `state` artifact), so when a batch is
    resumed in a new run the voice is read again: Kokoro is deterministic and cheap, and the clip keys follow the
    audio, so nothing is filmed from audio that is not here."""
    def find():
        return conn.execute("select id, payload from jobs where profile_id=%s and type='creators.render' and status='queued' "
                            "and (payload->>'script_id')::bigint=%s order by id desc limit 1", (pid, script_id)).fetchone()
    job = find()
    if job is None:
        raise RuntimeError("voice did not hand over to filming (no creators.render job)")
    store = plugins.storage
    p = job["payload"]
    uris = [p["voice_uri"]] + [h["audio_uri"] for h in (p.get("hook_audio") or {}).values()]
    if all(store.exists(store.key_from_uri(u)) for u in uris):
        return job
    conn.execute("delete from jobs where id=%s", (job["id"],))
    conn.execute("delete from voice_tracks where profile_id=%s and script_id=%s", (pid, script_id))
    conn.execute("update jobs set status='queued', attempts=0, run_after=now(), last_error=null, result=null "
                 "where profile_id=%s and type='voice.synthesize' and (payload->>'script_id')::bigint=%s", (pid, script_id))
    st["voice_reread"] = True
    drain(conn, plugins, pid, ["voice.synthesize"], runs)
    job = find()
    if job is None:
        raise RuntimeError("voice re-read did not hand over to filming")
    return job


def cmd_prepare(a) -> int:
    from hookyard_engine import queue
    from hookyard_engine.brands import brand_path, load as load_brand, read_brand
    from hookyard_engine.brandkit import load_brief
    from hookyard_engine.departments.creators import plan_clips
    from hookyard_engine.pipeline import start_brief
    from hookyard_engine.slots import Media
    state = Path(a.state)
    (state / "plan").mkdir(parents=True, exist_ok=True)
    env_setup(state, a.slug)
    t0 = time.monotonic()
    st: dict = {"workflow": "make-video", "step": "prepare", "slug": a.slug, "nonce": a.nonce, "mode": a.mode, "ok": False,
                "started_at": now().isoformat(), "error_classes": [], "sandbox": True, "modal": "not used"}
    runs: list[dict] = []
    plugins, conn, settings = plugins_and_conn()
    try:
        path = brand_path(a.slug)        # HOOKYARD_BRANDS_DIR if set, else ./brands
        if path.exists():
            data = read_brand(path)
            with conn.transaction():
                loaded = load_brand(conn, data, is_demo=False, source=f"brands/{a.slug}.json")
        else:                            # no kit file: use the profile already in the database, if there is one
            row = conn.execute("select id from profiles where slug=%s and is_demo is false", (a.slug,)).fetchone()
            if not row:
                raise RuntimeError(f"no brand kit file {path} and no profile {a.slug!r} in the database")
            loaded = {"profile_id": row["id"], "created": False, "changed": False}
        pid = loaded["profile_id"]
        st["profile"] = {**loaded, "is_demo": False}
        brief = load_brief(conn, pid)
        first = start_brief(conn, pid, brief, n_hooks=N_HOOKS, base_videos=0, variants=VARIANTS, max_scripts=MAX_SCRIPTS,
                            salt=f"make-video:{a.nonce}")
        drain(conn, plugins, pid, PREP_TYPES[:3], runs)
        batch = conn.execute("select payload->>'batch_key' as b from jobs where id=%s", (first,)).fetchone()["b"]
        st["batch_key"] = batch
        st["recheck"] = recheck(conn, pid, batch, brief)
        st["hooks"] = hooks_report(conn, pid, batch)
        st["scripts"] = scripts_report(conn, pid, batch)
        ranked = rank_scripts(conn, pid, batch)
        st["scripts_ranked"] = [r["id"] for r in ranked]
        if not ranked:
            raise RuntimeError("no approved script: nothing to film")
        best = ranked[0]
        st["chosen"] = {"script_id": best["id"], "hook": best["hook_text"], "text": best["body"], "words": best["word_count"],
                        "angle": best["angle"]}
        if a.mode == "script":
            st["ok"] = True
            return 0
        queue.enqueue(conn, "creators.cast", {"script_id": best["id"], "batch_key": batch, "variants": VARIANTS},
                      profile_id=pid, is_demo=False, idempotency_key=f"creators.cast:{pid}:{best['id']}")
        drain(conn, plugins, pid, PREP_TYPES[3:], runs)
        if a.reuse:
            st["reedit"] = reopen_for_reedit(conn, pid, best["id"], batch)
        job = film_job(conn, plugins, pid, best["id"], runs, st)      # re-reads the voice (from the speech cache) when this run has no files
        st["voice"] = voice_report(conn, pid, best["id"])
        if settings.plugin_name("voice") == "gemini_tts" and not st["voice"].get("fallback") and st["voice"].get("timing_source") != "whisper.cpp":
            raise RuntimeError(f"Gemini word timings are not from whisper.cpp ({st['voice'].get('timing_source')}): captions need real timings")
        if a.mode == "voice":                       # stop after the voice: one speech request at most, no filming
            st["ok"] = True
            return 0
        p = job["payload"]
        store = plugins.storage
        avatar = plugins.avatar
        if hasattr(avatar, "choose_route"):        # auto: the route Creators will use (no Modal here: a free CPU route)
            avatar = avatar.choose_route(conn, 0.0, p["presenter"])
        script = conn.execute("select * from scripts where id=%s", (best["id"],)).fetchone()
        base_audio = Media(store.read_uri(p["voice_uri"]), float(p["voice_s"]), p.get("voice_mime", "audio/wav"))
        voice_wav = state / "plan" / "voice.wav"
        voice_wav.write_bytes(base_audio.data)
        shots = script["shots"] or [{"beat": "hook", "line": script["body"], "shot": ""}]
        chunks, jobs, keys, hook_audio = plan_clips(store, pid, p["presenter"], avatar.engine(), shots, p, base_audio, voice_wav)
        starts = {f"c{c.index}": c.start for c in chunks}
        clips = []
        for k, media, text in jobs:
            wav = state / "plan" / f"{k}.wav"
            wav.write_bytes(media.data)
            clips.append({"key": k, "storage_key": keys[k], "wav": wav.name, "duration_s": media.duration_s, "text": text,
                          "cached": store.exists(keys[k]), "start_s": starts.get(k)})
        todo = [c for c in clips if not c["cached"]]
        s_per_s = float(a.s_per_s)
        shards = shard_plan(todo, s_per_s, float(a.max_shard_min), int(a.max_shards)) if todo else []
        est = estimate(todo, shards, s_per_s, float(a.load_s))
        st["estimate"] = est
        st["voice"] = {**st.get("voice", {}), "duration_s": p["voice_s"], "voice_id": p.get("voice_id"), "presenter": p["presenter"],
                       "hook_reads": {k: {"text": v["text"], "duration_s": v["duration_s"]} for k, v in hook_audio.items()}}
        plan = {"profile_id": pid, "slug": a.slug, "presenter": p["presenter"], "engine": avatar.engine(), "avatar": avatar.name,
                "voice_wav": voice_wav.name, "script_id": best["id"],
                "render_job_id": job["id"], "clips": clips, "shards": shards, "estimate": est, "nonce": a.nonce}
        (state / "plan" / "plan.json").write_text(json.dumps(plan, indent=2))
        Path(a.matrix_out).write_text(json.dumps({"shard": list(range(len(shards)))}) if shards else '{"shard": []}')
        if est["total_runner_min"] > float(a.max_runner_minutes):
            st["refused"] = (f"estimated {est['total_runner_min']} runner-minutes for this video is over the "
                             f"{a.max_runner_minutes} limit: not filming")
            Path(a.matrix_out).write_text('{"shard": []}')
            return 3
        st["ok"] = True
        return 0
    except Exception as exc:  # noqa: BLE001
        st["error_classes"].append(type(exc).__name__)
        st["error"] = {"class": type(exc).__name__, "message": scrub(exc),
                       "where": [f"{os.path.basename(f.filename)}:{f.lineno}" for f in traceback.extract_tb(exc.__traceback__)[-4:]]}
        return 1
    finally:
        brain = plugins._cache.get("brain")
        st["llm"] = {"plugin": settings.plugin_name("brain"), "calls": getattr(brain, "calls", 0), "retries": getattr(brain, "retries", 0),
                     "model": settings.gemini_model}
        st["stages"] = stage_summary(runs)
        st["job_runs"] = runs
        st["wall_s"] = round(time.monotonic() - t0, 1)
        (state / "plan").mkdir(parents=True, exist_ok=True)
        (state / "plan" / "prepare.json").write_text(json.dumps(st, indent=2, default=str))
        print(json.dumps({k: st.get(k) for k in ("ok", "chosen", "estimate", "refused", "error", "llm")}, indent=1, default=str))


# ------------------------------------------------------------------------------------------------ film (one shard)
def cmd_film(a) -> int:
    state = Path(a.state)
    env_setup(state)
    plan = json.loads((state / "plan" / "plan.json").read_text())
    keys = plan["shards"][int(a.shard)]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    from hookyard_engine.config import load_settings
    from hookyard_engine.registry import get_plugin
    av = get_plugin("avatar", plan.get("avatar") or "local_musetalk", settings=load_settings())
    if av.engine() != plan["engine"]:
        raise SystemExit(f"engine mismatch: plan was made for {plan['engine']}, this job runs {av.engine()}")
    rec = {"shard": int(a.shard), "clips": [], "nproc": os.cpu_count(), "avatar": av.name}
    t0 = time.monotonic()
    by = {c["key"]: c for c in plan["clips"]}
    timeline = av.name == "local_motion" and plan.get("voice_wav")
    for k in keys:
        c = by[k]
        extra = {}
        if timeline and c.get("start_s") is not None:      # body chunk: a piece of the whole voice track's motion
            extra = {"voice_wav": str(state / "plan" / plan["voice_wav"]), "start_s": float(c["start_s"])}
        r = av.render_file(plan["presenter"], str(state / "plan" / c["wav"]), str(out / f"{k}.mp4"), **extra)
        rec["clips"].append({"key": k, "footage_s": r["duration_s"], "frames": r["frames"], "timings": r["timings"],
                             "s_per_footage_s": r["s_per_footage_s"]})
        print(json.dumps(rec["clips"][-1]), flush=True)
    rec["compute_s"] = round(time.monotonic() - t0, 1)
    rec["footage_s"] = round(sum(c["footage_s"] for c in rec["clips"]), 3)
    rec["load_s"] = av._mt.load_s if av._mt else None
    (out / f"shard{a.shard}.json").write_text(json.dumps(rec, indent=2))
    return 0


# ------------------------------------------------------------------------------------------------ finish
def cmd_finish(a) -> int:
    state = Path(a.state)
    plan = json.loads((state / "plan" / "plan.json").read_text())
    env_setup(state, plan["slug"])
    prep = json.loads((state / "plan" / "prepare.json").read_text())
    st = {**prep, "step": "finish", "ok": False, "error_classes": list(prep.get("error_classes", []))}
    runs = list(prep.get("job_runs", []))
    t0 = time.monotonic()
    plugins, conn, settings = plugins_and_conn()
    pid = plan["profile_id"]
    try:
        store = plugins.storage
        shard_recs = [json.loads(p.read_text()) for p in sorted(Path(a.clips).glob("**/shard*.json"))]
        placed = 0
        for c in plan["clips"]:
            if store.exists(c["storage_key"]):
                continue
            f = next(iter(Path(a.clips).glob(f"**/{c['key']}.mp4")), None)
            if f is None:
                raise RuntimeError(f"clip {c['key']} was not filmed (missing from the film jobs' artifacts)")
            got = _dur(f)
            if abs(got - float(c["duration_s"])) > 0.12:     # a clip filmed from other audio never goes in
                raise RuntimeError(f"clip {c['key']} is {got:.2f}s but its audio is {c['duration_s']:.2f}s")
            store.put(c["storage_key"], f.read_bytes())
            placed += 1
        st["clips_placed"] = placed
        drain(conn, plugins, pid, FINISH_TYPES, runs)
        report(conn, plugins, settings, plan, st, shard_recs, a)
    except Exception as exc:  # noqa: BLE001
        st["error_classes"].append(type(exc).__name__)
        st["error"] = {"class": type(exc).__name__, "message": scrub(exc),
                       "where": [f"{os.path.basename(f.filename)}:{f.lineno}" for f in traceback.extract_tb(exc.__traceback__)[-4:]]}
    finally:
        st["stages"] = stage_summary(runs)
        st["job_runs"] = runs
        st["finish_wall_s"] = round(time.monotonic() - t0, 1)
        st["error_classes"] = sorted(set(st["error_classes"]) | {r["error_class"] for r in runs if r.get("error_class")})
        st["finished_at"] = now().isoformat()
        Path(a.status).write_text(json.dumps(st, indent=2, sort_keys=True, default=str))
        print(json.dumps({k: st.get(k) for k in ("ok", "error", "error_classes", "media", "gates_ok")}, indent=1, default=str))
    return 0 if st["ok"] else 1


def job_minutes(a) -> dict:
    """Runner minutes per job, from the timing files the workflow writes (start/end epoch seconds per job)."""
    out = {}
    for p in sorted(Path(a.timings).glob("*.json")) if a.timings else []:
        t = json.loads(p.read_text())
        wall = max(0.0, float(t.get("end") or time.time()) - float(t["start"]))
        out[t["job"]] = {"wall_min": round(wall / 60, 2), "billed_min": math.ceil(wall / 60)}
    return out


def report(conn, plugins, settings, plan: dict, st: dict, shard_recs: list[dict], a) -> None:
    from hookyard_engine.departments.creators import runner_minutes_note
    pid = plan["profile_id"]
    video = conn.execute("select * from videos where profile_id=%s and script_id=%s order by id desc limit 1",
                         (pid, plan["script_id"])).fetchone()
    variants = conn.execute("select * from variants where video_id=%s order by letter", (video["id"],)).fetchall() if video else []
    render = conn.execute("select result from jobs where id=%s", (plan["render_job_id"],)).fetchone()
    rres = (render or {}).get("result") or {}
    footage = sum(r["footage_s"] for r in shard_recs)
    compute = sum(r["compute_s"] for r in shard_recs)
    load = [r.get("load_s") or 0 for r in shard_recs]
    st["presenter"] = {"route": f"{plan.get('avatar') or 'local_musetalk'} (GitHub Actions CPU, no Modal)", "engine": plan["engine"],
                       "presenter": plan["presenter"],
                       "clips": len(plan["clips"]), "shards": len(shard_recs), "footage_filmed_s": round(footage, 2),
                       "compute_s": round(compute, 1), "model_load_s": load,
                       "compute_s_per_footage_s": round((compute - sum(load)) / footage, 1) if footage else None,
                       "compute_s_per_footage_s_incl_load": round(compute / footage, 1) if footage else None,
                       "per_clip": [c for r in shard_recs for c in r["clips"]], "nproc": [r.get("nproc") for r in shard_recs]}
    st["sync_score"] = rres.get("sync")
    st["face"] = rres.get("face")
    minutes = job_minutes(a)
    st["runner_minutes"] = {"jobs": minutes, "total_billed": sum(m["billed_min"] for m in minutes.values()),
                            "film_billed": sum(m["billed_min"] for k, m in minutes.items() if k.startswith("film")),
                            "note": "finish job measured up to the report step; billing rounds each job up to the minute"}
    film_min = st["runner_minutes"]["film_billed"] or round(compute / 60, 1)
    st["cost_ledger_row"] = runner_minutes_note(film_min, f"{len(shard_recs)} film jobs, {plan['engine']}", footage)
    if st.get("reedit"):          # the clips came from an earlier run, whose finish already booked the film minutes
        st["cost_ledger_row"] += " (booked by the filming run; this re-edit run adds no filming)"
    else:
        conn.execute("insert into cost_ledger(profile_id, slot, plugin, amount_usd, note, is_demo) values (%s,'avatar',%s,0,%s,false)",
                     (pid, plan.get("avatar") or "local_musetalk", st["cost_ledger_row"] + f"; whole video {st['runner_minutes']['total_billed']} runner-minutes incl. prepare and finish"))
    if video:
        meta, g = video["meta"] or {}, video["gates"] or {}
        st["base_video"] = {"id": video["id"], "state": video["state"], "duration_s": float(video["duration_s"] or 0),
                            "gates_ok": video["gates_ok"], "failed_gates": g.get("failed", []),
                            "gates": {k: (v.get("ok") if isinstance(v, dict) else v) for k, v in (g.get("gates") or {}).items()},
                            "measured": g.get("measured"), "wer": meta.get("wer"), "cards": meta.get("broll"),
                            "notices": meta.get("notices"), "attempts": [x.get("failed") for x in meta.get("attempts", [])],
                            "media_key": meta.get("media_key"), "media_url": meta.get("media_url"), "spec_test": meta.get("spec_test"),
                            "edit_timings": (meta.get("timings") or {}).get("steps")}
    st["variants"] = [{"letter": v["letter"], "state": v["state"], "gates_ok": v["gates_ok"], "hook_id": v["hook_id"],
                       "media_key": (v["meta"] or {}).get("media_key"), "duration_s": (v["meta"] or {}).get("duration_s"),
                       "join_ok": ((v["meta"] or {}).get("join") or {}).get("ok"), "failed_gates": (v["gates"] or {}).get("failed"),
                       "error": scrub(v["error"]) if v["error"] else None} for v in variants]
    hook_text = {h["id"]: h["text"] for h in conn.execute("select id, text from hooks where id = any(%s)",
                                                           ([v["hook_id"] for v in variants],)).fetchall()}
    for v in st["variants"]:
        v["hook"] = hook_text.get(v["hook_id"])
    st["media"] = {"base": st.get("base_video", {}).get("media_key"), "variants": [v["media_key"] for v in st["variants"]],
                   "media_url_set": any(bool((x or {}).get("media_url")) for x in [video["meta"] if video else {}] + [v["meta"] for v in variants])}
    rows = {}
    for t in ("brand_kits", "trends", "hooks", "scripts", "avatars", "voice_tracks", "videos", "variants", "posts", "ad_tests",
              "approvals", "agent_log", "cost_ledger", "jobs", "settings"):
        rows[t] = conn.execute(f"select count(*)::int as n from {t} where profile_id=%s", (pid,)).fetchone()["n"]
    st["rows_written"] = rows
    st["spec_test_flags"] = {
        "profile_setting": conn.execute("select value from settings where profile_id=%s and key='spec_test'", (pid,)).fetchone(),
        "video_meta": bool(video and (video["meta"] or {}).get("spec_test")),
        "posts": rows["posts"], "ad_tests": rows["ad_tests"],
        "publishing_jobs": conn.execute("select count(*)::int n from jobs where profile_id=%s and type like 'publishing.%%'", (pid,)).fetchone()["n"]}
    st["capacity"] = write_capacity(conn, st)
    st["gates_ok"] = bool(video and video["gates_ok"]) and all(v["gates_ok"] for v in variants)
    st["samples"] = samples(state_dir=Path(a.state), plan=plan, video=video, variants=variants, store=plugins.storage)
    st["ok"] = bool(video and video["gates_ok"] and st["spec_test_flags"]["posts"] == 0 and st["spec_test_flags"]["publishing_jobs"] == 0
                    and not st["media"]["media_url_set"])


def write_capacity(conn, st: dict) -> dict:
    """engine_weekly_capacity for the free CPU route, from this video's measured runner minutes. Assumption: of the
    2,000 free minutes a month (private repo), 1,000 are left for making videos after the schedules and CI."""
    from psycopg.types.json import Jsonb
    rm = st["runner_minutes"]["total_billed"] or 1
    free_for_videos = float(os.environ.get("HOOKYARD_FREE_MINUTES_FOR_VIDEOS") or 1000)
    per_week_minutes = free_for_videos * 7 / 30.4
    sets = per_week_minutes / rm                                # one set = 1 base video + its variants (as made here)
    finished_per_set = 1 + sum(1 for v in st.get("variants", []) if v.get("gates_ok"))
    value = {"videos": int(sets * finished_per_set), "base_videos_per_week": round(sets, 1), "measured_at": now().isoformat(),
             "route": f"{st['presenter']['route']}",
             "runner_minutes_per_base_video": rm, "finished_per_base_video": finished_per_set,
             "compute_s_per_footage_s": st["presenter"]["compute_s_per_footage_s"],
             "assumption": f"{free_for_videos:.0f} of the 2,000 free private-repo minutes a month go to videos",
             "note": (f"CPU route: about {sets:.1f} base videos ({int(sets * finished_per_set)} finished) a week on "
                      f"{free_for_videos:.0f} free runner-minutes a month; a public repo has no minute limit")[:200]}
    conn.execute("insert into settings(profile_id, key, value) values (null, 'engine_weekly_capacity', %s) "
                 "on conflict (key) where profile_id is null do update set value=excluded.value, updated_at=now()", (Jsonb(value),))
    return value


def _dur(path: Path) -> float:
    return float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                                capture_output=True, text=True, check=True).stdout.strip())


def samples(state_dir: Path, plan: dict, video, variants, store) -> dict:
    """The finished files are already in HOOKYARD_SAMPLES_DIR (repo_samples copies them on put); add a contact sheet:
    the base video at 10 moments across its whole length, each variant at 4 moments in its hook and 2 in the body."""
    folder = Path(os.environ["HOOKYARD_SAMPLES_DIR"]) / os.environ["HOOKYARD_SAMPLES_FOLDER"]
    folder.mkdir(parents=True, exist_ok=True)
    files = sorted(folder.glob("*.mp4"))
    base = [f for f in files if f.name.startswith("video-")]
    vars_ = [f for f in files if f.name.startswith("variant-")]
    if base:
        contact_sheet(base[0], vars_, folder / "contact_sheet.jpg")
    try:     # per video: 12 frames across it and 6 consecutive face crops (for looking at softness, teeth, joins)
        from presenter_metrics import contact_sheets
        for f in files:
            contact_sheets(str(f), str(folder / f.stem), run_at_s=min(_dur(f) / 2, 10.0))
    except Exception as exc:  # noqa: BLE001 - review media only
        print("per-video sheets skipped:", type(exc).__name__, scrub(exc))
    return {"folder": os.environ["HOOKYARD_SAMPLES_FOLDER"], "files": {f.name: f.stat().st_size for f in sorted(folder.iterdir())}}


def contact_sheet(base: Path, variants: list[Path], out: Path) -> None:
    import tempfile

    from PIL import Image, ImageDraw, ImageFont
    tw, th, cols = 270, 480, 5
    font = ImageFont.load_default()
    rows: list[list] = []
    with tempfile.TemporaryDirectory() as d:
        def grab(src: Path, t: float, label: str):
            p = Path(d) / f"{len(rows)}-{len(rows[-1])}.png"
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{t:.2f}", "-i", str(src), "-frames:v", "1", "-vf",
                            f"scale={tw}:{th}", str(p)], check=True)
            im = Image.open(p).convert("RGB")
            ImageDraw.Draw(im).rectangle([0, th - 22, tw, th], fill=(0, 0, 0))
            ImageDraw.Draw(im).text((6, th - 18), label, fill=(255, 255, 255), font=font)
            rows[-1].append(im)
        bd = _dur(base)
        for r in range(2):
            rows.append([])
            for i in range(cols):
                t = 0.3 + (r * cols + i) * (bd - 0.6) / (2 * cols - 1)
                grab(base, t, f"base {t:.1f}s")
        for v in variants:
            rows.append([])
            vd = _dur(v)
            for t in (0.3, 1.0, 1.8, 2.6, min(vd - 0.5, 12.0)):
                grab(v, t, f"{v.stem} {t:.1f}s")
    sheet = Image.new("RGB", (cols * tw, len(rows) * th), (20, 20, 20))
    for r, row in enumerate(rows):
        for c, im in enumerate(row):
            sheet.paste(im, (c * tw, r * th))
    sheet.save(out, quality=82)


# ------------------------------------------------------------------------------------------------ remake (no database)
def cmd_remake_prepare(a) -> int:
    """Re-make an already approved script with another presenter engine, WITHOUT the database: the script comes from
    ci/remakes/<name>.json (or HOOKYARD_REMAKES_DIR), the brand rules from the kit file (HOOKYARD_BRANDS_DIR or ./brands),
    the script re-checked by the deterministic claims gate, the voice is read
    again by Kokoro with the same voice and the same text (Kokoro is deterministic; the length is checked against the
    original read), and the body is cut into the same beat chunks. Writes the same plan.json as `prepare`, so `film`
    runs unchanged. Nothing is written to any database; nothing is scheduled or published."""
    from hookyard_engine.brands import kit_extra, read_brand
    from hookyard_engine.departments.voice import speakable, spoken_text
    from hookyard_engine.media import audio as audio_mod, footage as fm
    from hookyard_engine.registry import get_plugin
    from hookyard_engine.config import load_settings
    state = Path(a.state)
    (state / "plan").mkdir(parents=True, exist_ok=True)
    rm = json.loads(remake_file(a.remake).read_text())
    env_setup(state, rm["slug"])
    t0 = time.monotonic()
    st: dict = {"workflow": "make-video", "step": "remake-prepare", "mode": "remake", "remake": a.remake, "slug": rm["slug"],
                "ok": False, "database": "not used", "modal": "not used", "sandbox": True, "started_at": now().isoformat(),
                "error_classes": [], "script_id": rm["script_id"], "presenter": rm["presenter"]}
    try:
        data = read_brand(brand_file(rm["slug"]))
        extra = kit_extra(data)
        if not extra.get("spec_test"):
            raise RuntimeError("remake mode is for spec-test kits only (never published, no database rows)")
        from hookyard_engine.claims import check_claims
        chk = check_claims(rm["body"], [str(c) for c in data["allowed_claims"]], [], [], extra.get("banned_categories") or [])
        st["claims_check"] = {"ok": chk.ok, "reasons": list(chk.reasons)}
        if not chk.ok:                               # the same deterministic gate every script passes
            raise RuntimeError(f"the remake script fails the claims gate: {chk.reasons}")
        text = speakable(spoken_text({"shots": rm["shots"], "body": rm["body"]}), data["product"]["name"],
                         extra.get("pronunciations") or {})
        voice = get_plugin("voice", "kokoro", settings=load_settings())
        t = time.monotonic()
        audio = voice.synthesize(text, rm["voice_id"])
        st["voice"] = {"voice_id": rm["voice_id"], "duration_s": audio.duration_s, "original_s": rm.get("voice_duration_s"),
                       "synth_s": round(time.monotonic() - t, 1), "text": text}
        if rm.get("voice_duration_s") and abs(audio.duration_s - float(rm["voice_duration_s"])) > 0.05:
            raise RuntimeError(f"the voice read is {audio.duration_s:.3f}s, the original was {rm['voice_duration_s']}s: "
                               "not the same voice track")
        voice_wav = state / "plan" / "voice.wav"
        voice_wav.write_bytes(audio.data)
        chunks = fm.plan_chunks(rm["shots"], audio.meta.get("words") or [], audio.duration_s, audio_mod.detect_silences(voice_wav))
        os.environ["HOOKYARD_AVATAR"] = a.avatar
        av = get_plugin("avatar", a.avatar, settings=load_settings())
        clips = []
        for c in chunks:
            k = f"c{c.index}"
            wav = state / "plan" / f"{k}.wav"
            wav.write_bytes(fm.slice_wav(audio.data, c.start, c.end))
            clips.append({"key": k, "storage_key": f"remake/{k}.mp4", "wav": wav.name, "duration_s": round(c.end - c.start, 3),
                          "text": " ".join(c.beats), "cached": False, "start_s": c.start, "end_s": c.end})
        s_per_s = float(a.s_per_s)
        shards = shard_plan(clips, s_per_s, float(a.max_shard_min), int(a.max_shards))
        est = estimate(clips, shards, s_per_s, float(a.load_s))
        st["estimate"] = est
        plan = {"profile_id": None, "slug": rm["slug"], "presenter": rm["presenter"], "engine": av.engine(), "avatar": av.name,
                "voice_wav": voice_wav.name, "script_id": rm["script_id"], "clips": clips, "shards": shards, "estimate": est,
                "remake": a.remake, "shots": rm["shots"], "words": audio.meta.get("words") or [], "out_file": rm["out_file"]}
        (state / "plan" / "plan.json").write_text(json.dumps(plan, indent=2))
        Path(a.matrix_out).write_text(json.dumps({"shard": list(range(len(shards)))}))
        if est["total_runner_min"] > float(a.max_runner_minutes):
            st["refused"] = f"estimated {est['total_runner_min']} runner-minutes is over the {a.max_runner_minutes} limit"
            Path(a.matrix_out).write_text('{"shard": []}')
            return 3
        st["ok"] = True
        return 0
    except Exception as exc:  # noqa: BLE001
        st["error_classes"].append(type(exc).__name__)
        st["error"] = {"class": type(exc).__name__, "message": scrub(exc),
                       "where": [f"{os.path.basename(f.filename)}:{f.lineno}" for f in traceback.extract_tb(exc.__traceback__)[-4:]]}
        return 1
    finally:
        st["wall_s"] = round(time.monotonic() - t0, 1)
        (state / "plan" / "prepare.json").write_text(json.dumps(st, indent=2, default=str))
        print(json.dumps({k: st.get(k) for k in ("ok", "voice", "estimate", "refused", "error")}, indent=1, default=str))


def cmd_remake_finish(a) -> int:
    """Join the filmed chunks over the voice track, then the real edit stage (edit_video: captions, cards, AI label,
    spec-test label, disclaimer, every quality gate, one retry) without the database; the finished file goes to
    real/<slug>/<out_file> on the samples branch next to the original (which is kept)."""
    import shutil

    from hookyard_engine.brands import kit_extra, read_brand
    from hookyard_engine.departments.creators import face_box
    from hookyard_engine.departments.edit import EditInputs, LabelOpts, edit_video, framing_for, spec_notices, vocab_hint
    from hookyard_engine.media import footage as fm, safe
    from hookyard_engine.media.cards import cards_from_kit
    state = Path(a.state)
    plan = json.loads((state / "plan" / "plan.json").read_text())
    prep = json.loads((state / "plan" / "prepare.json").read_text())
    env_setup(state, plan["slug"])
    st = {**prep, "step": "remake-finish", "ok": False, "error_classes": list(prep.get("error_classes", []))}
    t0 = time.monotonic()
    work = state / "remake"
    work.mkdir(parents=True, exist_ok=True)
    try:
        shard_recs = [json.loads(p.read_text()) for p in sorted(Path(a.clips).glob("**/shard*.json"))]
        files = []
        for c in plan["clips"]:
            f = next(iter(Path(a.clips).glob(f"**/{c['key']}.mp4")), None)
            if f is None:
                raise RuntimeError(f"clip {c['key']} was not filmed (missing from the film jobs' artifacts)")
            got = _dur(f)
            if abs(got - float(c["duration_s"])) > 0.12:
                raise RuntimeError(f"clip {c['key']} is {got:.2f}s but its audio is {c['duration_s']:.2f}s")
            files.append(f)
        voice = state / "plan" / plan["voice_wav"]
        footage = work / "footage.mp4"
        dur = fm.join_clips(files, voice, footage, comment="ai_generated_presenter=true")
        st["footage_s"] = round(dur, 3)
        face = face_box(footage)
        st["face"] = face
        try:
            sys.path.insert(0, str(ROOT / "ci"))
            from m3_sync_score import score_video
            st["sync_score"] = score_video(str(footage))
        except Exception as exc:  # noqa: BLE001 - measurement only
            st["sync_score"] = {"error": type(exc).__name__}
        data = read_brand(brand_file(plan["slug"]))
        extra = kit_extra(data)
        product = data["product"]["name"]
        broll = []
        if extra.get("cutaway_cards"):
            broll = cards_from_kit(extra["cutaway_cards"], [str(x) for x in data["allowed_claims"]], work / "cards", product)
        inp = EditInputs(str(footage), str(voice), plan["shots"], broll=broll, music=extra.get("music"),
                         vocab=vocab_hint(product, extra.get("caption_hint")),
                         label=LabelOpts(safe.resolve_ai_label(None, plan["avatar"]), safe.label_position(None, extra.get("label_position"))),
                         music_seed=int(plan["script_id"]), framing=framing_for(face), notices=spec_notices(extra))
        base = edit_video(inp, work / "edit")
        g = base.gates
        st["base_video"] = {"duration_s": base.duration_s, "gates_ok": g["ok"], "failed_gates": g.get("failed", []),
                            "gates": {k: (v.get("ok") if isinstance(v, dict) else v) for k, v in (g.get("gates") or {}).items()},
                            "measured": g.get("measured"), "wer": base.wer, "cards": base.broll, "notices": base.notices,
                            "attempts": [x.get("failed") for x in base.attempts], "framing": base.framing,
                            "edit_timings": (base.timings or {}).get("steps") if isinstance(base.timings, dict) else None,
                            "spec_test": True}
        folder = Path(os.environ["HOOKYARD_SAMPLES_DIR"]) / os.environ["HOOKYARD_SAMPLES_FOLDER"]
        folder.mkdir(parents=True, exist_ok=True)
        out = folder / plan["out_file"]
        shutil.copyfile(base.path, out)
        if out.stat().st_size > 8_000_000:
            raise RuntimeError(f"{out.name} is {out.stat().st_size} bytes (over the 8 MB samples limit)")
        contact_sheet(out, [], folder / (Path(plan["out_file"]).stem + "-contact.jpg"))
        footage_s = sum(r["footage_s"] for r in shard_recs)
        compute = sum(r["compute_s"] for r in shard_recs)
        load = [r.get("load_s") or 0 for r in shard_recs]
        st["presenter"] = {"route": f"{plan['avatar']} (GitHub Actions CPU, no Modal)", "engine": plan["engine"],
                           "presenter": plan["presenter"], "clips": len(plan["clips"]), "shards": len(shard_recs),
                           "footage_filmed_s": round(footage_s, 2), "compute_s": round(compute, 1), "model_load_s": load,
                           "compute_s_per_footage_s": round(compute / footage_s, 1) if footage_s else None,
                           "per_clip": [c for r in shard_recs for c in r["clips"]], "nproc": [r.get("nproc") for r in shard_recs]}
        minutes = job_minutes(a)
        st["runner_minutes"] = {"jobs": minutes, "total_billed": sum(m["billed_min"] for m in minutes.values()),
                                "film_billed": sum(m["billed_min"] for k, m in minutes.items() if k.startswith("film")),
                                "note": "finish job measured up to the report step; billing rounds each job up to the minute"}
        st["samples"] = {"folder": os.environ["HOOKYARD_SAMPLES_FOLDER"],
                         "files": {f.name: f.stat().st_size for f in sorted(folder.iterdir())}}
        st["gates_ok"] = bool(g["ok"])
        st["ok"] = bool(g["ok"])
    except Exception as exc:  # noqa: BLE001
        st["error_classes"].append(type(exc).__name__)
        st["error"] = {"class": type(exc).__name__, "message": scrub(exc),
                       "where": [f"{os.path.basename(f.filename)}:{f.lineno}" for f in traceback.extract_tb(exc.__traceback__)[-4:]]}
    finally:
        st["finish_wall_s"] = round(time.monotonic() - t0, 1)
        st["finished_at"] = now().isoformat()
        Path(a.status).write_text(json.dumps(st, indent=2, sort_keys=True, default=str))
        print(json.dumps({k: st.get(k) for k in ("ok", "error", "base_video", "presenter")}, indent=1, default=str)[:3000])
    return 0 if st["ok"] else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--slug", required=True)
    p.add_argument("--state", default="state")
    p.add_argument("--nonce", default="1")
    p.add_argument("--mode", choices=["script", "voice", "full"], default="full")
    p.add_argument("--s-per-s", default=os.environ.get("HOOKYARD_LOCAL_S_PER_S") or "60")
    p.add_argument("--load-s", default=os.environ.get("HOOKYARD_LOCAL_LOAD_S") or "40")
    p.add_argument("--max-shard-min", default="30")
    p.add_argument("--max-shards", default="8")
    p.add_argument("--max-runner-minutes", default="350")
    p.add_argument("--matrix-out", default="matrix.json")
    p.add_argument("--reuse", default="", help="run id whose film jobs' clips are reused: redo edit and variants only")
    f = sub.add_parser("film")
    f.add_argument("--state", default="state")
    f.add_argument("--shard", required=True)
    f.add_argument("--out", default="clips")
    z = sub.add_parser("finish")
    z.add_argument("--state", default="state")
    z.add_argument("--clips", default="clips")
    z.add_argument("--status", default="make-video.json")
    z.add_argument("--timings", default="timings")
    r = sub.add_parser("remake-prepare")
    r.add_argument("--remake", required=True, help="ci/remakes/<name>.json")
    r.add_argument("--avatar", default="local_motion")
    r.add_argument("--state", default="state")
    r.add_argument("--s-per-s", default=os.environ.get("HOOKYARD_LOCAL_S_PER_S") or "110")
    r.add_argument("--load-s", default=os.environ.get("HOOKYARD_LOCAL_LOAD_S") or "30")
    r.add_argument("--max-shard-min", default="25")
    r.add_argument("--max-shards", default="6")
    r.add_argument("--max-runner-minutes", default="150")
    r.add_argument("--matrix-out", default="matrix.json")
    rf = sub.add_parser("remake-finish")
    rf.add_argument("--state", default="state")
    rf.add_argument("--clips", default="clips")
    rf.add_argument("--status", default="make-video-remake.json")
    rf.add_argument("--timings", default="timings")
    a = ap.parse_args(argv)
    if not re.match(r"^[a-z0-9][a-z0-9-]{1,62}$", getattr(a, "slug", "x-x") or ""):
        raise SystemExit("bad slug")
    if not re.match(r"^[a-z0-9][a-z0-9-]{1,62}$", getattr(a, "remake", "x-x") or ""):
        raise SystemExit("bad remake name")
    return {"prepare": cmd_prepare, "film": cmd_film, "finish": cmd_finish, "remake-prepare": cmd_remake_prepare,
            "remake-finish": cmd_remake_finish}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
