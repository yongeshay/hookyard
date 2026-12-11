"""MuseTalk 1.5 lip-sync in-process on a CPU (no Modal): portrait + WAV in, 9:16 MP4 out.

Used by the `local_musetalk` avatar plug-in (GitHub Actions runners, or any machine with the weights). Same model and
the same MediaPipe face-detector swap as `gpu/app_musetalk.py` (no DWPose/mmcv, no S3FD), but cheaper per frame:

- the portrait is still, so the face box, the face-parsing blend mask and the two VAE reference latents (masked lower
  half + full face) are computed ONCE per clip instead of once per frame (upstream's "realtime" avatar trick);
- per frame only the UNet (one step) and the VAE decoder run, then a precomputed-mask paste;
- the idle motion (slow push-in and sway, `hk_media`) is applied AFTER lip-sync, as a cheap affine warp of each
  finished frame, instead of before it (which forced a face detection, a VAE encode and a face parse per frame).

Code: upstream MuseTalk (MIT) at the pinned commit, cloned next to the weights (`HOOKYARD_MUSETALK_REPO`).
Weights (`HOOKYARD_MUSETALK_WEIGHTS`, same layout as the Modal Volume): musetalkV15/{musetalk.json,unet.pth},
sd-vae/ (sd-vae-ft-mse, MIT), whisper/ (whisper-tiny, MIT), face-parse-bisent/ (BiSeNet + resnet18).
No network here: `ensure_weights()` downloads from Hugging Face when asked (the workflow caches the folder).
"""
from __future__ import annotations

import contextlib
import math
import os
import subprocess
import sys
import time

import numpy as np

from gpu import hk_media as hm

REPO_URL, COMMIT = "https://github.com/TMElyralab/MuseTalk.git", "c7513c27150a86d8c11222a5058940269fd06196"
WEIGHT_FILES = {
    "TMElyralab/MuseTalk": ("", ["musetalkV15/musetalk.json", "musetalkV15/unet.pth"]),
    "stabilityai/sd-vae-ft-mse": ("sd-vae", ["config.json", "diffusion_pytorch_model.bin"]),
    "openai/whisper-tiny": ("whisper", ["config.json", "pytorch_model.bin", "preprocessor_config.json"]),
    "ManyOtherFunctions/face-parse-bisent": ("face-parse-bisent", ["79999_iter.pth", "resnet18-5c106cde.pth"]),
    "madebyollin/taesd": ("taesd", ["config.json", "diffusion_pytorch_model.safetensors"]),
}
# Decoder for the UNet's output latents. "full" = upstream sd-vae-ft-mse decoder (about 75% of the CPU time per frame);
# "taesd" = the tiny autoencoder TAESD (MIT, madebyollin/taesd, 2.4 M parameters), about 10x cheaper, a little softer
# and warmer; its colours are matched to the full decoder once per clip (see MuseTalkCPU._colour_match).
DECODERS = ("full", "taesd")
FPS = hm.FPS


def default_paths() -> tuple[str, str]:
    home = os.path.expanduser("~")
    return (os.environ.get("HOOKYARD_MUSETALK_REPO") or os.path.join(home, "hk-models", "musetalk-src"),
            os.environ.get("HOOKYARD_MUSETALK_WEIGHTS") or os.path.join(home, "hk-models", "musetalk"))


def weights_present(weights: str) -> bool:
    return all(os.path.exists(os.path.join(weights, sub, f)) for sub, files in WEIGHT_FILES.values() for f in files)


def ensure_weights(weights: str) -> dict:
    """Download whatever is missing (Hugging Face, no token). Returns {"downloaded": [...], "seconds": s}."""
    from huggingface_hub import snapshot_download
    t, got = time.time(), []
    for repo, (sub, files) in WEIGHT_FILES.items():
        dst = os.path.join(weights, sub)
        if all(os.path.exists(os.path.join(dst, f)) for f in files):
            continue
        snapshot_download(repo_id=repo, local_dir=dst, allow_patterns=files)
        got.append(repo)
    return {"downloaded": got, "seconds": round(time.time() - t, 1)}


