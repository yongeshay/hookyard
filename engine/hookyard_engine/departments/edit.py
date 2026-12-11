"""Edit: one script + presenter footage + voice in, one finished 9:16 video out.

Four workers do the job (the names the Map shows):
  Cutter           silence trim, cuts on the beat boundaries, punch-in per beat (media/timeline.py)
  Caption burner   whisper.cpp word times forced to the script text, phrase groups, ASS captions (media/captions.py)
  B-roll picker    brand product media as cutaways and picture-in-picture on the "point" beats (media/broll.py)
  Music matcher    OFF by default; only tracks the brand uploaded and confirmed (media/music.py)
Then the AI label is burned in, the quality gates run, and a failed video is remade once with adjustments.

`edit_video` is the engine room and works on plain files, so it can run with any mp4 + wav. The `edit.compose` job handler
wraps it with the database and storage. With the stub render plug-in the handler keeps the old fake-bytes path.
"""
from __future__ import annotations

import json
import os
import resource
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..agents import handler
from ..media import align, audio, broll as broll_mod, captions as cap, gates, music as music_mod, safe, segment, timeline as tl, whisper
from ..media.ffmpeg import MediaError, audio_stats, decodes_clean, probe, video_timing
from ..slots import Media

AI_LABEL_TEXT = safe.LABEL_TEXT


def cpu_seconds() -> float:
    """CPU seconds used so far by this process and the tools it ran (user + system)."""
    a, b = resource.getrusage(resource.RUSAGE_SELF), resource.getrusage(resource.RUSAGE_CHILDREN)
    return a.ru_utime + a.ru_stime + b.ru_utime + b.ru_stime


class Stopwatch:
    """Wall and CPU seconds per named step."""

    def __init__(self) -> None:
        self.steps: dict[str, dict] = {}
        self._t0, self._c0 = time.monotonic(), cpu_seconds()

    def step(self, name: str):
        sw = self

        class _Step:
            def __enter__(self_inner):
                self_inner.t, self_inner.c = time.monotonic(), cpu_seconds()

            def __exit__(self_inner, *exc):
                prev = sw.steps.get(name, {"wall_s": 0.0, "cpu_s": 0.0})
                sw.steps[name] = {"wall_s": round(prev["wall_s"] + time.monotonic() - self_inner.t, 2),
                                  "cpu_s": round(prev["cpu_s"] + cpu_seconds() - self_inner.c, 2)}
        return _Step()

    def total(self) -> dict:
        return {"wall_s": round(time.monotonic() - self._t0, 2), "cpu_s": round(cpu_seconds() - self._c0, 2), "steps": self.steps}


@dataclass
class LabelOpts:
    required: bool = True
    position: str = "top-left"


@dataclass
class EditInputs:
    presenter: str                       # any 9:16-ish mp4 (covered and cropped to 1080x1920); its own audio is ignored
    voice: str                           # speech audio the presenter was driven by (wav, flac, mp3 ...)
    shots: list[dict]                    # scripts.shots: [{beat, line, shot}], the hook beat first
    broll: list[dict] = field(default_factory=list)      # brand kit media: [{path, kind, tags, label}]
    vocab: str = ""                      # product name and other hard words: a short hint for whisper (never the whole script)
    music: dict | None = None            # profile music setting, see media/music.py
    label: LabelOpts = field(default_factory=LabelOpts)
    voice_pauses: dict | None = None     # {"max_gap", "keep_gap"} from a directed voice: its beat pauses are meant to stay
    music_seed: int = 0
    framing: tuple[float, float, float] | None = None   # face-centred crop of the presenter (see media/segment.drift_crop)
    notices: list[dict] = field(default_factory=list)   # permanent spec-test label / required disclaimer (captions.notice_dialogues)


