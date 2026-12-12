"""Talking presenter with head motion, blinks and expression, in-process on a CPU (no Modal, no GPU): portrait + WAV in,
9:16 MP4 out. Used by the `local_motion` avatar plug-in on GitHub Actions runners.

Engine: Ampixa talkinghead (Apache-2.0, https://github.com/Ampixa/talkinghead, pinned below), a distilled derivative of
Ditto (Ant Group, Apache-2.0) with LivePortrait's appearance / motion extractors, warp, decoder and stitching (MIT).
Per clip: the voice -> audio features (distilled HuBERT student) -> a one-step motion model (distilled Ditto LMDM) that
outputs, per 25 fps frame, head pose, expression (incl. mouth) and eye state of the photo's 3D implicit keypoints ->
blink schedule, speech-rhythm nods / tilts ("gestures") and stitching -> warp of the photo's feature volume and decode
to a 512 px face crop -> pasted back into the portrait (feathered mask), so shoulders and background stay put.
The face crop and eye state come from MediaPipe's face landmarker (Apache-2.0); no InsightFace anywhere.

Renderer: "realtime" (default here: slim warp + 2x channel-pruned decoder, about 3x cheaper per frame on a CPU) or
"full" (Ditto's original SPADE decoder; sharper, about 3x the cost). HOOKYARD_MOTION_RENDERER.

Seamless chunks: the motion of a body chunk is computed from the WHOLE voice track (`plan()`), deterministically from
the seed, and the chunk renders only its own frames of that one timeline (`render(..., timeline=, start_s=)`). Every
film job recomputes the same timeline (the motion step is cheap next to rendering), so a body split over parallel jobs
joins without a jump in head pose, expression or blink state at the cuts. A clip without a timeline (an alternative
hook read) gets its own motion.

Weights: Hugging Face `ampixa/talkinghead` at a pinned revision (about 170 MB for the realtime renderer, 250 MB with
the full one), downloaded into HOOKYARD_MOTION_WEIGHTS (default ~/hk-models/talkinghead) by `ensure_weights()`.
"""
from __future__ import annotations

import hashlib
import math
import os
import random
import tempfile
import time

import numpy as np

PKG_REPO = "https://github.com/Ampixa/talkinghead"
PKG_COMMIT = "973b8d41c6bdc8f464608cd76da53d8da4c2dbbe"
PKG_PIP = f"ampixa-talkinghead @ git+{PKG_REPO}.git@{PKG_COMMIT}"
HF_REPO, HF_REVISION = "ampixa/talkinghead", "4b65dd2b5df7c69264302a086d09dd999f26a185"
COMMON = ["common/appearance_extractor.pth", "common/defaults.json", "common/defaults.npz", "common/face_landmarker.task",
          "common/hubert_student.pt", "common/lmdm_student.pt", "common/motion_extractor.pth", "common/stitch_network.pth"]
RENDERER_FILES = {"realtime": ["realtime/renderer.pt"], "full": ["full/decoder.pth", "full/warp_student.pt"]}
RENDERERS = tuple(RENDERER_FILES)
FPS = 25


def default_weights() -> str:
    return os.environ.get("HOOKYARD_MOTION_WEIGHTS") or os.path.join(os.path.expanduser("~"), "hk-models", "talkinghead")


def weight_files(renderers=RENDERERS) -> list[str]:
    return COMMON + [f for r in renderers for f in RENDERER_FILES[r]]


def weights_present(weights: str, renderers=("realtime",)) -> bool:
    return all(os.path.exists(os.path.join(weights, f)) for f in weight_files(renderers))


def ensure_weights(weights: str, renderers=("realtime",)) -> dict:
    """Download what is missing from Hugging Face at the pinned revision (no token). Plain HTTPS downloads (the Xet
    transfer protocol is switched off: it needs another host that a locked-down network may not allow)."""
    t = time.time()
    missing = [f for f in weight_files(renderers) if not os.path.exists(os.path.join(weights, f))]
    if missing:
        os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
        from huggingface_hub import snapshot_download
        snapshot_download(HF_REPO, revision=HF_REVISION, allow_patterns=missing + ["MANIFEST.json", "LICENSE", "NOTICE"],
                          local_dir=weights)
    return {"downloaded": missing, "seconds": round(time.time() - t, 1)}


def frame_count(duration_s: float) -> int:
    """Frames for this much audio, the same rule as the MuseTalk route (floor(seconds * fps)), so the clip lengths the
    edit stage checks match whichever engine filmed them."""
    return int(math.floor(duration_s * FPS + 1e-6))


def _wav_seconds(path: str) -> float:
    import soundfile as sf
    info = sf.info(path)
    return info.frames / float(info.samplerate)