def ensure_repo(repo: str) -> None:
    if os.path.exists(os.path.join(repo, "musetalk", "utils", "utils.py")):
        return
    subprocess.run(["git", "clone", "--quiet", REPO_URL, repo], check=True)
    subprocess.run(["git", "-C", repo, "checkout", "--quiet", COMMIT], check=True)


@contextlib.contextmanager
def _in_dir(path: str):
    old = os.getcwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(old)


def frame_count(duration_s: float) -> int:
    """Frames MuseTalk makes for this much audio (its own rule: floor(seconds * fps))."""
    return int(math.floor(duration_s * FPS + 1e-6))


class MuseTalkCPU:
    """Loads once (about 4 GB of fp32 weights), then renders any number of clips."""

    def __init__(self, repo: str | None = None, weights: str | None = None, threads: int | None = None,
                 batch_size: int | None = None, decoder: str | None = None):
        d_repo, d_weights = default_paths()
        self.repo, self.weights = repo or d_repo, weights or d_weights
        self.threads = int(threads or os.environ.get("HOOKYARD_MUSETALK_THREADS") or os.cpu_count() or 2)
        self.batch_size = int(batch_size or os.environ.get("HOOKYARD_MUSETALK_BATCH") or 8)
        self.decoder = (decoder or os.environ.get("HOOKYARD_MUSETALK_DECODER") or "full").strip().lower()
        if self.decoder not in DECODERS:
            raise ValueError(f"decoder must be one of {DECODERS}, not {self.decoder!r}")
        self.taesd = None
        self._loaded = False
        self.load_s = None

    # ------------------------------------------------------------------ load
    def load(self):
        if self._loaded:
            return self
        t = time.time()
        if not weights_present(self.weights):
            raise FileNotFoundError(f"MuseTalk weights missing under {self.weights} (run ensure_weights)")
        ensure_repo(self.repo)
        link = os.path.join(self.repo, "models")
        if not os.path.exists(link):
            os.symlink(os.path.abspath(self.weights), link)
        if self.repo not in sys.path:
            sys.path.insert(0, self.repo)
        import torch
        torch.set_num_threads(self.threads)
        with _in_dir(self.repo):
            from musetalk.utils.audio_processor import AudioProcessor
            from musetalk.utils.face_parsing import FaceParsing
            from musetalk.models.unet import PositionalEncoding
            from musetalk.models.vae import VAE
            from transformers import WhisperModel
            vae, unet, pe = VAE(model_path="models/sd-vae"), _load_unet("models/musetalkV15"), PositionalEncoding(d_model=384)
            self.audio_processor = AudioProcessor(feature_extractor_path="models/whisper")
            self.whisper = WhisperModel.from_pretrained("models/whisper").eval()
            self.whisper.requires_grad_(False)
            self.fp = FaceParsing(left_cheek_width=90, right_cheek_width=90)
        if self.decoder == "taesd":
            from diffusers import AutoencoderTiny
            self.taesd = AutoencoderTiny.from_pretrained(os.path.join(self.weights, "taesd")).eval()
        self.torch, self.vae, self.unet, self.pe = torch, vae, unet, pe.eval()
        self.unet.model.eval()
        self.vae.vae.eval()
        self._loaded = True
        self.load_s = round(time.time() - t, 2)
        return self

    # ------------------------------------------------------------------ per portrait (once per clip, cached)
    def prepare(self, frame, extra_margin: int = 10) -> dict:
        """Face box (MediaPipe), blend mask (BiSeNet, 'jaw' mode) and the UNet's reference latents for one still frame."""
        import cv2

        from musetalk.utils.blending import get_image_prepare_material
        fm = hm.FaceMesh(static=True)
        pts = fm.points(frame)
        fm.close()
        if pts is None:
            raise RuntimeError("no face found in the portrait")
        x1, y1, x2, y2 = hm.musetalk_box(pts, frame.shape)
        y2 = min(y2 + extra_margin, frame.shape[0])
        crop = cv2.resize(frame[y1:y2, x1:x2], (256, 256), interpolation=cv2.INTER_LANCZOS4)
        with self.torch.no_grad():
            latents = self.vae.get_latents_for_unet(crop)
        with _in_dir(self.repo):
            mask, crop_box = get_image_prepare_material(frame, [x1, y1, x2, y2], fp=self.fp, mode="jaw")
        prep = {"box": (x1, y1, x2, y2), "latents": latents, "mask": mask, "crop_box": crop_box}
        if self.taesd is not None:
            prep["colour"] = self._colour_match(latents[:, 4:])
        return prep

    def _decode(self, latents, prep: dict):
        """UNet output latents -> BGR uint8 faces (256x256)."""
        if self.taesd is None:
            return self.vae.decode_latents(latents)
        img = self.taesd.decode(latents).sample      # TAESD decodes diffusion-space (already scaled) latents
        img = (img / 2 + 0.5).clamp(0, 1)
        gain, bias = prep["colour"]
        img = (img * gain + bias).clamp(0, 1)
        img = (img.permute(0, 2, 3, 1).float().numpy() * 255).round().astype("uint8")
        return img[..., ::-1]

    def _colour_match(self, ref_latent):
        """Per-channel gain and offset that map TAESD's decode of the reference face onto the full decoder's decode of it
        (TAESD runs slightly warm and contrasty), measured on the lower half of the face where the blend shows it."""
        torch = self.torch
        with torch.no_grad():
            full = (self.vae.vae.decode(ref_latent / self.vae.scaling_factor).sample / 2 + 0.5).clamp(0, 1)[:, :, 128:]
            tiny = (self.taesd.decode(ref_latent).sample / 2 + 0.5).clamp(0, 1)[:, :, 128:]
        fm, fs = full.mean(dim=(2, 3), keepdim=True), full.std(dim=(2, 3), keepdim=True)
        tm, ts = tiny.mean(dim=(2, 3), keepdim=True), tiny.std(dim=(2, 3), keepdim=True)
        gain = (fs / ts.clamp_min(1e-4)).clamp(0.7, 1.4)
        return gain, fm - tm * gain

    # ------------------------------------------------------------------ render
    def render(self, frame, wav_path: str, out_path: str, meta: dict | None = None, seed: int = 7,
               idle_motion: bool = True, crf: int = 18, prepared: dict | None = None) -> dict:
        """frame: the 9:16 BGR still the presenter is filmed in (any size; even width/height). Writes an H.264/AAC mp4 at
        25 fps with the AI flag in its metadata. Returns timings and counts."""
        import cv2

        from musetalk.utils.blending import get_image_blending
        self.load()
        torch = self.torch
        timings, t_all = {"load_s": self.load_s}, time.time()
        dur = hm.wav_duration(wav_path)
        t = time.time()
        prep = prepared or self.prepare(frame)
        timings["prep_s"] = round(time.time() - t, 2)

        t = time.time()
        with torch.no_grad():
            feats, length = self.audio_processor.get_audio_feature(wav_path)
            chunks = self.audio_processor.get_whisper_chunk(feats, torch.device("cpu"), torch.float32, self.whisper, length,
                                                            fps=FPS, audio_padding_length_left=2, audio_padding_length_right=2)
        timings["audio_s"] = round(time.time() - t, 2)
        n = int(chunks.shape[0])

        x1, y1, x2, y2 = prep["box"]
        h, w = frame.shape[:2]
        motion = _idle_motion(w, h, seed) if idle_motion else None
        enc = _Encoder(out_path, w, h, wav_path, meta or {}, crf)
        t_inf = t_blend = 0.0
        ts = torch.tensor([0])
        lat = prep["latents"]
        try:
            with torch.no_grad():
                for s in range(0, n, self.batch_size):
                    t = time.time()
                    wb = chunks[s:s + self.batch_size]
                    af = self.pe(wb)
                    lb = lat.repeat(wb.shape[0], 1, 1, 1)
                    pred = self.unet.model(lb, ts, encoder_hidden_states=af).sample
                    faces = self._decode(pred, prep)
                    t_inf += time.time() - t
                    t = time.time()
                    for k, rf in enumerate(faces):
                        rf = cv2.resize(rf.astype(np.uint8), (x2 - x1, y2 - y1))
                        out = get_image_blending(frame, rf, [x1, y1, x2, y2], prep["mask"], prep["crop_box"])
                        if motion is not None:
                            out = motion(out, s + k)
                        enc.write(out)
                    t_blend += time.time() - t
        finally:
            enc.close()
        timings["infer_s"] = round(t_inf, 2)
        timings["blend_encode_s"] = round(t_blend, 2)
        timings["render_s"] = round(time.time() - t_all, 2)
        return {"frames": n, "duration_s": round(dur, 3), "timings": timings, "decoder": self.decoder,
                "s_per_footage_s": round(timings["render_s"] / max(dur, 1e-6), 2)}


