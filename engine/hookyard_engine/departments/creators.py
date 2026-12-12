"""AI Creators: cast a synthetic presenter (and with it a voice), then film the presenter from the voice track.

creators.cast    Avatar caster picks the face (the one you picked on the Map, else the first of the gallery); the voice
                 caster maps that face to a fixed voice. -> voice.synthesize
creators.render  (long-running: remote lip-sync calls run outside the job's transaction)
                 Set dresser and the avatar plug-in film the body of the script in chunks cut between beats, plus one
                 short clip per alternative hook, all from the voice files Voice made. Finished clips are kept in storage
                 under a key made from (presenter, engine, audio), so a retry never pays for a clip twice. The estimate is
                 checked against HOOKYARD_MODAL_MAX_USD before anything is sent. Lip sync check: lengths, the AI flag,
                 and the plug-in's sync score when it has one. -> edit.compose
Faces are synthetic; container time becomes cost_ledger rows (slot "avatar") written even if the stage then fails.
"""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path

from .. import budgets
from ..agents import handler
from ..slots import Media

DEFAULT_MAX_USD = 0.90


class OverBudget(RuntimeError):
    """The estimate for this stage is above HOOKYARD_MODAL_MAX_USD: nothing was sent."""


def route_avatar(ctx, presenter: str | None = None):
    """HOOKYARD_AVATAR=auto: Modal when configured and within this month's Modal budget, else the free CPU route on the
    runner (plugins/avatar/auto.py). Any other plug-in is used as it is."""
    avatar = ctx.plugins.avatar
    if hasattr(avatar, "choose_route"):
        route = avatar.choose_route(ctx.conn, ctx.plugins.settings.cost_cap_usd, presenter)
        ctx.log("Set dresser", f"presenter route: {avatar.route_name} ({avatar.route_reason})")
        return route
    return avatar


@handler("creators.cast", "creators")
def cast(ctx, payload):
    faces = route_avatar(ctx).list_avatars()
    for f in faces:
        ctx.conn.execute(
            "insert into avatars(profile_id, external_id, name, meta, is_demo) values (%s,%s,%s,%s::jsonb,%s) "
            "on conflict (profile_id, external_id) do nothing",
            (ctx.profile_id, f["id"], f["name"], json.dumps({"voice_group": f.get("voice_group")}), ctx.is_demo))
    pick = ctx.conn.execute(
        "select * from avatars where profile_id=%s order by picked_by_user desc, id limit 1", (ctx.profile_id,)).fetchone()
    voice = ctx.plugins.voice.cast_voice(pick["external_id"], (pick["meta"] or {}).get("voice_group"))
    ctx.log("Avatar caster", f"presenter {pick['name']} cast ({'picked by you' if pick['picked_by_user'] else 'default'}), "
                             f"voice {voice['name']}")
    ctx.next_job("voice.synthesize", {"script_id": payload["script_id"], "batch_key": payload["batch_key"],
                                      "avatar_id": pick["id"], "presenter": pick["external_id"], "voice_id": voice["id"],
                                      "ai_generated_presenter": True, "variants": payload.get("variants", 20)},
                 str(payload["script_id"]))
    return {"avatar_id": pick["id"], "presenter": pick["external_id"], "voice_id": voice["id"]}


def _max_usd() -> float:
    try:
        return float(os.environ.get("HOOKYARD_MODAL_MAX_USD") or DEFAULT_MAX_USD)
    except ValueError:
        return DEFAULT_MAX_USD


def _cache_key(profile_id: int, presenter: str, engine: str, audio: bytes) -> str:
    h = hashlib.sha256(b"|".join([presenter.encode(), engine.encode(), audio])).hexdigest()[:24]
    return f"profiles/{profile_id}/footage/clips/{h}.mp4"


def _book_usage(ctx, avatar, start: int) -> list[dict]:
    used = avatar.usage()[start:]
    for u in used:
        if "runner_minutes" in u:          # free CPU route: no money, the runner minutes go in the note
            ctx.record_cost("avatar", avatar.name, 0.0, runner_minutes_note(u["runner_minutes"], u["what"], u.get("footage_s")))
            continue
        kind = u.get("gpu") or "CPU"
        ctx.record_cost("avatar", avatar.name, u["usd"],
                        f"Modal {kind} container-seconds {u['seconds']:.0f} ({u['what']}"
                        + (f", {u['footage_s']:.1f}s footage" if u.get("footage_s") else "") + ")")
    return used


