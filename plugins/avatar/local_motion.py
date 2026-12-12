"""Talking presenter WITH head motion, blinks and expression, on the machine the worker runs on (a GitHub Actions CPU
runner): no Modal, no GPU, $0. HOOKYARD_AVATAR=local_motion, or `auto` (which prefers this route when Modal is not used,
and falls back to local_musetalk when this engine cannot run: package or weights missing, or HOOKYARD_AVATAR_FREE=musetalk).

Why: the MuseTalk route redraws only the mouth of one still portrait, so the presenter looks like "a photo with the
mouth barely moving". This route animates the whole head from the voice (gpu/motion_local.py: Ampixa talkinghead,
Apache-2.0, a distilled Ditto + LivePortrait): head turns and nods, blinks, brows and cheeks, and a mouth that opens
clearly with the speech. Shoulders and background stay still (the face crop is pasted back with a feathered mask).

- Faces: the same synthetic presenters as the MuseTalk route (assets/presenters/<id>.png + .json), cropped to 9:16.
- Seamless chunks: Creators (or make-video's film jobs) tell the plug-in the whole voice track and where each body chunk
  starts (`set_timeline`), so every chunk is a piece of ONE motion timeline and the joins do not jump. Hook clips
  (alternative first lines) get their own motion.
- Settings: HOOKYARD_MOTION_RENDERER = full (default: sharper, about 3x the compute) | realtime; HOOKYARD_MOTION_HEAD (head-motion strength, 1.0);
  HOOKYARD_MOTION_GESTURES = auto (speech-rhythm nods and tilts, default) | none; HOOKYARD_MOTION_WEIGHTS (default
  ~/hk-models/talkinghead); HOOKYARD_MOTION_DOWNLOAD=1 downloads missing weights from Hugging Face.
- Cost: no money. Runner time per call in `usage()` (runner_minutes), booked by Creators on cost_ledger with amount 0.
  Speed for estimates: HOOKYARD_LOCAL_S_PER_S / HOOKYARD_LOCAL_LOAD_S (measured on the runner, see docs/PROGRESS.md).
- Lip-sync score: the same free proxy as the MuseTalk route (ci/m3_sync_score.py), named in the result.
Every clip carries ai_generated_presenter=true in its MP4 metadata and in Media.meta.
"""
from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path

from hookyard_engine.slots import Media
from plugins.avatar import local_musetalk as lm

DEFAULT_SEED = 7


def available() -> tuple[bool, str]:
    """Can this engine run here? (package importable and weights present, or allowed to download them)"""
    try:
        import ampixa_talkinghead  # noqa: F401
        import torch  # noqa: F401
    except Exception as exc:  # noqa: BLE001 - any import failure means "use the fallback"
        return False, f"talkinghead package not importable ({type(exc).__name__})"
    from gpu import motion_local as ml
    renderer = (os.environ.get("HOOKYARD_MOTION_RENDERER") or "full").strip().lower()
    if renderer not in ml.RENDERERS:
        return False, f"unknown HOOKYARD_MOTION_RENDERER {renderer!r}"
    if ml.weights_present(ml.default_weights(), (renderer,)) or os.environ.get("HOOKYARD_MOTION_DOWNLOAD") == "1":
        return True, "talkinghead package and weights present"
    return False, f"talkinghead weights missing under {ml.default_weights()}"