@dataclass
class Adjust:
    """Settings the single retry changes (see gates.retry_adjustments)."""
    max_gap: float = 0.35
    keep_gap: float = 0.20
    headroom_db: float = 0.0
    caption_width: float = 1.0
    asr_retry: bool = False

    @classmethod
    def from_dict(cls, d: dict) -> "Adjust":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class BaseVideo:
    path: str
    hook_ts: str
    body_ts: str
    body_wav: str
    hook_end_s: float
    hook_tail_s: float                   # pause kept after the last hook word (variants keep the same pause)
    duration_s: float
    gates: dict
    attempts: list[dict]
    ai_label: bool
    label_position: str
    music: dict
    words: list[dict]                    # caption words on the finished timeline
    wer: float
    timings: dict
    broll: list[dict]
    body_video_packets: int = 0
    extents: dict = field(default_factory=dict)       # real caption and label pixel boxes (union of both segments)
    body_cov: dict = field(default_factory=dict)      # {hit, heard}: caption coverage of the body part alone
    notes: list[str] = field(default_factory=list)
    framing: list | None = None
    notices: list = field(default_factory=list)

    def to_json(self) -> dict:
        return json.loads(json.dumps(self.__dict__))


def _measure_fn():
    path = cap.find_font()
    try:
        return cap.pil_measure(path), path
    except ImportError:
        return cap.rough_measure, path


def script_text(shots: list[dict]) -> str:
    return " ".join(str(s["line"]).strip() for s in shots)


def initial_adjust(inp: EditInputs) -> Adjust:
    """First-attempt settings: the defaults, except that a directed voice's beat pauses are kept (its `voice_pauses`)."""
    return Adjust(**{k: float(v) for k, v in (inp.voice_pauses or {}).items() if k in ("max_gap", "keep_gap")})