def runner_minutes_note(minutes: float, what: str, footage_s: float | None = None) -> str:
    """cost_ledger note for the free CPU route: amount 0, the GitHub Actions minutes it used (machine readable prefix)."""
    return (f"runner_minutes={minutes:.1f}; GitHub Actions CPU runner-minutes, $0 on the free plan ({what}"
            + (f", {footage_s:.1f}s footage" if footage_s else "") + ")")


@handler("creators.render", "creators", long_running=True)
def render(ctx, payload):
    conn, store = ctx.conn, ctx.plugins.storage
    avatar = route_avatar(ctx, payload.get("presenter"))
    script = conn.execute("select * from scripts where id=%s", (payload["script_id"],)).fetchone()
    presenter = payload["presenter"]
    base_audio = Media(store.read_uri(payload["voice_uri"]), float(payload["voice_s"]), payload.get("voice_mime", "audio/wav"))

    if not avatar.renders_mp4 or base_audio.mime != "audio/wav":   # stub path: one placeholder clip, hooks filmed later
        footage = avatar.render(presenter, base_audio, script["body"])
        ok = abs(footage.duration_s - base_audio.duration_s) < 0.5
        if not footage.meta.get("ai_generated_presenter", False):
            raise RuntimeError("footage is missing the AI-generated presenter flag")
        uri = store.put(f"profiles/{ctx.profile_id}/footage/{script['id']}.mp4", footage.data)
        result = {"footage_uri": uri, "clips": 1, "cached": 0}
        with ctx.finish(result):
            ctx.log("Set dresser", "set and background applied")
            ctx.log("Lip sync check", "audio and footage lengths match" if ok else "lengths differ", "done" if ok else "failed")
            if not ok:
                raise RuntimeError("lip sync check failed")
            ctx.next_job("edit.compose", {**_onward(payload), "footage_uri": uri, "footage_s": footage.duration_s}, str(script["id"]))
        return result

    from ..media import footage as fm
    engine = getattr(avatar, "engine", lambda: avatar.name)()
    shots = script["shots"] or [{"beat": "hook", "line": script["body"], "shot": ""}]
    with tempfile.TemporaryDirectory(prefix="hk-film-") as tmp:
        root = Path(tmp)
        voice_wav = root / "voice.wav"
        voice_wav.write_bytes(base_audio.data)
        chunks, jobs, keys, hook_audio = plan_clips(store, ctx.profile_id, presenter, engine, shots, payload,
                                                    base_audio, voice_wav)
        todo = [j for j in jobs if not store.exists(keys[j[0]])]
        dropped_hooks = []
        if os.environ.get("HOOKYARD_FILM_CACHED_ONLY") == "1" and todo:
            # no filming allowed (e.g. the Modal credit for this billing cycle is used up): use what is in storage. A hook
            # without its clip is dropped (its variant is not made, never faked); a missing body chunk stops the stage.
            if any(k.startswith("c") for k, _, _ in todo):
                ctx.log("Set dresser", "body footage is incomplete and filming is switched off: stopped", "failed")
                raise OverBudget("filming is off (HOOKYARD_FILM_CACHED_ONLY) and body chunks are missing")
            dropped_hooks = [k[1:] for k, _, _ in todo]
            jobs = [j for j in jobs if j[0] not in {f"h{h}" for h in dropped_hooks}]
            hook_audio = {hid: h for hid, h in hook_audio.items() if hid not in dropped_hooks}
            ctx.log("Set dresser", f"filming is off: {len(dropped_hooks)} hook clip(s) never filmed, so their variants are not made")
            todo = []
        footage_todo = [j[1].duration_s for j in todo]
        est = avatar.estimate_usd(footage_todo) if todo else 0.0
        ctx.log("Set dresser", f"{len(chunks)} body chunks cut between beats + {len(hook_audio)} hook clips; "
                               f"{sum(footage_todo):.1f}s to film ({len(jobs) - len(todo)} already in storage), "
                               f"estimate ${est:.2f} of ${_max_usd():.2f} allowed")
        if est > _max_usd():
            ctx.log("Set dresser", f"stopped before filming: estimate ${est:.2f} is over the ${_max_usd():.2f} limit", "failed")
            raise OverBudget(f"estimate ${est:.2f} > ${_max_usd():.2f}")
        if todo and getattr(avatar, "paid", False):
            # Modal monthly credit budget, from the ledger for this calendar month. Over it: the job is parked in
            # `waiting_for_gpu_budget` by the worker (not failed) and released when the budget allows it again.
            budgets.check_modal(conn, ctx.plugins.settings.cost_cap_usd, est, f"creators.render ({len(todo)} clips)")
        ctx.heartbeat(f"filming {len(todo)} clips")
        if hasattr(avatar, "set_timeline"):        # motion route: body chunks are pieces of one motion timeline
            avatar.set_timeline(base_audio.data, {f"c{c.index}": (c.start, c.end) for c in chunks})
        before = len(avatar.usage())

        def keep(key, media):                      # store each clip as it arrives: a later failure keeps it
            if not media.meta.get("ai_generated_presenter", False):
                raise RuntimeError("clip is missing the AI-generated presenter flag")
            store.put(keys[key], media.data)
            ctx.heartbeat(f"clip {key} filmed")
        try:
            rendered = avatar.render_many(presenter, todo, on_done=keep) if todo else {}
        except Exception as exc:
            if budgets.is_modal_spend_limit_error(exc):      # Modal's own meter said stop: park all Modal work this month
                budgets.mark_modal_exhausted(conn, f"{type(exc).__name__}: {exc}")
                raise budgets.ModalBudgetExhausted(f"Modal refused: {exc}") from exc
            raise
        finally:
            used = _book_usage(ctx, avatar, before)
        files = {}
        for k, _, _ in jobs:
            p = root / f"{k}.mp4"
            p.write_bytes(rendered[k].data if k in rendered else store.read_uri(keys[k]))
            files[k] = p
        body = root / "footage.mp4"
        dur = fm.join_clips([files[f"c{c.index}"] for c in chunks], voice_wav, body, comment="ai_generated_presenter=true")
        ok = abs(dur - base_audio.duration_s) < 0.5
        face = face_box(body)
        before_score = len(avatar.usage())
        score_src = files["c0"] if getattr(avatar, "score_first_clip_only", False) else body
        sync = avatar.sync_score(score_src.read_bytes())
        used += _book_usage(ctx, avatar, before_score)
        footage_uri = store.put(f"profiles/{ctx.profile_id}/footage/{script['id']}.mp4", body.read_bytes())
        # same key -> same link in every storage plug-in, so putting the clip again just returns its URI
        hook_clips = {hid: {"video_uri": store.put(keys[f"h{hid}"], files[f"h{hid}"].read_bytes()), "audio_uri": h["audio_uri"]}
                      for hid, h in hook_audio.items()}
    seconds = round(sum(u["seconds"] for u in used), 1)
    usd = round(sum(u["usd"] for u in used), 4)
    sync_ok = bool(sync and sync.get("pass"))
    result = {"footage_uri": footage_uri, "footage_s": dur, "chunks": [c.__dict__ for c in chunks], "clips": len(jobs),
              "filmed": len(todo), "cached": len(jobs) - len(todo), "footage_filmed_s": round(sum(footage_todo), 3),
              "footage_all_s": round(sum(j[1].duration_s for j in jobs), 3), "hooks_dropped_unfilmed": dropped_hooks,
              "estimate_usd": est, "face": face, "modal_seconds": seconds, "modal_usd": usd, "sync": sync, "engine": engine,
              "batches": [{k: u.get(k) for k in ("seconds", "usd", "clips", "done", "footage_s", "what", "arrivals")} for u in used],
              "clip_timings": [{"key": k, "duration_s": m.duration_s, **{t: (m.meta.get("timings") or {}).get(t)
                                                                         for t in ("load_s", "prep_s", "infer_s", "blend_s", "render_s")}}
                               for k, m in rendered.items()]}
    with ctx.finish(result):
        ctx.log("Set dresser", f"{len(todo)} clips filmed ({sum(footage_todo):.1f}s of footage) in {seconds:.0f} container-seconds, "
                               f"about ${usd:.2f}" if todo else "every clip was already in storage: nothing filmed, nothing spent")
        if sync is None:
            ctx.log("Lip sync check", f"lengths match ({dur:.2f}s vs {base_audio.duration_s:.2f}s); no sync scorer for this plug-in",
                    "done" if ok else "failed")
        elif sync.get("error"):
            ctx.log("Lip sync check", f"lengths match ({dur:.2f}s); sync score not measured ({sync['error']})", "done" if ok else "failed")
        elif "syncnet_conf" not in sync:
            ctx.log("Lip sync check", f"{sync.get('method_name', 'proxy')}: r={sync.get('sync_r')} vs chance {sync.get('null_r')}: "
                                      f"{'pass' if sync_ok else 'below the pass mark'}; lengths match ({dur:.2f}s)",
                    "done" if ok and sync_ok else "failed")
        else:
            ctx.log("Lip sync check", f"SyncNet confidence {sync.get('syncnet_conf')} at offset {sync.get('av_offset_frames')} frames: "
                                      f"{'pass' if sync_ok else 'below the pass mark'}; lengths match ({dur:.2f}s)",
                    "done" if ok and sync_ok else "failed")
        if not ok:
            raise RuntimeError(f"lip sync check failed: footage {dur:.2f}s vs voice {base_audio.duration_s:.2f}s")
        ctx.next_job("edit.compose", {**_onward(payload), "footage_uri": footage_uri, "footage_s": dur, "hook_clips": hook_clips,
                                      "presenter_sync": sync, "presenter_engine": engine, "face": face,
                                      "variant_hook_ids": [int(h) for h in hook_audio]}, str(script["id"]))
    return result


