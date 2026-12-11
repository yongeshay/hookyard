"""Talking presenter on the machine the worker runs on (a GitHub Actions CPU runner): MuseTalk 1.5 in-process, no Modal,
no GPU, $0. HOOKYARD_AVATAR=local_musetalk (or `auto`, which picks this route whenever Modal is not allowed).

- Faces: the synthetic presenters in assets/presenters/<id>.png with their <id>.json (made once by ci/make_portrait.py;
  generated adults who do not exist). The portrait is cropped to 9:16 and filmed at its own resolution.
- Engine: gpu/musetalk_local.py (MuseTalk 1.5, MediaPipe face boxes instead of DWPose/S3FD, reference latents and blend
  mask computed once per clip). Decoder: HOOKYARD_MUSETALK_DECODER = taesd (default here: about 3x cheaper per frame)
  | full (upstream sd-vae-ft-mse decoder).
- Weights: HOOKYARD_MUSETALK_WEIGHTS (default ~/hk-models/musetalk; the workflows restore it from actions/cache);
  HOOKYARD_MUSETALK_DOWNLOAD=1 lets the plug-in download missing weights from Hugging Face.
- Cost: no money. Runner time is recorded per call (`usage()`: seconds, runner_minutes, footage) so Creators can book it
  on cost_ledger with amount 0 and the minutes in the note. Speed for estimates: HOOKYARD_LOCAL_S_PER_S (compute seconds
  per second of footage, measured on the runner) and HOOKYARD_LOCAL_LOAD_S.
- Lip-sync score: the free proxy from ci/m3_sync_score.py (mouth opening vs loudness, MediaPipe), named in the result.
Every clip carries ai_generated_presenter=true in its MP4 metadata and in Media.meta.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

from hookyard_engine.slots import Avatar, Media

ROOT = Path(__file__).resolve().parents[2]
PRESENTERS = ROOT / "assets" / "presenters"
DEFAULT_DECODER = "taesd"


def gallery() -> list[dict]:
    """Presenters with a portrait on disk, in id order."""
    out = []
    for j in sorted(PRESENTERS.glob("*.json")):
        meta = json.loads(j.read_text())
        if (PRESENTERS / f"{meta['id']}.png").exists() and meta.get("synthetic") and meta.get("adult"):
            out.append(meta)
    return out


def still_916(png: Path):
    """The portrait as a BGR array cropped (centred) to exactly 9:16 with even sides."""
    import cv2
    img = cv2.imread(str(png))
    if img is None:
        raise FileNotFoundError(png)
    h, w = img.shape[:2]
    if w / h > 9 / 16:
        nw = int(h * 9 / 16) // 2 * 2
        x = (w - nw) // 2
        img = img[:, x:x + nw]
    else:
        nh = int(w * 16 / 9) // 2 * 2
        y = (h - nh) // 2
        img = img[y:y + nh]
    h, w = img.shape[:2]
    return img[: h // 2 * 2, : w // 2 * 2].copy()


def _f(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name) or default)
    except ValueError:
        return default


class Plugin(Avatar):
    name = "local_musetalk"
    renders_mp4 = True
    paid = False

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._usage: list[dict] = []
        self._mt = None
        self._prepared: dict[str, tuple] = {}

    # ------------------------------------------------------------------ config
    def list_avatars(self) -> list[dict]:
        return [{"id": p["id"], "name": p["name"], "voice_group": p["voice_group"]} for p in gallery()]

    def decoder(self) -> str:
        return (os.environ.get("HOOKYARD_MUSETALK_DECODER") or DEFAULT_DECODER).strip().lower()

    def engine(self) -> str:
        """Part of the clip cache key: clips of another decoder are never mixed in."""
        return f"musetalk-local-{self.decoder()}"

    def speed(self) -> tuple[float, float]:
        return _f("HOOKYARD_LOCAL_S_PER_S", 60.0), _f("HOOKYARD_LOCAL_LOAD_S", 40.0)

    def estimate_usd(self, footage_s: list[float]) -> float:
        return 0.0

    def estimate_runner_minutes(self, footage_s: list[float]) -> float:
        s_per_s, load = self.speed()
        return round((load + s_per_s * sum(footage_s)) / 60.0, 1)

    def usage(self) -> list[dict]:
        return list(self._usage)

    # ------------------------------------------------------------------ engine
    def _engine(self):
        if self._mt is None:
            from gpu import musetalk_local as ml
            repo, weights = ml.default_paths()
            if not ml.weights_present(weights) and os.environ.get("HOOKYARD_MUSETALK_DOWNLOAD") == "1":
                ml.ensure_weights(weights)
            self._mt = ml.MuseTalkCPU(repo, weights, decoder=self.decoder()).load()
        return self._mt

    def still(self, avatar_id: str):
        png = PRESENTERS / f"{avatar_id}.png"
        if not png.exists():
            raise FileNotFoundError(f"no portrait for presenter {avatar_id!r} in assets/presenters")
        return still_916(png)

    # ------------------------------------------------------------------ rendering
    def render(self, avatar_id: str, audio: Media, script: str) -> Media:
        return self.render_many(avatar_id, [("one", audio, script)])["one"]

    def render_file(self, avatar_id: str, wav_path: str, out_path: str, seed: int = 7) -> dict:
        """Film one clip from a wav file into out_path. Returns the engine's timings."""
        mt = self._engine()
        if avatar_id not in self._prepared:
            frame = self.still(avatar_id)
            self._prepared[avatar_id] = (frame, mt.prepare(frame))
        frame, prep = self._prepared[avatar_id]
        meta = {"model": "MuseTalk 1.5", "licence": "MIT", "presenter_id": avatar_id, "synthetic_face": True,
                "engine": self.engine(), "route": "local CPU (no Modal)"}
        return mt.render(frame, wav_path, out_path, meta=meta, seed=seed, prepared=prep)

    def render_many(self, avatar_id: str, jobs: list[tuple[str, Media, str]], on_done=None) -> dict[str, Media]:
        out: dict[str, Media] = {}
        if not jobs:
            return out
        t0 = time.time()
        timings = []
        try:
            for key, audio, _text in jobs:
                if audio.mime != "audio/wav":
                    raise ValueError("local_musetalk needs WAV voice tracks (use a real voice plug-in, e.g. kokoro)")
                with tempfile.TemporaryDirectory(prefix="hk-lm-") as d:
                    wav, mp4 = os.path.join(d, "in.wav"), os.path.join(d, "out.mp4")
                    Path(wav).write_bytes(audio.data)
                    r = self.render_file(avatar_id, wav, mp4)
                    data = Path(mp4).read_bytes()
                media = Media(data, duration_s=r["duration_s"], mime="video/mp4",
                              meta={"ai_generated_presenter": True, "presenter_id": avatar_id, "engine": self.engine(),
                                    "device": "cpu", "route": "local", "timings": r["timings"]})
                out[key] = media
                timings.append({"key": key, "footage_s": r["duration_s"], "render_s": r["timings"]["render_s"]})
                if on_done:
                    on_done(key, media)
        finally:
            wall = time.time() - t0
            self._usage.append({"seconds": round(wall, 1), "usd": 0.0, "gpu": None, "cores": os.cpu_count(),
                                "runner_minutes": round(wall / 60.0, 2), "clips": len(jobs), "done": len(out),
                                "footage_s": round(sum(a.duration_s for _, a, _ in jobs), 3), "arrivals": timings,
                                "what": f"local_musetalk ({self.decoder()} decoder) x{len(jobs)} on {os.cpu_count()} CPUs"})
        return out

    # ------------------------------------------------------------------ lip-sync score (free proxy)
    def sync_score(self, mp4: bytes) -> dict | None:
        """Mouth opening vs voice loudness (ci/m3_sync_score.py), a weak proxy; never raises."""
        try:
            sys.path.insert(0, str(ROOT / "ci"))
            from m3_sync_score import score_video
            with tempfile.TemporaryDirectory() as d:
                p = os.path.join(d, "clip.mp4")
                Path(p).write_bytes(mp4)
                r = score_video(p)
            r["method_name"] = "proxy: mouth-opening vs loudness correlation (MediaPipe), not SyncNet"
            return r
        except Exception as exc:  # noqa: BLE001 - measurement only
            return {"error": type(exc).__name__, "method_name": "proxy (failed)"}