def build_base(inp: EditInputs, work: str | Path, adj: Adjust | None = None, watch: Stopwatch | None = None) -> BaseVideo:
    """One attempt: transcribe, cut, caption, label, render hook and body segments, join, measure, gate."""
    adj = adj or initial_adjust(inp)
    watch = watch or Stopwatch()
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    measure, font_path = _measure_fn()
    notes: list[str] = []
    text = script_text(inp.shots)
    script_words = text.split()

    with watch.step("whisper"):                                    # Caption burner: word times, forced to the script text
        heard = whisper.transcribe(inp.voice, work, prompt="" if adj.asr_retry else inp.vocab)
        aligned = align.align_to_script(script_words, heard)
    word_err = align.wer(align.norm_tokens(text), [t for h in heard for t in align.norm_tokens(h.text)])
    beats = tl.assign_beats(inp.shots, aligned)

    with watch.step("cut_and_audio"):                              # Cutter
        total_in = probe(inp.voice).duration_s
        silences = audio.detect_silences(inp.voice)
        kept = tl.trim_silences(silences, total_in, max_gap=adj.max_gap, keep_gap=adj.keep_gap)
        for mg, kg in ((0.60, 0.35), (1.0, 0.5)):    # a short read: trim pauses less rather than fail the 20 s minimum
            if tl.out_duration(kept) >= gates.LIMITS["min_s"] + 0.3 or adj.max_gap >= mg:
                break
            kept = tl.trim_silences(silences, total_in, max_gap=mg, keep_gap=kg)
            notes.append(f"short read: pauses kept up to {kg}s")
        total = tl.out_duration(kept)
        trimmed = work / "voice_trimmed.wav"
        audio.trim_to_wav(inp.voice, kept, trimmed)
        final_voice = work / "voice_final.wav"
        loud = audio.normalise(trimmed, final_voice, headroom_db=adj.headroom_db)
        cuts = tl.beat_cuts_out(beats, kept, total, silences)
        obeats = tl.out_beats(beats, cuts)
        hook_end = cuts[1]
        words = [cap.CapWord(w.text, tl.to_out(w.start, kept), tl.to_out(w.end, kept)) for w in aligned]
        hook_tail = max(0.0, round(hook_end - words[len(beats[0].line.split()) - 1].end, 3))

    with watch.step("broll_music_plan"):                           # B-roll picker + Music matcher
        items = broll_mod.load_items(inp.broll)
        placements = broll_mod.plan_broll(obeats, items)
        track, music_note = music_mod.choose(inp.music, inp.music_seed)

    ai_label = inp.label.required
    label_pos = safe.label_position(override=inp.label.position)
    max_w = safe.CAPTION_MAX_W * adj.caption_width

    # product pictures on screen: captions move below them (or are hidden) for those beats
    avoid = [(p.start, p.end, broll_mod.product_box(p.mode)) for p in placements]

    def seg_dialogues(lo: float, hi: float) -> list[cap.Dialogue]:
        ds = cap.caption_dialogues(words, measure, seg_start=lo, seg_end=hi, max_width=max_w, avoid=avoid)
        if ai_label:
            ds.append(cap.label_dialogue(hi - lo, label_pos, measure))
        ds += cap.notice_dialogues(hi - lo, inp.notices, measure)
        return ds

    def music_mix(offset: float, first: bool, last: bool) -> segment.MusicMix | None:
        if not track:
            return None
        return segment.MusicMix(track.path, float(music_note["volume_db"]), offset, fade_in_s=0.0 if first else 0.12,
                                fade_out_s=1.0 if last else 0.12)

    fonts_dir = str(Path(font_path).parent)
    hook_spec = segment.SegmentSpec("hook", inp.presenter, tl.make_pieces(kept, cuts, 0.0, hook_end), str(final_voice), 0.0, hook_end,
                                    seg_dialogues(0.0, hook_end), [], music_mix(0.0, True, False), fonts_dir, inp.framing)
    body_spec = segment.SegmentSpec("body", inp.presenter, tl.make_pieces(kept, cuts, hook_end, total), str(final_voice), hook_end,
                                    total - hook_end, seg_dialogues(hook_end, total),
                                    [(broll_mod.Placement(p.item, p.mode, p.start - hook_end, p.end - hook_end), items[p.item]) for p in placements],
                                    music_mix(hook_end, False, True), fonts_dir, inp.framing)
    with watch.step("render_hook_segment"):
        hook_ts, hook_wav = segment.render_segment(hook_spec, work / "hook", work)
    with watch.step("render_body_segment"):
        body_ts, body_wav = segment.render_segment(body_spec, work / "body", work)
    with watch.step("assemble"):
        out = segment.assemble([(hook_ts, hook_wav), (body_ts, body_wav)], work / "base.mp4",
                               comment=AI_LABEL_TEXT if ai_label else "", workdir=work)

    with watch.step("gates"):
        extents = _union_extents([segment.caption_extents(hook_spec.dialogues, hook_spec.duration, work),
                                  segment.caption_extents(body_spec.dialogues, body_spec.duration, work)])
        heard_final = whisper.transcribe(out, work / "final_check", prompt=inp.vocab)
        shown = [tl.Word(w.text, w.start, w.end) for w in words]
        share, hit, n_heard = align.coverage(heard_final, shown)
        _, b_hit, b_heard = align.coverage([h for h in heard_final if h.start >= hook_end], shown)
        product_clear = captions_clear_of_product(body_spec.dialogues, placements, hook_end,
                                                  lambda ds: segment.caption_extents(ds, body_spec.duration, work / "pextent"))
        m = measure_file(out, extents, share, ai_label, product_clear, [n["kind"] for n in inp.notices])
        m["captions"].update(words_heard=n_heard, words_matched=hit)
        report = gates.evaluate(m)
        report["measured"] = {"audio": m["audio"], "captions": m["captions"], "label_box": extents.get("label"),
                              **({"notices": m["notices"]} if inp.notices else {})}
        nv = len(segment.packet_hashes(body_ts, "v"))

    return BaseVideo(str(out), str(hook_ts), str(body_ts), str(body_wav), hook_end, hook_tail, probe(out).duration_s, report, [], ai_label,
                     label_pos, music_note, [w.__dict__ for w in words], round(word_err, 4), watch.total(),
                     [{"item": p.item, "mode": p.mode, "start": p.start, "end": p.end, "label": items[p.item].label} for p in placements],
                     nv, extents, {"hit": b_hit, "heard": b_heard}, notes + [f"loudness in {loud['input_lufs']} LUFS"],
                     list(inp.framing) if inp.framing else None, list(inp.notices))


