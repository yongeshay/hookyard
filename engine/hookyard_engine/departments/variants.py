"""Variants: 1 finished video -> up to 20 versions (Hook A to T), each with a different first 3 seconds.

The hook swapper re-renders only the hook segment (new presenter clip, its voice, its captions and the AI label) and joins it
to the already-encoded body. Video is stream-copied, so the body bytes are the same in every variant. Audio is joined as
sample-exact PCM and encoded once, so the cut cannot click. Each variant is checked after it is made (see `verify_join`).

`make_variants` works on plain files and a small store object, so it is idempotent and resumable: a variant that is already
"done" is skipped, one that failed is retried alone, and one failure never stops the others.
"""
from __future__ import annotations

import json
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..agents import handler
from ..media import align, audio, captions as cap, gates, safe, segment, timeline as tl, variantlog, whisper
from ..media.ffmpeg import MediaError, decode_audio, need, probe, run
from ..slots import Media
from .edit import BaseVideo, Stopwatch, _measure_fn, measure_file

HOOK_RANGE_S = (1.2, 4.6)       # a hook clip is about 3 s; reject clips far outside that


@dataclass
class HookClip:
    hook_id: int
    text: str
    video: str          # presenter clip of the hook (any mp4; covered and cropped to 9:16)
    audio: str          # the hook's speech


@dataclass
class BaseRef:
    """What a variant needs from a finished base video."""
    base_mp4: str
    body_ts: str
    body_wav: str
    hook_end_s: float
    hook_tail_s: float
    duration_s: float
    ai_label: bool
    label_position: str
    music: dict
    extents: dict
    body_cov: dict
    body_video_packets: int
    vocab: str = ""
    framing: tuple[float, float, float] | None = None
    notices: tuple = ()               # spec-test label / required disclaimer: the same on the new hook as on the base

    @classmethod
    def from_base(cls, b: BaseVideo, vocab: str = "") -> "BaseRef":
        return cls(b.path, b.body_ts, b.body_wav, b.hook_end_s, b.hook_tail_s, b.duration_s, b.ai_label, b.label_position, b.music,
                   b.extents, b.body_cov, b.body_video_packets, vocab, tuple(b.framing) if b.framing else None,
                   tuple(b.notices or ()))

    @property
    def body_s(self) -> float:
        return self.duration_s - self.hook_end_s


@dataclass
class HookSeg:
    ts: str
    wav: str
    duration_s: float
    extents: dict
    cov_hit: int
    cov_heard: int
    wer: float


def build_hook_segment(clip: HookClip, ref: BaseRef, work: str | Path, watch: Stopwatch | None = None) -> HookSeg:
    """Re-render only the opening: trim the clip, normalise its voice, caption it, add the label."""
    watch = watch or Stopwatch()
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)
    measure, font_path = _measure_fn()
    with watch.step("hook_whisper"):
        heard = whisper.transcribe(clip.audio, work, prompt=ref.vocab)
        aligned = align.align_to_script(clip.text.split(), heard)
    word_err = align.wer(align.norm_tokens(clip.text), [t for h in heard for t in align.norm_tokens(h.text)])
    with watch.step("hook_cut"):
        total_in = probe(clip.audio).duration_s
        kept = tl.trim_silences(audio.detect_silences(clip.audio), total_in, tail=ref.hook_tail_s)
        speech_end = tl.to_out(aligned[-1].end, kept)
        # keep the clip's own pause after the last word (up to the base's); never hold a frame for longer than 2 frames, which would
        # look frozen at the join. The body brings its own short pause at its start.
        d = tl.snap(max(tl.out_duration(kept), speech_end + 2 / tl.FPS))
        if not HOOK_RANGE_S[0] <= d <= HOOK_RANGE_S[1]:
            raise MediaError(f"hook clip is {d:.1f}s, expected about 3s")
        trimmed, final = work / "hook_trimmed.wav", work / "hook_final.wav"
        audio.trim_to_wav(clip.audio, kept, trimmed)
        audio.normalise(trimmed, final)
        words = [cap.CapWord(w.text, tl.to_out(w.start, kept), tl.to_out(w.end, kept)) for w in aligned]
        dialogues = cap.caption_dialogues(words, measure, seg_start=0.0, seg_end=d)
        if ref.ai_label:
            dialogues.append(cap.label_dialogue(d, ref.label_position, measure))
        dialogues += cap.notice_dialogues(d, list(ref.notices), measure)
        mix = None
        if ref.music.get("music") == "on" and ref.music.get("path"):    # the same track as the base, from its start
            mix = segment.MusicMix(ref.music["path"], float(ref.music["volume_db"]), 0.0, fade_out_s=0.12)
    spec = segment.SegmentSpec("hookswap", clip.video, tl.make_pieces(kept, [0.0, d], 0.0, d), str(final), 0.0, d, dialogues, [], mix,
                               str(Path(font_path).parent), ref.framing)
    with watch.step("hook_render"):
        ts, wav = segment.render_segment(spec, work / "hook", work)
    ext = segment.caption_extents(dialogues, d, work)
    _, hit, n = align.coverage([tl.Word(h.text, tl.to_out(h.start, kept), tl.to_out(h.end, kept)) for h in heard],
                               [tl.Word(w.text, w.start, w.end) for w in words])
    return HookSeg(str(ts), str(wav), d, ext, hit, n, round(word_err, 4))


