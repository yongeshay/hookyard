"""Voice: script -> voice track with word timings, plus one short read per variant hook, in the presenter's cast voice.

The Voice caster's choice comes from Creators (creators.cast), so the presenter and the voice are cast together and every
clip of this base video (body and alternative hooks) is spoken by the same voice. Lip-sync (creators.render) is driven by
these exact files.
"""
import re

from ..agents import handler
from .variants import variant_hooks

# The edit stage accepts 20 to 32 s and trims a little silence; aim the read inside this window before anyone films it.
READ_WINDOW_S = (24.0, 27.5)   # the edit trims ~2-3 s of Kokoro's pauses: about 21-25 s finished
SPEED_LIMITS = (0.85, 1.15)


def spoken_text(script: dict) -> str:
    """The script as read aloud: its beat lines, each closed with sentence punctuation so the voice pauses between beats
    (the edit cuts in that pause, and a hook swap joins there). Same words as scripts.body."""
    lines = [str(x.get("line", "")).strip() for x in (script.get("shots") or [])]
    lines = [ln for ln in lines if ln]
    if not lines:
        return script["body"]
    return " ".join(ln if ln[-1] in ".!?" else ln + "." for ln in lines)


_DOMAIN = re.compile(r"\b([A-Za-z0-9-]+)\.(com|org|net|io|co|app|ai|example)\b")


def speakable(text: str, product_name: str = "", pronunciations: dict | None = None) -> str:
    """What the voice is given (the captions keep the script's own spelling): a brand kit's pronunciations first
    ({"word": "spoken form"}, e.g. a brand name that must be read as a word), then web addresses read as "name dot com".
    `product_name` is kept for callers; nothing is brand-specific here."""
    for word, spoken in (pronunciations or {}).items():
        text = re.sub(rf"(?<!\w){re.escape(word)}(?!\w)", spoken, text)
    text = _DOMAIN.sub(lambda m: f"{m.group(1)} dot {m.group(2)}", text)
    return text


def _kit_speech(ctx) -> tuple[str, dict]:
    row = ctx.conn.execute("select product_name, extra from brand_kits where profile_id=%s order by id desc limit 1",
                           (ctx.profile_id,)).fetchone()
    if not row:
        return "", {}
    return row["product_name"] or "", (row["extra"] or {}).get("pronunciations") or {}


def _ext(audio) -> str:
    return "wav" if audio.mime == "audio/wav" else "bin"