def _union_extents(parts: list[dict]) -> dict:
    out = {}
    for kind in ("caption", "label", *safe.NOTICE_KINDS):
        if kind in safe.NOTICE_KINDS and not any(p.get(kind) for p in parts):
            continue
        boxes = [p[kind] for p in parts if p.get(kind)]
        out[kind] = [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)] if boxes else None
    return out


def captions_clear_of_product(dialogues: list, placements: list, offset: float, extents_of=None) -> dict:
    """For every product picture on screen, the captions shown at the same time must not touch it. Uses the real pixel
    box of those captions when `extents_of` is given (rendered), else their planned geometry. {ok, overlaps}."""
    overlaps = []
    for p in placements:
        box = broll_mod.product_box(p.mode)
        during = [d for d in dialogues if d.kind == "caption" and d.start < p.end - offset and p.start - offset < d.end]
        if not during:
            continue
        real = (extents_of(during) or {}).get("caption") if extents_of else None
        boxes = [safe.Box(*real)] if real else [d.box for d in during]
        if any(b.overlaps(box) for b in boxes):
            overlaps.append({"mode": p.mode, "start": p.start, "end": p.end})
    return {"ok": not overlaps, "overlaps": overlaps}


def measure_file(path: str | Path, extents: dict, coverage: float | None, label_required: bool,
                 product_clear: dict | None = None, notices_required: list[str] | tuple = ()) -> dict:
    """Everything the gates need from a finished file. `extents` are real pixel boxes from segment.caption_extents."""
    p = probe(path)
    ok, err = decodes_clean(path) if p.ok else (False, p.error)
    a = audio_stats(path) if p.ok and p.has_audio else {}
    capbox, labbox = extents.get("caption"), extents.get("label")
    in_safe = capbox is None or safe.Box(*capbox).inside(safe.SAFE_BOX)
    clear = not (capbox and labbox and safe.Box(*capbox).overlaps(safe.Box(*labbox)))
    label_ok = labbox is not None and safe.Box(*labbox).inside(safe.SAFE_BOX)
    timing = video_timing(path) if p.ok and p.width else {"fps": 0.0, "constant": False}
    return {"probe": {**p.__dict__, "fps": timing["fps"], "fps_constant": timing["constant"]}, "decodes": {"ok": ok, "error": err}, "audio": a,
            "captions": {"coverage": coverage, "in_safe": in_safe, "bbox": capbox,
                         "clear_of_product": True if product_clear is None else bool(product_clear["ok"]),
                         "product_overlaps": (product_clear or {}).get("overlaps", [])},
            "label": {"required": label_required, "present": label_ok, "clear_of_captions": clear},
            "notices": notice_checks(extents, notices_required)}


def notice_checks(extents: dict, required: list[str] | tuple) -> dict:
    """Spec-test label and disclaimer: each one drawn (real pixels), inside the safe area, and touching neither the
    captions nor the AI label nor each other."""
    capbox, labbox = extents.get("caption"), extents.get("label")
    out = {"required": list(required), "boxes": {}, "problems": []}
    boxes = {}
    for kind in required:
        b = extents.get(kind)
        out["boxes"][kind] = b
        if not b:
            out["problems"].append(f"{kind} not drawn")
            continue
        box = safe.Box(*b)
        boxes[kind] = box
        if not box.inside(safe.SAFE_BOX):
            out["problems"].append(f"{kind} outside the safe area")
        if capbox and box.overlaps(safe.Box(*capbox)):
            out["problems"].append(f"{kind} overlaps the captions")
        if labbox and box.overlaps(safe.Box(*labbox)):
            out["problems"].append(f"{kind} overlaps the AI label")
    ks = list(boxes)
    for i in range(len(ks)):
        for j in range(i + 1, len(ks)):
            if boxes[ks[i]].overlaps(boxes[ks[j]]):
                out["problems"].append(f"{ks[i]} overlaps {ks[j]}")
    out["ok"] = not out["problems"]
    return out


