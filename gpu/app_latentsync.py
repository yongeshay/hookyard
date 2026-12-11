"""LatentSync 1.5 lip-sync (Apache-2.0 code, OpenRAIL++ weights) on a T4. Portrait + WAV in, 9:16 MP4 out.

Deploy: modal deploy -m gpu.app_latentsync          (T4; needs a payment method on the Modal account)
        HOOKYARD_DEVICE=cpu modal deploy -m gpu.app_latentsync   (app hookyard-latentsync-cpu, 8-core CPU, fp32)
Upstream: https://github.com/bytedance/LatentSync (pinned commit), weights https://huggingface.co/ByteDance/LatentSync-1.5
Change from upstream: the InsightFace face detector (its models are non-commercial) is replaced by MediaPipe
Face Mesh (Apache-2.0). LatentSync only needs two brow centres and a nose point to align the face, so the
replacement fills just those points. Runs on a T4 in fp16 (upstream enables fp16 only on compute capability 8+; we force it).
"""
from __future__ import annotations

import modal

from gpu import hk_modal as hk

APP_NAME = hk.app_name("hookyard-latentsync")
REPO, COMMIT = "https://github.com/bytedance/LatentSync.git", "a229c3948406bc2cf6eaf4873e662e70c6a04746"
W = f"{hk.WEIGHTS_DIR}/latentsync"

image = hk.with_shared(hk.device_env(
    modal.Image.debian_slim(python_version="3.11")
    .apt_install(*hk.APT)
    .pip_install("torch==2.5.1", "torchvision==0.20.1", "numpy==1.26.4")
    .pip_install("diffusers==0.32.2", "transformers==4.48.0", "decord==0.6.0", "accelerate==0.26.1",
                 "einops==0.7.0", "omegaconf==2.3.0", "mediapipe==0.10.18", "python_speech_features==0.6",
                 "librosa==0.10.1", "ffmpeg-python==0.2.0", "imageio==2.31.1", "imageio-ffmpeg==0.5.1",
                 "kornia==0.8.0", "DeepCache==0.1.1", "huggingface-hub==0.30.2", "matplotlib", "soundfile",
                 "scenedetect==0.6.1", "scipy",
                 "numpy==1.26.4")
    .run_commands(f"git clone {REPO} /opt/latentsync && cd /opt/latentsync && git checkout {COMMIT}",
                  f"ln -s {W} /opt/latentsync/checkpoints")
    .env({"HF_HUB_DISABLE_PROGRESS_BARS": "1", "PYTHONPATH": "/opt/latentsync"})
))
app = modal.App(APP_NAME, image=image)


@app.function(volumes={hk.WEIGHTS_DIR: hk.WEIGHTS}, timeout=hk.PREPARE_TIMEOUT, cpu=1.0, memory=4096,
              scaledown_window=hk.SCALEDOWN)
def prepare() -> dict:
    import os
    import time
    t = time.time()
    if not os.path.exists(f"{W}/latentsync_unet.pt"):
        hk.hf_download("ByteDance/LatentSync-1.5", W, ["latentsync_unet.pt", "whisper/tiny.pt"])
    if not os.path.exists(f"{W}/auxiliary/syncnet_v2.model"):  # for the SyncEval scorer (measurement only)
        hk.hf_download("ByteDance/LatentSync-1.5", W, ["auxiliary/syncnet_v2.model", "auxiliary/sfd_face.pth"])
    if not os.path.exists(f"{W}/sd-vae/diffusion_pytorch_model.safetensors"):
        hk.hf_download("stabilityai/sd-vae-ft-mse", f"{W}/sd-vae", ["config.json", "diffusion_pytorch_model.safetensors"])
    hk.WEIGHTS.commit()
    return {"seconds": round(time.time() - t, 1), "gib": hk.dir_gib(W)}


def _install_face_detector():
    """Put a MediaPipe-based FaceDetector where LatentSync imports its InsightFace one."""
    import sys
    import types

    import numpy as np

    from gpu import hk_media as hm

    class FaceDetector:
        def __init__(self, device="cuda"):
            self.fm = hm.FaceMesh(static=False)

        def __call__(self, frame, threshold=0.5):
            pts = self.fm.points(frame[:, :, ::-1].copy())  # LatentSync passes RGB
            if pts is None:
                return None, None
            lmk = np.zeros((106, 2), dtype=np.float32)
            a, b = pts[hm.MP_BROW_L].mean(axis=0), pts[hm.MP_BROW_R].mean(axis=0)
            left, right = (a, b) if a[0] <= b[0] else (b, a)  # template wants image-left brow first
            lmk[[43, 48, 49, 51, 50]] = left
            lmk[101:106] = right
            lmk[[74, 77, 83, 86]] = pts[hm.MP_NOSE_SET].mean(axis=0)
            x1, y1 = pts.min(axis=0)
            x2, y2 = pts.max(axis=0)
            return (int(x1), int(y1), int(x2), int(y2)), lmk

    mod = types.ModuleType("latentsync.utils.face_detector")
    mod.FaceDetector = FaceDetector
    sys.modules["latentsync.utils.face_detector"] = mod
    return FaceDetector


