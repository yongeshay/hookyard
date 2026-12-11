"""EchoMimic v1, accelerated weights (Apache-2.0) on a T4. Portrait + WAV in, 9:16 MP4 out.

Deploy: modal deploy -m gpu.app_echomimic
Upstream: https://github.com/antgroup/echomimic (pinned commit), weights https://huggingface.co/BadToBest/EchoMimic
Audio-driven portrait animation (some expression and head motion, not only the lips). We render a 9:16 crop
around the face at 512x896 (upstream demos are 512x512) and scale to 720x1280.
"""
from __future__ import annotations

import modal

from gpu import hk_modal as hk

APP_NAME = "hookyard-echomimic"
REPO, COMMIT = "https://github.com/antgroup/echomimic.git", "c32b3a557003f84ead1483a2d2386035685d984d"
W = f"{hk.WEIGHTS_DIR}/echomimic"
FILES = ["denoising_unet_acc.pth", "motion_module_acc.pth", "reference_unet.pth", "face_locator.pth",
         "audio_processor/whisper_tiny.pt", "sd-vae-ft-mse/config.json", "sd-vae-ft-mse/diffusion_pytorch_model.safetensors",
         "sd-image-variations-diffusers/model_index.json", "sd-image-variations-diffusers/unet/*"]

image = hk.with_shared(
    modal.Image.debian_slim(python_version="3.11")
    .apt_install(*hk.APT)
    .pip_install("torch==2.2.2", "torchvision==0.17.2", "torchaudio==2.2.2", "numpy==1.26.4")
    .pip_install("diffusers==0.24.0", "transformers==4.38.2", "huggingface_hub==0.25.2", "accelerate==0.27.2",
                 "facenet_pytorch==2.5.0", "einops==0.4.1", "omegaconf==2.3.0", "opencv-python-headless==4.9.0.80",
                 "av==12.3.0", "moviepy==1.0.3", "ffmpeg-python==0.2.0", "torchmetrics", "torchtyping", "soundfile",
                 "numpy==1.26.4", "pillow<11")
    .run_commands(f"git clone {REPO} /opt/echomimic && cd /opt/echomimic && git checkout {COMMIT}",
                  f"ln -s {W} /opt/echomimic/pretrained_weights")
    .env({"HF_HUB_DISABLE_PROGRESS_BARS": "1", "PYTHONPATH": "/opt/echomimic"})
)
app = modal.App(APP_NAME, image=image)


@app.function(volumes={hk.WEIGHTS_DIR: hk.WEIGHTS}, timeout=hk.PREPARE_TIMEOUT, cpu=1.0, memory=4096,
              scaledown_window=hk.SCALEDOWN)
def prepare() -> dict:
    import os
    import time
    t = time.time()
    if not os.path.exists(f"{W}/sd-image-variations-diffusers/unet/diffusion_pytorch_model.bin"):
        hk.hf_download("BadToBest/EchoMimic", W, FILES)
    hk.WEIGHTS.commit()
    return {"seconds": round(time.time() - t, 1), "gib": hk.dir_gib(W)}


@app.cls(gpu="T4", cpu=hk.GPU_CPU, memory=hk.GPU_MEM_MB, timeout=hk.GPU_TIMEOUT, scaledown_window=hk.SCALEDOWN,
         max_containers=1, volumes={hk.WEIGHTS_DIR: hk.WEIGHTS})