class Plugin(lm.Plugin):
    name = "local_motion"
    renders_mp4 = True
    paid = False

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._eng = None
        self._timeline_src: tuple[bytes, dict[str, tuple[float, float]]] | None = None

    # ------------------------------------------------------------------ config
    def renderer(self) -> str:
        return (os.environ.get("HOOKYARD_MOTION_RENDERER") or "full").strip().lower()

    def decoder(self) -> str:                      # kept for callers that print the MuseTalk decoder
        return self.renderer()

    def engine(self) -> str:
        """Part of the clip cache key: clips of another engine or renderer are never mixed in."""
        return f"talkinghead-local-{self.renderer()}"

    def speed(self) -> tuple[float, float]:
        return lm._f("HOOKYARD_LOCAL_S_PER_S", 110.0), lm._f("HOOKYARD_LOCAL_LOAD_S", 30.0)

    # ------------------------------------------------------------------ engine
    def _engine(self):
        if self._eng is None:
            from gpu import motion_local as ml
            w = ml.default_weights()
            if not ml.weights_present(w, (self.renderer(),)) and os.environ.get("HOOKYARD_MOTION_DOWNLOAD") == "1":
                ml.ensure_weights(w, (self.renderer(),))
            self._eng = ml.MotionCPU(w, renderer=self.renderer()).load()
        return self._eng

    @property
    def _mt(self):                                 # make_video.py reads av._mt.load_s
        return self._eng

    @_mt.setter
    def _mt(self, value):
        self._eng = value

    def set_timeline(self, voice_wav: bytes, chunks: dict[str, tuple[float, float]]) -> None:
        """The whole voice track and {clip key: (start_s, end_s)} of the body chunks cut from it: those clips are
        filmed as pieces of one motion timeline (no jump at the joins). Other keys (hook reads) get their own motion."""
        self._timeline_src = (voice_wav, dict(chunks))

    # ------------------------------------------------------------------ rendering
    def render_file(self, avatar_id: str, wav_path: str, out_path: str, seed: int = DEFAULT_SEED,
                    voice_wav: str | None = None, start_s: float | None = None) -> dict:
        """Film one clip from a wav file into out_path. With voice_wav + start_s the clip is the piece of the whole
        voice track's motion that starts at start_s (seamless body chunks). Returns the engine's timings."""
        eng = self._engine()
        frame = self.still(avatar_id)
        tl = eng.plan(frame, voice_wav, seed) if voice_wav and start_s is not None else None
        meta = {"model": "Ampixa talkinghead (Ditto + LivePortrait derived)", "licence": "Apache-2.0 (code and weights)",
                "presenter_id": avatar_id, "synthetic_face": True, "engine": self.engine(), "route": "local CPU (no Modal)",
                "seed": seed}
        r = eng.render(frame, wav_path, out_path, meta=meta, seed=seed, timeline=tl, start_s=start_s or 0.0)
        r["timings"]["timeline_motion_s"] = tl.motion_s if tl else None
        return r

    def render_many(self, avatar_id: str, jobs: list[tuple[str, Media, str]], on_done=None) -> dict[str, Media]:
        out: dict[str, Media] = {}
        if not jobs:
            return out
        t0 = time.time()
        timings = []
        try:
            with tempfile.TemporaryDirectory(prefix="hk-lmo-") as d:
                voice = None
                spans = {}
                if self._timeline_src:
                    voice = os.path.join(d, "voice.wav")
                    Path(voice).write_bytes(self._timeline_src[0])
                    spans = self._timeline_src[1]
                for key, audio, _text in jobs:
                    if audio.mime != "audio/wav":
                        raise ValueError("local_motion needs WAV voice tracks (use a real voice plug-in, e.g. kokoro)")
                    wav, mp4 = os.path.join(d, f"{key}.wav"), os.path.join(d, f"{key}.mp4")
                    Path(wav).write_bytes(audio.data)
                    span = spans.get(key)
                    r = self.render_file(avatar_id, wav, mp4, voice_wav=voice if span else None,
                                         start_s=span[0] if span else None)
                    media = Media(Path(mp4).read_bytes(), duration_s=r["duration_s"], mime="video/mp4",
                                  meta={"ai_generated_presenter": True, "presenter_id": avatar_id, "engine": self.engine(),
                                        "device": "cpu", "route": "local", "timings": r["timings"],
                                        "timeline": bool(span)})
                    out[key] = media
                    timings.append({"key": key, "footage_s": r["duration_s"], "render_s": r["timings"]["render_s"]})
                    if on_done:
                        on_done(key, media)
        finally:
            wall = time.time() - t0
            self._usage.append({"seconds": round(wall, 1), "usd": 0.0, "gpu": None, "cores": os.cpu_count(),
                                "runner_minutes": round(wall / 60.0, 2), "clips": len(jobs), "done": len(out),
                                "footage_s": round(sum(a.duration_s for _, a, _ in jobs), 3), "arrivals": timings,
                                "what": f"local_motion ({self.renderer()} renderer) x{len(jobs)} on {os.cpu_count()} CPUs"})
        return out