def plan_clips(store, profile_id: int, presenter: str, engine: str, shots: list[dict], payload: dict, base_audio: Media,
               voice_wav: Path):
    """What Creators films for one base video: the body cut into chunks between beats, plus one clip per alternative
    hook; each with the storage key its finished clip is kept under (presenter, engine and audio decide the key, so a
    clip filmed anywhere, e.g. in a parallel workflow job, is found and never filmed twice).
    Returns (chunks, [(key, audio Media, text)], {key: storage key}, hook_audio)."""
    from ..media import audio as audio_mod, footage as fm
    chunks = fm.plan_chunks(shots, payload.get("voice_words") or [], base_audio.duration_s, audio_mod.detect_silences(voice_wav))
    jobs, keys = [], {}
    for c in chunks:
        a = fm.slice_wav(base_audio.data, c.start, c.end)
        k = f"c{c.index}"
        jobs.append((k, Media(a, round(c.end - c.start, 3), "audio/wav"), " ".join(c.beats)))
        keys[k] = _cache_key(profile_id, presenter, engine, a)
    hook_audio = payload.get("hook_audio") or {}
    for hid, h in hook_audio.items():
        a = store.read_uri(h["audio_uri"])
        k = f"h{hid}"
        jobs.append((k, Media(a, float(h["duration_s"]), h.get("mime", "audio/wav")), h["text"]))
        keys[k] = _cache_key(profile_id, presenter, engine, a)
    return chunks, jobs, keys, hook_audio


def face_box(path: Path) -> dict | None:
    """Where the presenter's face is in the clip ({cx, cy, h} as shares of width / height), from MediaPipe Face Mesh on
    the first frame, so the edit can frame head and shoulders. None when MediaPipe is not installed or finds no face."""
    try:
        import cv2

        from gpu.hk_media import FaceMesh
    except Exception:  # noqa: BLE001 - optional dependency
        return None
    cap = cv2.VideoCapture(str(path))
    ok, frame = cap.read()
    cap.release()
    if not ok:
        return None
    try:
        fm = FaceMesh(static=True)
        pts = fm.points(frame)
        fm.close()
    except Exception:  # noqa: BLE001
        return None
    if pts is None:
        return None
    h, w = frame.shape[:2]
    (x1, y1), (x2, y2) = pts.min(axis=0), pts.max(axis=0)
    return {"cx": round(float((x1 + x2) / 2 / w), 4), "cy": round(float((y1 + y2) / 2 / h), 4), "h": round(float((y2 - y1) / h), 4)}


def _onward(payload: dict) -> dict:
    """What later stages need; the word list and per-hook audio stay behind."""
    skip = {"voice_words", "hook_audio"}
    return {k: v for k, v in payload.items() if k not in skip}