class EchoMimic:
    @modal.enter()
    def load(self):
        import os
        import sys
        import time
        t = time.time()
        os.chdir("/opt/echomimic")
        sys.path.insert(0, "/opt/echomimic")
        import torch
        from diffusers import AutoencoderKL, DDIMScheduler
        from facenet_pytorch import MTCNN
        from omegaconf import OmegaConf

        from src.models.face_locator import FaceLocator
        from src.models.unet_2d_condition import UNet2DConditionModel
        from src.models.unet_3d_echo import EchoUNet3DConditionModel
        from src.models.whisper.audio2feature import load_audio_model
        from src.pipelines.pipeline_echo_mimic_acc import Audio2VideoPipeline
        self.torch = torch
        dt = self.dtype = torch.float16
        infer_config = OmegaConf.load("configs/inference/inference_v2.yaml")
        base = f"{W}/sd-image-variations-diffusers"
        vae = AutoencoderKL.from_pretrained(f"{W}/sd-vae-ft-mse").to("cuda", dtype=dt)
        reference_unet = UNet2DConditionModel.from_pretrained(base, subfolder="unet").to(dtype=dt, device="cuda")
        reference_unet.load_state_dict(torch.load(f"{W}/reference_unet.pth", map_location="cpu"))
        denoising_unet = EchoUNet3DConditionModel.from_pretrained_2d(
            base, f"{W}/motion_module_acc.pth", subfolder="unet",
            unet_additional_kwargs=infer_config.unet_additional_kwargs).to(dtype=dt, device="cuda")
        denoising_unet.load_state_dict(torch.load(f"{W}/denoising_unet_acc.pth", map_location="cpu"), strict=False)
        face_locator = FaceLocator(320, conditioning_channels=1, block_out_channels=(16, 32, 96, 256)).to(dtype=dt, device="cuda")
        face_locator.load_state_dict(torch.load(f"{W}/face_locator.pth"))
        audio_processor = load_audio_model(model_path=f"{W}/audio_processor/whisper_tiny.pt", device="cuda")
        self.detector = MTCNN(image_size=320, margin=0, min_face_size=20, thresholds=[0.6, 0.7, 0.7], factor=0.709,
                              post_process=True, device="cuda")
        scheduler = DDIMScheduler(**OmegaConf.to_container(infer_config.noise_scheduler_kwargs))
        self.pipe = Audio2VideoPipeline(vae=vae, reference_unet=reference_unet, denoising_unet=denoising_unet,
                                        audio_guider=audio_processor, face_locator=face_locator,
                                        scheduler=scheduler).to("cuda", dtype=dt)
        self.load_s = round(time.time() - t, 2)

    @modal.method()
    def render(self, portrait_png: bytes, wav: bytes, opts: dict | None = None) -> dict:
        import os
        import time

        import cv2
        import numpy as np
        from PIL import Image

        from gpu import hk_media as hm
        opts = opts or {}
        torch = self.torch
        timings, t_all = {"load_s": self.load_s}, time.time()
        work = hm.tmpdir()
        wav_path = hm.write_bytes(os.path.join(work, "in.wav"), wav)
        dur = hm.wav_duration(wav_path)
        out_w, out_h = int(opts.get("width", 512)), int(opts.get("height", 896))

        t = time.time()
        img = hm.decode_image(portrait_png)
        boxes, probs = self.detector.detect(img[:, :, ::-1].copy())
        if boxes is None or len(boxes) == 0 or max(probs) < 0.8:
            raise RuntimeError("no face found in the portrait")
        x1, y1, x2, y2 = boxes[int(np.argmax(probs))][:4]
        fh = y2 - y1
        ch = min(img.shape[0], fh * float(opts.get("crop_face_ratio", 3.2)))
        cw = min(img.shape[1], ch * out_w / out_h)
        ch = cw * out_h / out_w
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2 + 0.25 * fh  # a little lower: show some shoulders
        left = int(np.clip(cx - cw / 2, 0, img.shape[1] - cw))
        top = int(np.clip(cy - ch / 2, 0, img.shape[0] - ch))
        crop = img[top:top + int(ch), left:left + int(cw)]
        sx, sy = out_w / crop.shape[1], out_h / crop.shape[0]
        crop = cv2.resize(crop, (out_w, out_h), interpolation=cv2.INTER_AREA)
        mask = np.zeros((out_h, out_w), np.uint8)
        pad = 0.1
        mx1, my1 = (x1 - left) * sx, (y1 - top) * sy
        mx2, my2 = (x2 - left) * sx, (y2 - top) * sy
        pw, ph = (mx2 - mx1) * pad, (my2 - my1) * pad
        mask[max(0, int(my1 - ph)):int(my2 + ph), max(0, int(mx1 - pw)):int(mx2 + pw)] = 255
        mask_t = torch.Tensor(mask).to(dtype=self.dtype, device="cuda")[None, None, None] / 255.0
        timings["prep_s"] = round(time.time() - t, 2)

        t = time.time()
        video = self.pipe(Image.fromarray(crop[:, :, ::-1]), wav_path, mask_t, out_w, out_h, int(dur * hm.FPS) + 1,
                          int(opts.get("steps", 6)), float(opts.get("cfg", 1.0)),
                          generator=torch.manual_seed(int(opts.get("seed", 420))), audio_sample_rate=16000,
                          context_frames=12, fps=hm.FPS, context_overlap=3).videos
        torch.cuda.synchronize()
        timings["infer_s"] = round(time.time() - t, 2)

        t = time.time()
        v = (video[0].permute(1, 2, 3, 0).float().cpu().numpy() * 255).clip(0, 255).astype(np.uint8)  # f h w c RGB
        raw = os.path.join(work, "raw.mp4")
        hm.encode_frames([f[:, :, ::-1] for f in v], None, raw, meta={"stage": "raw"}, crf=16)
        meta = {"model": "EchoMimic v1 (acc)", "licence": "Apache-2.0", "presenter_id": opts.get("presenter_id"),
                "synthetic_face": True, "steps": int(opts.get("steps", 6)), "render_size": [out_w, out_h]}
        out = os.path.join(work, "out.mp4")
        hm.finish_mp4(raw, wav_path, out, meta)
        timings["encode_s"] = round(time.time() - t, 2)
        timings["render_s"] = round(time.time() - t_all, 2)
        return {"mp4": open(out, "rb").read(), "duration_s": round(dur, 3), "timings": timings,
                "meta": {**meta, hm.AI_FLAG: True}, "device": "t4"}