def _sha(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()[:16]


class Timeline:
    """Per-frame keypoints (source, driven) for one voice track: the whole motion of a clip or of a whole body."""

    def __init__(self, kps: list[tuple[np.ndarray, np.ndarray]], seconds: float, key: str, motion_s: float):
        self.kps, self.seconds, self.key, self.motion_s = kps, seconds, key, motion_s

    def __len__(self):
        return len(self.kps)

    def frames(self, start_s: float, n: int) -> list[tuple[np.ndarray, np.ndarray]]:
        f0 = int(round(start_s * FPS))
        out = self.kps[f0:f0 + n]
        while len(out) < n:                        # the last frame of a track may fall just past the motion's end
            out.append(out[-1] if out else self.kps[-1])
        return out


class MotionCPU:
    """Loads once (about 200 MB of weights), then renders any number of clips of any number of portraits."""

    def __init__(self, weights: str | None = None, renderer: str | None = None, threads: int | None = None,
                 head_motion: float | None = None, gestures: str | None = None, emotion=None):
        self.weights = weights or default_weights()
        self.renderer = (renderer or os.environ.get("HOOKYARD_MOTION_RENDERER") or "realtime").strip().lower()
        if self.renderer not in RENDERERS:
            raise ValueError(f"renderer must be one of {RENDERERS}, not {self.renderer!r}")
        self.threads = int(threads or os.environ.get("HOOKYARD_MOTION_THREADS") or os.cpu_count() or 2)
        self.head_motion = float(head_motion if head_motion is not None else os.environ.get("HOOKYARD_MOTION_HEAD") or 1.0)
        self.gestures = (gestures or os.environ.get("HOOKYARD_MOTION_GESTURES") or "auto").strip().lower()
        self.emotion = emotion
        self._avatars: dict[str, object] = {}
        self._timelines: dict[str, Timeline] = {}
        self._render = None
        self._loaded = False
        self.load_s = None

    # ------------------------------------------------------------------ load
    def load(self):
        if self._loaded:
            return self
        t = time.time()
        if not weights_present(self.weights, (self.renderer,)):
            raise FileNotFoundError(f"talkinghead weights missing under {self.weights} (run ensure_weights)")
        os.environ["AMPIXA_TH_WEIGHTS"] = self.weights            # the package reads its weights from here, no network
        import torch
        torch.set_num_threads(self.threads)
        from ampixa_talkinghead import renderers
        self._render = renderers.TorchRenderer(self.renderer, "cpu")
        self.torch = torch
        self._loaded = True
        self.load_s = round(time.time() - t, 2)
        return self

    # ------------------------------------------------------------------ per portrait (once, cached)
    def avatar(self, frame_bgr):
        """Register a portrait (BGR array, the exact frame the clip is filmed in): face crop, eye state, the source
        feature volume and keypoints. Cached by the image's bytes."""
        import cv2
        key = hashlib.sha256(np.ascontiguousarray(frame_bgr).tobytes()).hexdigest()[:16]
        if key not in self._avatars:
            self.load()
            from ampixa_talkinghead import Avatar
            with tempfile.TemporaryDirectory(prefix="hk-mo-") as d:
                p = os.path.join(d, "still.png")
                cv2.imwrite(p, frame_bgr)
                av = Avatar(p, renderer=self.renderer, network_backend="torch")
            h, w = frame_bgr.shape[:2]
            got = av.info["img_rgb_lst"][0].shape[:2]
            if got != (h, w):
                raise RuntimeError(f"the engine resized the portrait ({w}x{h} -> {got[1]}x{got[0]}); keep it under max_size")
            self._avatars[key] = av
        return self._avatars[key]

    # ------------------------------------------------------------------ motion for a whole voice track
    def plan(self, frame_bgr, wav_path: str, seed: int = 7) -> Timeline:
        """Keypoints for every frame of this voice track (deterministic for portrait + audio + seed + settings)."""
        av = self.avatar(frame_bgr)
        key = "|".join([hashlib.sha256(np.ascontiguousarray(frame_bgr).tobytes()).hexdigest()[:16], _sha(wav_path),
                        str(seed), f"{self.head_motion:g}", self.gestures, str(self.emotion)])
        if key in self._timelines:
            return self._timelines[key]
        import librosa

        from ampixa_talkinghead import avatar as avm
        from ampixa_talkinghead.gestures import auto_gestures, gesture_offsets
        from ampixa_talkinghead.ops.motion_stitch import MotionStitch
        t = time.time()
        wav, _ = librosa.load(wav_path, sr=avm.SR)
        if len(wav) == 0:
            raise ValueError(f"{wav_path} contains no audio")
        n = math.ceil(len(wav) / avm.SR * FPS)
        feat = av._audio_features(wav, n)
        random.seed(seed)
        np.random.seed(seed)
        noise_rng = np.random.default_rng(seed)
        av._noise = lambda: noise_rng.standard_normal((1, 80, 265), dtype=np.float32)
        if av._motion is None:
            av._motion = avm._TorchOneStepMotion(lambda: av._noise())
        motion = av._motion_seq(feat, avm._emotion(self.emotion, av.kw["emo"]))
        spec = auto_gestures(wav_path, 1.0, seed=seed) if self.gestures == "auto" else []
        gest = gesture_offsets(spec, len(motion))
        stitch = self._stitcher(av)
        kw, info = av.kw, av.info
        ctrl = dict(kw["overall_ctrl_info"])
        if self.head_motion != 1.0:
            ctrl["pose_gain"] = float(self.head_motion)
        ms = MotionStitch(stitch)
        ms.setup(N_d=kw["N_d"], use_d_keys=kw["use_d_keys"], relative_d=kw["relative_d"], drive_eye=kw["drive_eye"],
                 delta_eye_arr=kw["delta_eye_arr"], delta_eye_open_n=kw["delta_eye_open_n"],
                 fade_out_keys=tuple(kw["fade_out_keys"]), fade_type=kw["fade_type"], flag_stitching=kw["flag_stitching"],
                 is_image_flag=True, x_s_info=info["x_s_info_lst"][0], d0=None, ch_info=kw["ch_info"],
                 overall_ctrl_info=ctrl)
        ms.set_Nd(n)
        kps = []
        for i in range(len(motion)):
            x_s, x_d = ms(info["x_s_info_lst"][0], motion[i], **gest[i])
            kps.append((np.asarray(x_s, np.float32), np.asarray(x_d, np.float32)))
        tl = Timeline(kps, len(wav) / avm.SR, key, round(time.time() - t, 2))
        tl.gestures = spec
        self._timelines[key] = tl
        return tl

    def _stitcher(self, av):
        if av._stitch is None:
            import torch

            from ampixa_talkinghead import weights
            from ampixa_talkinghead.nets.stitching_network import StitchingNetwork
            st = StitchingNetwork()
            sd = torch.load(weights.path("common/stitch_network.pth"), map_location="cpu", weights_only=True)["retarget_shoulder"]
            st.load_state_dict({k.replace("module.", ""): v.float() for k, v in sd.items()})
            st.eval()

            def stitch(kp_s, kp_d):
                with torch.no_grad():
                    return st(torch.from_numpy(kp_s), torch.from_numpy(kp_d)).numpy()
            av._stitch = stitch
        return av._stitch

    # ------------------------------------------------------------------ render
    def render(self, frame_bgr, wav_path: str, out_path: str, meta: dict | None = None, seed: int = 7,
               timeline: Timeline | None = None, start_s: float = 0.0, crf: int = 18) -> dict:
        """Film the clip whose audio is wav_path. With `timeline` (made by plan() from the whole voice) the clip shows
        frames start_s .. start_s + its length of that timeline; without, the clip's own audio drives its motion."""
        from ampixa_talkinghead._compositor import PutBack

        from gpu.musetalk_local import _Encoder
        self.load()
        timings, t_all = {"load_s": self.load_s}, time.time()
        t = time.time()
        av = self.avatar(frame_bgr)
        timings["prep_s"] = round(time.time() - t, 2)
        dur = _wav_seconds(wav_path)
        n = frame_count(dur)
        t = time.time()
        if timeline is None:
            timeline, start_s = self.plan(frame_bgr, wav_path, seed), 0.0
        timings["motion_s"] = round(time.time() - t, 2)
        kps = timeline.frames(start_s, n)
        h, w = frame_bgr.shape[:2]
        rgb = av.info["img_rgb_lst"][0]
        m_c2o = av.info["M_c2o_lst"][0]
        f_s = av.info["f_s_lst"][0]
        pb = PutBack()
        pb.pool = False                                  # single-threaded blend: the renderer has the cores
        enc = _Encoder(out_path, w, h, wav_path, meta or {}, crf)
        t_inf = t_blend = 0.0
        try:
            for i, (x_s, x_d) in enumerate(kps):
                t = time.time()
                img = self._render([f_s], x_s.reshape(1, 21, 3), x_d.reshape(1, 21, 3))[0]
                t_inf += time.time() - t
                t = time.time()
                hwc = np.transpose(img, (1, 2, 0)).clip(0, 1) * 255
                out = pb(rgb, hwc.astype(np.float32), m_c2o)
                enc.write(out[:, :, ::-1])
                t_blend += time.time() - t
        finally:
            enc.close()
        timings["infer_s"] = round(t_inf, 2)
        timings["blend_encode_s"] = round(t_blend, 2)
        timings["render_s"] = round(time.time() - t_all, 2)
        return {"frames": n, "duration_s": round(dur, 3), "timings": timings, "renderer": self.renderer,
                "start_frame": int(round(start_s * FPS)), "timeline_frames": len(timeline),
                "s_per_footage_s": round(timings["render_s"] / max(dur, 1e-6), 2)}