def _patch_for_cpu(face_detector_cls):
    """Upstream hard-codes CUDA for face alignment; on a CPU container use CPU and fp32 there."""
    import torch

    import latentsync.pipelines.lipsync_pipeline as lp
    from latentsync.utils.affine_transform import AlignRestore
    from latentsync.utils.image_processor import ImageProcessor

    class CpuImageProcessor(ImageProcessor):
        def __init__(self, resolution=512, device="cpu", mask_image=None):
            super().__init__(resolution, device="cpu", mask_image=mask_image)
            self.restorer = AlignRestore(resolution=resolution, device="cpu", dtype=torch.float32)
            self.face_detector = face_detector_cls()

    lp.ImageProcessor = CpuImageProcessor


@app.cls(**hk.cls_resources(), timeout=hk.GPU_TIMEOUT, scaledown_window=hk.SCALEDOWN,
         max_containers=1, volumes={hk.WEIGHTS_DIR: hk.WEIGHTS})
class LatentSync:
    @modal.enter()
    def load(self):
        import os
        import sys
        import time
        t = time.time()
        os.chdir("/opt/latentsync")
        sys.path.insert(0, "/opt/latentsync")
        detector = _install_face_detector()
        import torch
        from diffusers import AutoencoderKL, DDIMScheduler
        from omegaconf import OmegaConf

        from latentsync.models.unet import UNet3DConditionModel
        from latentsync.pipelines.lipsync_pipeline import LipsyncPipeline
        from latentsync.whisper.audio2feature import Audio2Feature
        self.torch = torch
        dev = self.device = "cpu" if hk.ON_CPU else "cuda"
        if hk.ON_CPU:
            torch.set_num_threads(int(hk.CPU_CORES))
            _patch_for_cpu(detector)
        self.config = OmegaConf.load("configs/unet/stage2.yaml")
        # Upstream picks fp16 only on compute capability 8+; a T4 (7.5) runs fp16 fine, and fp32 would double
        # memory and time. HOOKYARD_LATENTSYNC_FP32=1 restores upstream behaviour.
        self.dtype = torch.float32 if (hk.ON_CPU or os.environ.get("HOOKYARD_LATENTSYNC_FP32")) else torch.float16
        scheduler = DDIMScheduler.from_pretrained("configs")
        audio_encoder = Audio2Feature(model_path="checkpoints/whisper/tiny.pt", device=dev,
                                      num_frames=self.config.data.num_frames,
                                      audio_feat_length=self.config.data.audio_feat_length)
        vae = AutoencoderKL.from_pretrained(f"{W}/sd-vae", torch_dtype=self.dtype)
        vae.config.scaling_factor = 0.18215
        vae.config.shift_factor = 0
        unet, _ = UNet3DConditionModel.from_pretrained(OmegaConf.to_container(self.config.model),
                                                       "checkpoints/latentsync_unet.pt", device="cpu")
        unet = unet.to(dtype=self.dtype)
        self.pipe = LipsyncPipeline(vae=vae, audio_encoder=audio_encoder, unet=unet, scheduler=scheduler).to(dev)
        self.pipe.set_progress_bar_config(disable=True)
        self.deepcache = None
        self.load_s = round(time.time() - t, 2)

    @modal.method()
    def render(self, portrait_png: bytes, wav: bytes, opts: dict | None = None) -> dict:
        import os
        import time

        from accelerate.utils import set_seed

        from gpu import hk_media as hm
        opts = opts or {}
        timings, t_all = {"load_s": self.load_s}, time.time()
        work = hm.tmpdir()
        wav_path = hm.write_bytes(os.path.join(work, "in.wav"), wav)
        dur = hm.wav_duration(wav_path)

        t = time.time()
        frames = hm.base_frames(hm.decode_image(portrait_png), int(dur * hm.FPS) + 2, seed=int(opts.get("seed", 7)))
        base = os.path.join(work, "base.mp4")
        hm.encode_frames(frames, None, base, meta={"stage": "base"}, crf=16)
        timings["prep_s"] = round(time.time() - t, 2)

        if opts.get("deepcache", True) and self.deepcache is None:
            from DeepCache import DeepCacheSDHelper
            self.deepcache = DeepCacheSDHelper(pipe=self.pipe)
            self.deepcache.set_params(cache_interval=3, cache_branch_id=0)
            self.deepcache.enable()
        set_seed(int(opts.get("seed", 1247)))
        t = time.time()
        raw = os.path.join(work, "raw.mp4")
        self.pipe(video_path=base, audio_path=wav_path, video_out_path=raw,
                  num_frames=self.config.data.num_frames, num_inference_steps=int(opts.get("steps", 20)),
                  guidance_scale=float(opts.get("guidance", 1.5)), weight_dtype=self.dtype,
                  width=self.config.data.resolution, height=self.config.data.resolution,
                  mask_image_path=self.config.data.mask_image_path, temp_dir=os.path.join(work, "tmp"))
        if not hk.ON_CPU:
            self.torch.cuda.synchronize()
        timings["infer_s"] = round(time.time() - t, 2)

        t = time.time()
        meta = {"model": "LatentSync 1.5", "licence": "Apache-2.0 code / OpenRAIL++-M weights",
                "presenter_id": opts.get("presenter_id"), "synthetic_face": True,
                "deepcache": bool(opts.get("deepcache", True)), "steps": int(opts.get("steps", 20))}
        out = os.path.join(work, "out.mp4")
        hm.finish_mp4(raw, wav_path, out, meta)
        timings["encode_s"] = round(time.time() - t, 2)
        timings["render_s"] = round(time.time() - t_all, 2)
        return {"mp4": open(out, "rb").read(), "duration_s": round(dur, 3), "timings": timings,
                "meta": {**meta, hm.AI_FLAG: True}, "device": hk.DEVICE}