def edit_video(inp: EditInputs, work: str | Path) -> BaseVideo:
    """Build the base video; a video that fails a gate is rejected and remade once with adjustments."""
    watch = Stopwatch()
    attempts = []
    base = build_base(inp, Path(work) / "attempt1", None, watch)
    attempts.append({"attempt": 1, "ok": base.gates["ok"], "failed": base.gates["failed"], "gates": base.gates["gates"]})
    if not base.gates["ok"]:
        adj = gates.retry_adjustments(base.gates)
        base = build_base(inp, Path(work) / "attempt2", Adjust.from_dict(adj), watch)
        attempts.append({"attempt": 2, "ok": base.gates["ok"], "failed": base.gates["failed"], "gates": base.gates["gates"], "adjustments": adj})
    base.attempts = attempts
    base.timings = watch.total()
    return base


# ---------------------------------------------------------------- job handler -------------------------------------------------

FACE_TARGET_H = 0.20     # face (forehead to chin) as a share of the frame height after framing
MAX_FRAMING_ZOOM = 1.4   # presenter clips are 720x1280: past this the face gets soft


def framing_for(face: dict | None) -> tuple[float, float, float] | None:
    """Face box from Creators ({cx, cy, h} as shares of the clip) -> (cx, cy, zoom) for a UGC-style head-and-shoulders crop.
    No face found: None (centre crop, as before)."""
    if not face or not face.get("h"):
        return None
    zoom = min(max(FACE_TARGET_H / float(face["h"]), 1.0), MAX_FRAMING_ZOOM)
    return (round(float(face["cx"]), 4), round(float(face["cy"]), 4), round(zoom, 3))


def _tmp_write(root: Path, name: str, data: bytes) -> str:
    p = root / name
    p.write_bytes(data)
    return str(p)