def verify_join(variant: str, ref: BaseRef, cut_s: float) -> dict:
    """Checks on the finished variant around the cut at `cut_s`. Every value is reported; `ok` needs all of them to pass."""
    import numpy as np

    out: dict = {}
    rate = 48000
    x = decode_audio(variant, rate=rate, start=max(0.0, cut_s - 0.3), dur=0.6)
    c = int(min(cut_s, 0.3) * rate)
    near = x[max(0, c - rate // 100): c + rate // 100]                 # +-10 ms
    step = np.abs(np.diff(x[max(0, c - rate // 200): c + rate // 200]))  # sample-to-sample jumps, +-5 ms
    pre, post = x[max(0, c - 2400): c], x[c: c + 2400]                  # 50 ms before and after
    db = lambda a: round(float(20 * np.log10(np.sqrt(np.mean(a ** 2)) + 1e-9)), 1) if a.size else None  # noqa: E731
    out["audio"] = {"peak_10ms": round(float(np.max(np.abs(near))), 4) if near.size else 0.0,
                    "max_step_5ms": round(float(step.max()), 4) if step.size else 0.0,
                    "rms_db_before": db(pre), "rms_db_after": db(post),
                    "zero_crossings_10ms": int(np.sum(np.signbit(near[1:]) != np.signbit(near[:-1]))) if near.size > 1 else 0}
    out["audio"]["ok"] = out["audio"]["peak_10ms"] < 0.03 and out["audio"]["max_step_5ms"] < 0.02
    start = max(0.0, cut_s - 0.5)
    done = subprocess.run([need("ffmpeg"), "-nostdin", "-hide_banner", "-ss", f"{start:.3f}", "-t", "1.0", "-i", variant, "-an", "-vf",
                           "blackdetect=d=0.04:pix_th=0.08,freezedetect=n=-55dB:d=0.35", "-f", "null", "-"],
                          capture_output=True, timeout=120)
    log = done.stderr.decode("utf-8", "replace")
    out["video"] = {"black_frames": "black_start" in log, "frozen": "freeze_start" in log}
    out["video"]["ok"] = not out["video"]["black_frames"] and not out["video"]["frozen"]
    hv, hb = segment.packet_hashes(variant, "v"), segment.packet_hashes(ref.base_mp4, "v")
    n = ref.body_video_packets
    out["body"] = {"video_packets": n, "video_identical": n > 0 and hv[-n:] == hb[-n:]}
    # body audio: decode the same stretch from both files and compare (AAC is re-encoded, PCM is identical)
    a = decode_audio(variant, rate=rate, start=cut_s + 0.15, dur=ref.body_s - 0.4)
    b = decode_audio(ref.base_mp4, rate=rate, start=ref.hook_end_s + 0.15, dur=ref.body_s - 0.4)
    m = min(a.size, b.size)
    err = float(np.sqrt(np.mean((a[:m] - b[:m]) ** 2)) / (np.sqrt(np.mean(b[:m] ** 2)) + 1e-9)) if m else 1.0
    out["body"]["audio_diff_db"] = round(20 * float(np.log10(err + 1e-9)), 1)
    out["body"]["ok"] = out["body"]["video_identical"] and out["body"]["audio_diff_db"] < -20
    out["ok"] = out["audio"]["ok"] and out["video"]["ok"] and out["body"]["ok"]
    return out


def make_variant(clip: HookClip, ref: BaseRef, work: str | Path, out_mp4: str | Path) -> dict:
    """One variant: hook segment + stream-copied body, then gates and join checks. Returns a record for the store."""
    watch = Stopwatch()
    work = Path(work)
    seg = build_hook_segment(clip, ref, work, watch)
    with watch.step("assemble"):
        segment.assemble([(seg.ts, seg.wav), (ref.body_ts, ref.body_wav)], out_mp4, workdir=work,
                         comment=safe.LABEL_TEXT if ref.ai_label else "")
    with watch.step("checks"):
        kinds = [n["kind"] for n in ref.notices]
        ext = {k: _merge(seg.extents.get(k), ref.extents.get(k)) for k in ("caption", "label", *kinds)}
        hit, heard = seg.cov_hit + ref.body_cov.get("hit", 0), seg.cov_heard + ref.body_cov.get("heard", 0)
        m = measure_file(out_mp4, ext, hit / heard if heard else 1.0, ref.ai_label, None, kinds)
        report = gates.evaluate(m)
        report["measured"] = {"audio": m["audio"], "captions": {**m["captions"], "words_heard": heard, "words_matched": hit}}
        join = verify_join(str(out_mp4), ref, seg.duration_s)
    ok = report["ok"] and join["ok"]
    return {"ok": ok, "gates": report, "join": join, "hook_s": seg.duration_s, "duration_s": probe(out_mp4).duration_s,
            "hook_wer": seg.wer, "ai_label": ref.ai_label, "timings": watch.total(), "bytes": Path(out_mp4).stat().st_size}


def _merge(a, b):
    boxes = [x for x in (a, b) if x]
    return [min(x[0] for x in boxes), min(x[1] for x in boxes), max(x[2] for x in boxes), max(x[3] for x in boxes)] if boxes else None


# ------------------------------------------------------------------- stores: where variants and their state live ----------------

class DirStore:
    """Variants in a folder with an index.json: enough for resumable runs on plain files (CI, development)."""

    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.index_path = self.root / "index.json"

    def existing(self) -> list[dict]:
        return json.loads(self.index_path.read_text()) if self.index_path.exists() else []

    def path_for(self, letter: str) -> Path:
        return self.root / f"variant_{letter}.mp4"

    def _save(self, rows: list[dict]) -> None:
        self.index_path.write_text(json.dumps(rows, indent=1))

    def done(self, p: variantlog.Plan, record: dict) -> None:
        rows = [r for r in self.existing() if r["hook_id"] != p.hook_id]
        self._save(rows + [{"hook_id": p.hook_id, "letter": p.letter, "state": "done", "record": record}])

    def failed(self, p: variantlog.Plan, error: str) -> None:
        rows = [r for r in self.existing() if r["hook_id"] != p.hook_id]
        self._save(rows + [{"hook_id": p.hook_id, "letter": p.letter, "state": "failed", "error": error}])


def make_variants(ref: BaseRef, clips: list[HookClip], store, work: str | Path, *, limit: int = variantlog.MAX_VARIANTS,
                  pace=None) -> dict:
    """Make every variant that is not done yet. A failure is recorded and the loop goes on. Returns a summary."""
    work = Path(work)
    by_id = {c.hook_id: c for c in clips[:limit]}
    todo, dropped = variantlog.plan(list(by_id), store.existing())
    made, failed, skipped = [], [], len(by_id) - len(todo) - len(dropped)
    for p in todo:
        clip = by_id[p.hook_id]
        try:
            out = store.path_for(p.letter)
            rec = make_variant(clip, ref, work / f"v_{p.letter}", out)
            if not rec["ok"]:
                raise MediaError("variant failed checks: " + ", ".join(rec["gates"]["failed"] + [k for k in ("audio", "video", "body") if not rec["join"][k]["ok"]]))
            store.done(p, rec)
            made.append(p.letter)
        except Exception as exc:  # noqa: BLE001 - one bad variant must not stop the others
            store.failed(p, type(exc).__name__ + ": " + str(exc)[:200])
            failed.append({"letter": p.letter, "error_class": type(exc).__name__, "error": str(exc)[:200]})
        if pace:
            pace(p)
    return {"made": made, "made_failed": failed, "failed": failed, "skipped_done": skipped, "dropped_over_20": dropped, **variantlog.summary(store.existing())}


# ------------------------------------------------------------------- job handler ----------------------------------------------------

class DbStore:
    """Variants as rows of the `variants` table, files in the storage plug-in."""

    def __init__(self, ctx, video_id: int, storage, tmp: Path):
        self.ctx, self.video_id, self.storage, self.tmp = ctx, video_id, storage, tmp
        self.ai_label = True
        self.spec_test = False

    def existing(self) -> list[dict]:
        rows = self.ctx.conn.execute("select hook_id, letter, state from variants where video_id=%s and letter is not null", (self.video_id,)).fetchall()
        return [dict(r) for r in rows]

    def path_for(self, letter: str) -> Path:
        return self.tmp / f"variant_{letter}.mp4"

    def done(self, p: variantlog.Plan, record: dict) -> None:
        key = f"profiles/{self.ctx.profile_id}/variants/{self.video_id}-{p.letter}.mp4"
        uri = self.storage.put(key, self.path_for(p.letter).read_bytes())
        meta = {k: record[k] for k in ("join", "hook_s", "duration_s", "hook_wer", "timings", "bytes")}
        meta["media_key"] = self.storage.media_key(key)
        meta["storage_key"] = key
        meta["spec_test"] = self.spec_test
        if uri.startswith(("http://", "https://")):
            meta["media_url"] = uri
        self.ctx.conn.execute("delete from variants where video_id=%s and hook_id=%s and state='failed'", (self.video_id, p.hook_id))
        self.ctx.insert("variants", video_id=self.video_id, hook_id=p.hook_id, label=variantlog.label(p.letter), letter=p.letter,
                        storage_uri=uri, state="done", ai_label=record["ai_label"], gates=record["gates"], gates_ok=record["ok"], meta=meta)

    def failed(self, p: variantlog.Plan, error: str) -> None:
        self.ctx.conn.execute("delete from variants where video_id=%s and hook_id=%s", (self.video_id, p.hook_id))
        self.ctx.insert("variants", video_id=self.video_id, hook_id=p.hook_id, label=variantlog.label(p.letter), letter=p.letter,
                        state="failed", error=error[:300])


def _write(root: Path, name: str, data: bytes) -> str:
    p = root / name
    p.write_bytes(data)
    return str(p)


def variant_hooks(conn, profile_id: int, batch_key: str, script_hook_id: int | None, n: int) -> list[dict]:
    """The approved hooks that become this base video's variants (its own hook excluded), oldest first. Used by the
    Creators stage (to film their clips) and by the Hook swapper (to make the variants), so both pick the same hooks.
    A review-quote hook is spoken without its demo label, as in the scripts."""
    from .scripts import _clean_quote_hook, _norm
    rows = conn.execute(
        "select id, text, quote from hooks where profile_id=%s and batch_key=%s and status='approved' order by id",
        (profile_id, batch_key)).fetchall()
    seen = {_norm(r["text"]) for r in rows if r["id"] == script_hook_id}
    out = []
    for r in rows:
        key = _norm(r["text"])
        if r["id"] == script_hook_id or key in seen:      # two rewrites can land on the same words: one variant per text
            continue
        seen.add(key)
        out.append({"id": r["id"], "text": _clean_quote_hook(r["quote"]) if r["quote"] else r["text"]})
        if len(out) >= min(int(n), variantlog.MAX_VARIANTS):
            break
    return out


@handler("variants.make", "variants")
def make(ctx, payload):
    video = ctx.conn.execute("select * from videos where id=%s", (payload["video_id"],)).fetchone()
    script = ctx.conn.execute("select hook_id from scripts where id=%s", (video["script_id"],)).fetchone()
    hooks = variant_hooks(ctx.conn, ctx.profile_id, payload["batch_key"], script["hook_id"], payload.get("variants", 20))
    if payload.get("variant_hook_ids") is not None:   # Creators filmed only these hooks: the others get no variant
        keep = {int(h) for h in payload["variant_hook_ids"]}
        hooks = [h for h in hooks if h["id"] in keep]
    store = ctx.plugins.storage
    render = ctx.plugins.render
    if getattr(render, "name", "stub") == "stub":
        return _make_stub(ctx, payload, video, hooks, store, render)

    import tempfile

    meta = video["meta"]
    with tempfile.TemporaryDirectory(prefix="hk-var-") as tmp:
        root = Path(tmp)
        ref = BaseRef(_write(root, "base.mp4", store.read_uri(video["storage_uri"])),
                      _write(root, "body.ts", store.read_uri(meta["body_uri"])),
                      _write(root, "body.wav", store.read_uri(meta["body_wav_uri"])),
                      meta["hook_end_s"], meta["hook_tail_s"], float(video["duration_s"]), video["ai_label"], meta["label_position"],
                      _music_local(meta["music"], store, root), meta.get("extents", {}), meta.get("body_cov", {}),
                      meta["body_video_packets"], meta.get("vocab", ""), tuple(meta["framing"]) if meta.get("framing") else None,
                      tuple(meta.get("notices") or ()))
        clips = _hook_clips(ctx, payload, hooks, video, root)
        db = DbStore(ctx, video["id"], store, root)
        db.spec_test = bool(meta.get("spec_test"))
        summary = make_variants(ref, clips, db, root / "work", limit=len(hooks))
        summary["failed_detail"] = list(summary.get("made_failed") or [])
        ctx.log("Hook swapper", f"1 video, {summary['done']} hooks done, {summary['failed']} failed")
    if summary["failed"]:
        why = "; ".join(f"{f['letter']}: {f.get('error_class')} {f.get('error', '')}" for f in summary["failed_detail"])[:600]
        raise MediaError(f"{summary['failed']} variants failed ({why}); the {summary['done']} finished ones are kept and will not be redone")
    if _stops_here(ctx, video):
        return {"variants": summary["done"], "spec_test": True, "publishing": "never (spec test)"}
    ctx.next_job("publishing.queue", {"video_id": video["id"]}, str(video["id"]))
    return {"variants": summary["done"]}


def _stops_here(ctx, video) -> bool:
    """A spec-test profile's chain ends after the variants: nothing is queued for publishing (the adapter guard would
    refuse it anyway, see platforms/guard.require_not_spec_test)."""
    from ..brands import is_spec_test
    if (video.get("meta") or {}).get("spec_test") or is_spec_test(ctx.conn, ctx.profile_id):
        ctx.log("Scheduler", "spec test: never scheduled, published or advertised; the chain stops after the variants")
        return True
    return False


def _music_local(note: dict, store, root: Path) -> dict:
    """The brand's own track, fetched from storage, when music is on."""
    if note.get("music") != "on" or not note.get("key"):
        return note
    return {**note, "path": _write(root, "music" + Path(note["key"]).suffix, store.read_uri(note["key"]))}


def _hook_clips(ctx, payload, hooks, video, root: Path) -> list[HookClip]:
    """Presenter + voice clip per hook: from the payload (already made), else from the voice and avatar plug-ins (the M3 contract:
    voice.synthesize -> wav bytes, avatar.render -> mp4 bytes)."""
    store = ctx.plugins.storage
    given = payload.get("hook_clips", {})
    clips = []
    for h in hooks:
        c = given.get(str(h["id"]))
        if c:
            v = _write(root, f"hook{h['id']}.mp4", store.read_uri(c["video_uri"]))
            a = _write(root, f"hook{h['id']}.wav", store.read_uri(c["audio_uri"]))
        else:   # not filmed by Creators: same presenter, same cast voice
            av = ctx.conn.execute("select external_id, meta from avatars where id=%s", (payload.get("avatar_id") or video["avatar_id"],)).fetchone()
            presenter = av["external_id"] if av else "default"
            voice_id = payload.get("voice_id") or ctx.plugins.voice.cast_voice(presenter, (av["meta"] or {}).get("voice_group") if av else None)["id"]
            voice = ctx.plugins.voice.synthesize(h["text"], voice_id)
            face = ctx.plugins.avatar.render(presenter, voice, h["text"])
            a = _write(root, f"hook{h['id']}.wav", voice.data)
            v = _write(root, f"hook{h['id']}.mp4", face.data)
        clips.append(HookClip(h["id"], h["text"], v, a))
    return clips


def _make_stub(ctx, payload, video, hooks, store, render):
    base = Media(store.read_uri(video["storage_uri"]), float(video["duration_s"]))
    have = {r["label"] for r in ctx.conn.execute("select label from variants where video_id=%s", (video["id"],)).fetchall()}
    for i, h in enumerate(hooks):
        letter = variantlog.LETTERS[i]
        label = variantlog.label(letter)
        if label in have:
            continue
        v = render.swap_hook(base, h["text"], label)
        uri = store.put(f"profiles/{ctx.profile_id}/variants/{video['id']}-{i}.bin", v.data)
        ctx.insert("variants", video_id=video["id"], hook_id=h["id"], label=label, letter=letter, storage_uri=uri, ai_label=video["ai_label"])
    ctx.log("Hook swapper", f"1 video, {len(hooks)} hooks")
    if _stops_here(ctx, video):
        return {"variants": len(hooks), "spec_test": True, "publishing": "never (spec test)"}
    ctx.next_job("publishing.queue", {"video_id": video["id"]}, str(video["id"]))
    return {"variants": len(hooks)}