@app.cls(cpu=4.0, memory=8192, timeout=600, scaledown_window=hk.SCALEDOWN, max_containers=1,
         volumes={hk.WEIGHTS_DIR: hk.WEIGHTS})
class SyncEval:
    """Lip-sync scorer for ANY engine's output: the SyncNet confidence / distance (LSE-C / LSE-D) evaluator that
    ships with LatentSync (eval/syncnet, original SyncNet weights + S3FD face tracker). Measurement only, CPU.
    Higher confidence = better sync; real talking-head video typically scores about 6 to 8, and below about 3
    means poor or no sync. The offset is in frames (0 = in sync)."""

    syncnet = None

    def _load(self):
        """Lazy, inside the call: an error here comes back as a result instead of a container crash loop."""
        import os
        import sys
        os.chdir("/opt/latentsync")
        sys.path.insert(0, "/opt/latentsync")
        if not os.path.exists(f"{W}/auxiliary/sfd_face.pth"):
            hk.hf_download("ByteDance/LatentSync-1.5", W, ["auxiliary/syncnet_v2.model", "auxiliary/sfd_face.pth"])
            hk.WEIGHTS.commit()
        _install_face_detector()  # keeps the InsightFace import out of the way
        import torch
        torch.set_num_threads(4)
        from eval.syncnet import SyncNetEval
        from eval.syncnet_detect import SyncNetDetector
        self.syncnet = SyncNetEval(device="cpu")
        self.syncnet.loadParameters("checkpoints/auxiliary/syncnet_v2.model")
        self.detector = SyncNetDetector(device="cpu", detect_results_dir="/tmp/detect_results")

    @modal.method()
    def score(self, mp4: bytes) -> dict:
        import os
        import time
        from statistics import fmean

        import traceback

        from gpu import hk_media as hm
        t = time.time()
        try:
            if self.syncnet is None:
                self._load()
        except Exception as exc:  # noqa: BLE001
            tb = traceback.extract_tb(exc.__traceback__)[-3:]
            return {"syncnet_conf": None, "error": type(exc).__name__, "message": str(exc)[:300],
                    "where": [f"{os.path.basename(f.filename)}:{f.lineno}" for f in tb], "seconds": round(time.time() - t, 1)}
        work = hm.tmpdir()
        path = hm.write_bytes(os.path.join(work, "in.mp4"), mp4)
        self.detector(video_path=path, min_track=50)
        crop_dir = "/tmp/detect_results/crop"
        crops = sorted(os.listdir(crop_dir)) if os.path.isdir(crop_dir) else []
        if not crops:
            return {"syncnet_conf": None, "error": "no face track of 50+ frames", "seconds": round(time.time() - t, 1)}
        offs, dists, confs = [], [], []
        for c in crops:
            off, dist, conf = self.syncnet.evaluate(video_path=os.path.join(crop_dir, c), temp_dir=os.path.join(work, "t"))
            offs.append(off)
            dists.append(dist)
            confs.append(conf)
        return {"syncnet_conf": round(fmean(confs), 3), "syncnet_min_dist": round(fmean(dists), 3),
                "av_offset_frames": int(round(fmean(offs))), "tracks": len(crops), "seconds": round(time.time() - t, 1)}