@handler("edit.compose", "edit")
def compose(ctx, payload):
    script = ctx.conn.execute("select * from scripts where id=%s", (payload["script_id"],)).fetchone()
    store = ctx.plugins.storage
    render = ctx.plugins.render
    if getattr(render, "name", "stub") == "stub":                   # offline stub path: fake bytes, no tools needed
        return _compose_stub(ctx, payload, script, store, render)

    import tempfile

    avatar_plugin = ctx.plugins.settings.plugin_name("avatar")
    required = safe.resolve_ai_label(payload.get("ai_label"), avatar_plugin)
    # per-brand render settings live in the brand kit: extra.media, extra.music, extra.label_position
    kit = ctx.conn.execute("select product_name, extra from brand_kits where profile_id=%s order by id desc limit 1", (ctx.profile_id,)).fetchone() or {}
    extra = kit.get("extra") or {}
    cfg = extra
    with tempfile.TemporaryDirectory(prefix="hk-edit-") as tmp:
        root = Path(tmp)
        presenter = _tmp_write(root, "presenter.mp4", store.read_uri(payload["footage_uri"]))
        voice = _tmp_write(root, "voice.wav", store.read_uri(payload["voice_uri"]))
        shots = script["shots"] or [{"beat": "hook", "line": script["body"], "shot": ""}]
        ctx.log("Cutter", "cuts placed on the beat, silences trimmed")
        music_cfg, music_keys = _resolve_music(cfg.get("music"), store, root)
        broll_items = _resolve_media(extra.get("media", []), store, root)
        if not broll_items and extra.get("cutaway_cards"):          # no brand media: clean typographic cards made in code
            from ..media.cards import cards_from_kit
            broll_items = cards_from_kit(extra["cutaway_cards"], ctx.allowed_claims, root / "cards", kit.get("product_name") or "")
        notices = spec_notices(extra)
        inp = EditInputs(presenter, voice, shots, broll=broll_items, music=music_cfg,
                         vocab=vocab_hint(kit.get("product_name") or "", extra.get("caption_hint")),
                         label=LabelOpts(required, safe.label_position(payload.get("platform"), cfg.get("label_position"))), music_seed=script["id"],
                         framing=framing_for(payload.get("face")), notices=notices,
                         voice_pauses=payload.get("voice_pauses"))
        base = edit_video(inp, root / "work")
        ctx.log("B-roll picker", f"{len(base.broll)} product shots placed" if base.broll else "no product media in the brand kit, skipped")
        ctx.log("Music matcher", "music on: " + base.music.get("title", "") if base.music.get("music") == "on" else "music off")
        ctx.log("Caption burner", f"captions burned in, word error rate {base.wer:.3f}")
        key = f"profiles/{ctx.profile_id}/videos/{script['id']}"
        uri = store.put(f"{key}.mp4", Path(base.path).read_bytes())
        body_uri = store.put(f"{key}.body.ts", Path(base.body_ts).read_bytes())
        body_wav_uri = store.put(f"{key}.body.wav", Path(base.body_wav).read_bytes())
        ok = base.gates["ok"]
        ctx.log("Cutter", "quality gates passed" if ok else "quality gates failed: " + ", ".join(base.gates["failed"]), "done" if ok else "failed")
        music = {**base.music, "key": music_keys.get(base.music.get("track_id"))} if base.music.get("music") == "on" else base.music
        meta = {"hook_end_s": base.hook_end_s, "hook_tail_s": base.hook_tail_s, "body_uri": body_uri, "body_wav_uri": body_wav_uri, "music": music,
                "extents": base.extents, "body_cov": base.body_cov, "vocab": inp.vocab,
                "label_position": base.label_position, "ai_label": base.ai_label, "wer": base.wer, "broll": base.broll,
                "body_video_packets": base.body_video_packets,
                "timings": base.timings, "attempts": base.attempts, "words": base.words,
                "media_key": store.media_key(f"{key}.mp4"), "storage_key": f"{key}.mp4", "framing": base.framing,
                "presenter_engine": payload.get("presenter_engine"), "presenter_sync": payload.get("presenter_sync"),
                "notices": base.notices, "spec_test": bool(extra.get("spec_test"))}
        if uri.startswith(("http://", "https://")):
            meta["media_url"] = uri                       # the Map plays this (base tile and video sheet)
        video_id = ctx.insert("videos", script_id=script["id"], avatar_id=payload["avatar_id"], voice_track_id=payload["voice_track_id"],
                              storage_uri=uri, footage_uri=payload["footage_uri"], duration_s=base.duration_s,
                              state="made" if ok else "rejected", ai_label=base.ai_label, meta=meta, gates=base.gates, gates_ok=ok)
    if not ok:
        m = base.gates.get("measured") or {}
        raise MediaError("video failed quality gates twice: " + ", ".join(base.gates["failed"])
                         + f" (audio {json.dumps(m.get('audio'))}; attempts {json.dumps([a.get('failed') for a in base.attempts])})")
    ctx.next_job("variants.make", {"video_id": video_id, "batch_key": payload["batch_key"], "variants": payload.get("variants", 20),
                                   "hook_clips": payload.get("hook_clips", {}), "avatar_id": payload["avatar_id"],
                                   "voice_id": payload.get("voice_id"), "variant_hook_ids": payload.get("variant_hook_ids")}, str(video_id))
    return {"video_id": video_id, "gates_ok": ok}