class _UNetHolder:
    def __init__(self, model):
        self.model = model


def _load_unet(folder: str):
    """Upstream builds the UNet in fp32 and then loads a full copy of the 3.2 GB state dict next to it (6.5 GB peak, more
    than a 7 GB runner has to spare). Here the model is built on the meta device and the weights are memory-mapped and
    assigned, so the peak is one copy."""
    import json

    import torch
    from diffusers import UNet2DConditionModel
    with open(os.path.join(folder, "musetalk.json")) as fh:
        cfg = json.load(fh)
    cfg = {k: v for k, v in cfg.items() if not k.startswith("_")}
    with torch.device("meta"):
        model = UNet2DConditionModel(**cfg)
    sd = torch.load(os.path.join(folder, "unet.pth"), map_location="cpu", mmap=True, weights_only=True)
    model.load_state_dict(sd, assign=True)
    return _UNetHolder(model.eval())


def _idle_motion(w: int, h: int, seed: int):
    """Slow push-in (2% over 6 s) and a small sway, same curves as hk_media.base_frames, applied to a finished frame.
    Zoomed about the frame centre with 3% extra scale so the sway never reveals an edge."""
    import cv2
    rng = np.random.default_rng(seed)
    ph1, ph2 = rng.uniform(0, 2 * math.pi, 2)
    k = w / 720.0                                   # the curves were tuned at 720 px wide

    def apply(img, i):
        t = i / FPS
        zoom = 1.03 + 0.02 * min(t / 6.0, 1.0)
        dx = 6.0 * k * math.sin(2 * math.pi * t / 7.0 + ph1)
        dy = 4.0 * k * math.sin(2 * math.pi * t / 5.0 + ph2)
        ang = 0.4 * math.sin(2 * math.pi * t / 9.0 + ph1)
        m = cv2.getRotationMatrix2D((w / 2, h / 2), ang, zoom)
        m[0, 2] += dx
        m[1, 2] += dy
        return cv2.warpAffine(img, m, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    return apply


class _Encoder:
    """Streams BGR frames into ffmpeg (H.264 + the wav as AAC), so a long clip never sits in memory."""

    def __init__(self, out_path: str, w: int, h: int, wav_path: str | None, meta: dict, crf: int):
        cmd = ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", str(FPS),
               "-i", "-"]
        if wav_path:
            cmd += ["-i", wav_path, "-c:a", "aac", "-b:a", "160k"]
        cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", *hm.metadata_args(meta), out_path]
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE)

    def write(self, frame):
        self.p.stdin.write(np.ascontiguousarray(frame).tobytes())

    def close(self):
        if self.p.stdin and not self.p.stdin.closed:
            self.p.stdin.close()
        if self.p.wait() != 0:
            raise RuntimeError("ffmpeg encode failed")