@handler("voice.synthesize", "voice")
def synthesize(ctx, payload):
    script = ctx.conn.execute("select * from scripts where id=%s", (payload["script_id"],)).fetchone()
    voice = ctx.plugins.voice
    voice_id = payload.get("voice_id")
    if not voice_id:
        av = ctx.conn.execute("select external_id, meta from avatars where id=%s", (payload.get("avatar_id"),)).fetchone()
        voice_id = voice.cast_voice(av["external_id"] if av else "default",
                                    (av["meta"] or {}).get("voice_group") if av else None)["id"]
    name = next((v["name"] for v in voice.list_voices() if v["id"] == voice_id), voice_id)
    ctx.log("Voice caster", f"voice {name} cast for presenter {payload.get('presenter', '?')}")
    product, prons = _kit_speech(ctx)
    lo, hi = READ_WINDOW_S
    directed = bool(getattr(voice, "directed", False))
    hooks = list(variant_hooks(ctx.conn, ctx.profile_id, payload["batch_key"], script["hook_id"], payload.get("variants", 20)))
    hook_audio_media: dict[str, object] = {}
    if directed:      # the read director: sentence by sentence, beat pauses, energy per beat, brand pronunciations
        shots = [{"beat": x.get("beat"), "line": x.get("line")} for x in (script.get("shots") or [])]
        if hasattr(voice, "read_bundle"):      # one request for the script AND its alternative hook lines (Gemini TTS: the free tier allows about 10 a day)
            audio, hook_audio_media = voice.read_bundle({"shots": shots, "body": script["body"]}, [(str(h["id"]), h["text"].strip()) for h in hooks],
                                                        voice_id, pronunciations=prons, product_name=product)
        else:
            audio = voice.read_script({"shots": shots, "body": script["body"]}, voice_id, pronunciations=prons, product_name=product)
        speed = 1.0
        from .. import direction
        ctx.log("Read director", direction.direct({"shots": shots, "body": script["body"]}, pronunciations=prons, product_name=product).describe()
                + f"; style {audio.meta.get('style')}, pauses x{audio.meta.get('pause_scale')}, timings {audio.meta.get('timing_source')}")
        if audio.meta.get("fallback"):
            fb = audio.meta["fallback"]
            ctx.log("Read director", f"FALLBACK: {fb.get('requested', 'the chosen voice')} was not used ({fb.get('reason')}); "
                                     f"read by {fb.get('plugin')} ({fb.get('voice')}, {fb.get('style')})")
        elif audio.meta.get("requests_used") is not None:
            ctx.log("Read director", f"{audio.meta.get('engine')} {audio.meta.get('model')}: {audio.meta.get('requests_used')} request(s) "
                                     f"for this video (cache hit: {audio.meta.get('cache_hit')}), {audio.meta.get('daily_used')} of "
                                     f"{audio.meta.get('daily_limit')} today")
        text = ""
        voice_id = audio.meta.get("voice_id") or voice_id       # a fallback voice reads under its own name
    else:
        ctx.log("Read director", "read direction set: presenter voice, upbeat, direct; one take per line")
        text = speakable(spoken_text(script), product, prons)
        audio, speed = voice.synthesize(text, voice_id), 1.0
    for _ in range(2):   # at most two re-reads at a steadier or brisker pace, so the video lands inside the edit's 20-32 s gate
        if directed or not getattr(voice, "supports_speed", False) or lo <= audio.duration_s <= hi:
            break
        target = lo + 1.0 if audio.duration_s < lo else hi - 1.0
        speed = round(min(max(speed * audio.duration_s / target, SPEED_LIMITS[0]), SPEED_LIMITS[1]), 3)
        audio = voice.synthesize(text, voice_id, speed=speed)
        ctx.log("Read director", f"re-read at {speed:.2f}x pace to fit {lo:.0f} to {hi:.0f}s ({audio.duration_s:.1f}s now)")
    words = audio.meta.get("words", [])
    timed = sum(1 for w in words if w.get("start") is not None)
    ok = 5 <= audio.duration_s <= 60
    ctx.log("Pacing check", f"{audio.duration_s:.1f}s read, {len(script['body'].split()) / max(audio.duration_s, 0.1):.1f} words/s, "
                            f"{timed} word timings", "done" if ok else "failed")
    if not ok:
        raise RuntimeError("pacing check failed")
    key = f"profiles/{ctx.profile_id}/voice/{script['id']}"
    uri = ctx.plugins.storage.put(f"{key}.{_ext(audio)}", audio.data)
    track_id = ctx.insert("voice_tracks", script_id=script["id"], voice_id=voice_id, storage_uri=uri,
                          duration_s=audio.duration_s)
    hook_audio = {}
    for h in hooks:
        if directed:
            a = hook_audio_media.get(str(h["id"])) or voice.read_line(h["text"].strip(), voice_id, pronunciations=prons, product_name=product)
        else:
            line = speakable(h["text"].strip(), product, prons)
            line = line if line[-1:] in ".!?" else line + "."
            a = voice.synthesize(line, voice_id, speed=speed) if speed != 1.0 else voice.synthesize(line, voice_id)
        hook_audio[str(h["id"])] = {"audio_uri": ctx.plugins.storage.put(f"{key}.hook{h['id']}.{_ext(a)}", a.data),
                                    "duration_s": a.duration_s, "text": h["text"], "mime": a.mime}
    if hook_audio:
        ctx.log("Pacing check", f"{len(hook_audio)} alternative hooks read, "
                                f"{min(v['duration_s'] for v in hook_audio.values()):.1f} to {max(v['duration_s'] for v in hook_audio.values()):.1f}s")
    ctx.next_job("creators.render", {**payload, "voice_id": voice_id, "voice_track_id": track_id, "voice_uri": uri,
                                     "voice_s": audio.duration_s, "voice_mime": audio.mime, "voice_words": words,
                                     "hook_audio": hook_audio, **({"voice_pauses": audio.meta["voice_pauses"]} if audio.meta.get("voice_pauses") else {})}, str(script["id"]))
    meta = audio.meta
    return {"voice_track_id": track_id, "duration_s": audio.duration_s, "speed": speed, "hooks_read": len(hook_audio),
            "timed_words": timed,
            "voice": {"engine": meta.get("engine"), "voice_id": voice_id, "model": meta.get("model"), "requests": meta.get("requests_used"),
                      "cache_hit": meta.get("cache_hit"), "timing_source": meta.get("timing_source"), "split": meta.get("split"), "split_info": meta.get("split_info"),
                      "tempo": meta.get("tempo"), "daily_used": meta.get("daily_used"), "daily_limit": meta.get("daily_limit"),
                      "request_log": [{k: r.get(k) for k in ("model", "shape", "http", "status", "s")} for r in (meta.get("request_log") or (meta.get("fallback") or {}).get("request_log") or [])],
                      "fallback": meta.get("fallback") and {k: v for k, v in meta["fallback"].items() if k != "request_log"}}}