def vocab_hint(product_name: str, kit_hint: str | None = None) -> str:
    """A SHORT hint for whisper: the brand word, not a long product title (a long hint that the voice also says early on
    makes whisper skip those first words). A brand kit can set its own `caption_hint` ("" for no hint at all); otherwise
    the first words of the product name are used."""
    if kit_hint is not None:
        return str(kit_hint)
    words = product_name.split("(")[0].split()
    return (" ".join(words[:2]) if len(words) <= 2 else words[0]) + "." if words else ""


def _is_spec(ctx) -> bool:
    from ..brands import is_spec_test
    return is_spec_test(ctx.conn, ctx.profile_id)


def spec_notices(extra: dict) -> list[dict]:
    """The permanent on-screen notices a brand kit asks for: the spec-test label (spec_test kits) and the kit's required
    disclaimer line (any kit that has one). Both stay on screen for the whole video, in every variant."""
    out = []
    if extra.get("spec_test"):
        out.append({"kind": "spec_label", "text": extra.get("spec_label") or "SPEC TEST \u00b7 not affiliated with the brand"})
    if str(extra.get("required_on_screen_disclaimer") or "").strip():
        out.append({"kind": "disclaimer", "text": str(extra["required_on_screen_disclaimer"]).strip()})
    return out


def _resolve_media(items: list[dict], store, root: Path) -> list[dict]:
    """Brand-kit media may be storage keys (stub://...) or local paths; bring them to local files."""
    out = []
    for i, it in enumerate(items):
        src = str(it.get("path") or it.get("uri") or "")
        if src.startswith("stub://") or (src and not Path(src).exists()):
            suffix = Path(src).suffix or ".png"
            local = _tmp_write(root, f"media{i}{suffix}", store.read_uri(src))
        else:
            local = src
        out.append({**it, "path": local})
    return out


def _resolve_music(cfg: dict | None, store, root: Path) -> tuple[dict | None, dict]:
    """Brand tracks may be storage keys; bring them to local files. Returns (config with local paths, {track_id: original key})."""
    if not cfg or not cfg.get("enabled"):
        return cfg, {}
    keys, tracks = {}, []
    for i, t in enumerate(cfg.get("tracks", [])):
        src = str(t.get("path", ""))
        keys[t.get("id")] = src
        local = src if Path(src).exists() else _tmp_write(root, f"track{i}{Path(src).suffix or '.mp3'}", store.read_uri(src))
        tracks.append({**t, "path": local})
    return {**cfg, "tracks": tracks}, keys


def _compose_stub(ctx, payload, script, store, render):
    footage = Media(store.read_uri(payload["footage_uri"]), payload["footage_s"])
    audio_m = Media(store.read_uri(payload["voice_uri"]), payload["voice_s"])
    ctx.log("Cutter", "cuts placed on the beat")
    ctx.log("B-roll picker", "product shots picked")
    ctx.log("Music matcher", "music off (default)")
    video = render.compose(footage, audio_m, captions=script["body"], music=None)
    ctx.log("Caption burner", "captions burned in")
    uri = store.put(f"profiles/{ctx.profile_id}/videos/{script['id']}.bin", video.data)
    avatar_plugin = ctx.plugins.settings.plugin_name("avatar")
    video_id = ctx.insert("videos", script_id=script["id"], avatar_id=payload["avatar_id"],
                          voice_track_id=payload["voice_track_id"], storage_uri=uri, footage_uri=payload["footage_uri"],
                          duration_s=video.duration_s, ai_label=safe.resolve_ai_label(payload.get("ai_label"), avatar_plugin),
                          meta={"stub": True, "spec_test": _is_spec(ctx)}, gates={"ok": None, "note": "stub render, no gates"}, gates_ok=None)
    ctx.next_job("variants.make", {"video_id": video_id, "batch_key": payload["batch_key"],
                                   "variants": payload.get("variants", 20)}, str(video_id))
    return {"video_id": video_id}
