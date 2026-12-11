"""MuseTalk 1.5 lip-sync (MIT code and weights) on a T4. Portrait + WAV in, 9:16 MP4 out.

Deploy: modal deploy -m gpu.app_musetalk          (T4; needs a payment method on the Modal account)
        HOOKYARD_DEVICE=cpu modal deploy -m gpu.app_musetalk   (app hookyard-musetalk-cpu, 8-core CPU, fp32)
Upstream: https://github.com/TMElyralab/MuseTalk (pinned commit below), weights https://huggingface.co/TMElyralab/MuseTalk
Change from upstream: face boxes come from MediaPipe Face Mesh (Apache-2.0) instead of DWPose/mmpose + S3FD,
which avoids the mmcv build. Everything else (VAE, UNet, Whisper features, BiSeNet blending) is upstream code.
The still portrait is turned into an idle base clip (slow push-in and sway) before lip-sync, see hk_media.base_frames.
"""
from __future__ import annotations

import modal

from gpu import hk_modal as hk

APP_NAME = hk.app_name("hookyard-musetalk")
REPO, COMMIT = "https://github.com/TMElyralab/MuseTalk.git", "c7513c27150a86d8c11222a5058940269fd06196"
W = f"{hk.WEIGHTS_DIR}/musetalk"

image = hk.with_shared(hk.device_env(
    modal.Image.debian_slim(python_version="3.11")
    .apt_install(*hk.APT)
    .pip_install("torch==2.0.1", "torchvision==0.15.2", "numpy==1.26.4")
    .pip_install("diffusers==0.30.2", "accelerate==0.28.0", "transformers==4.39.2", "huggingface_hub==0.30.2",
                 "librosa==0.11.0", "einops==0.8.1", "omegaconf==2.3.0", "soundfile==0.12.1",
                 "mediapipe==0.10.18", "numpy==1.26.4", "pillow<11")
    .run_commands(f"git clone {REPO} /opt/musetalk && cd /opt/musetalk && git checkout {COMMIT}",
                  f"ln -s {W} /opt/musetalk/models")
    .env({"HF_HUB_DISABLE_PROGRESS_BARS": "1", "PYTHONPATH": "/opt/musetalk"})
))
app = modal.App(APP_NAME, image=image)


@app.function(volumes={hk.WEIGHTS_DIR: hk.WEIGHTS}, timeout=hk.PREPARE_TIMEOUT, cpu=1.0, memory=4096,
              scaledown_window=hk.SCALEDOWN)
def prepare() -> dict:
    import os
    import time
    t = time.time()
    if not os.path.exists(f"{W}/musetalkV15/unet.pth"):
        hk.hf_download("TMElyralab/MuseTalk", W, ["musetalkV15/musetalk.json", "musetalkV15/unet.pth"])
    if not os.path.exists(f"{W}/sd-vae/diffusion_pytorch_model.bin"):
        hk.hf_download("stabilityai/sd-vae-ft-mse", f"{W}/sd-vae", ["config.json", "diffusion_pytorch_model.bin"])
    if not os.path.exists(f"{W}/whisper/pytorch_model.bin"):
        hk.hf_download("openai/whisper-tiny", f"{W}/whisper", ["config.json", "pytorch_model.bin", "preprocessor_config.json"])
    if not os.path.exists(f"{W}/face-parse-bisent/79999_iter.pth"):
        hk.hf_download("ManyOtherFunctions/face-parse-bisent", f"{W}/face-parse-bisent",
                       ["79999_iter.pth", "resnet18-5c106cde.pth"])
    hk.WEIGHTS.commit()
    return {"seconds": round(time.time() - t, 1), "gib": hk.dir_gib(W)}


@app.cls(**hk.cls_resources(), timeout=hk.GPU_TIMEOUT, scaledown_window=hk.SCALEDOWN,
         max_containers=1, volumes={hk.WEIGHTS_DIR: hk.WEIGHTS})
class MuseTalk:
    @modal.enter()
    def load(self):
        import os
        import sys
        import time
        t = time.time()
        os.chdir("/opt/musetalk")
        sys.path.insert(0, "/opt/musetalk")
        import torch
        from musetalk.utils.audio_processor import AudioProcessor
        from musetalk.utils.face_parsing import FaceParsing
        from musetalk.utils.utils import load_all_model
        from transformers import WhisperModel
        self.torch = torch
        self.device = torch.device("cpu" if hk.ON_CPU else "cuda")
        if hk.ON_CPU:
            torch.set_num_threads(int(hk.CPU_CORES))
        vae, unet, pe = load_all_model(unet_model_path="models/musetalkV15/unet.pth", vae_type="sd-vae",
                                       unet_config="models/musetalkV15/musetalk.json", device=self.device)
        if not hk.ON_CPU:  # fp16 on the GPU, as upstream's --use_float16; fp32 on CPU
            pe, vae.vae, unet.model = pe.half(), vae.vae.half(), unet.model.half()
        self.pe = pe.to(self.device)
        vae.vae = vae.vae.to(self.device)
        unet.model = unet.model.to(self.device)
        self.vae, self.unet = vae, unet
        self.dtype = unet.model.dtype
        self.audio_processor = AudioProcessor(feature_extractor_path="models/whisper")
        self.whisper = WhisperModel.from_pretrained("models/whisper").to(device=self.device, dtype=self.dtype).eval()
        self.whisper.requires_grad_(False)
        self.fp = FaceParsing(left_cheek_width=90, right_cheek_width=90)
        self.load_s = round(time.time() - t, 2)

    @modal.method()
    def render(self, portrait_png: bytes, wav: bytes, opts: dict | None = None) -> dict:
        import copy
        import os
        import time

        import cv2
        import numpy as np

        from gpu import hk_media as hm
        from musetalk.utils.blending import get_image
        from musetalk.utils.utils import datagen

        opts = opts or {}
        torch = self.torch
        timings, t_all = {"load_s": self.load_s}, time.time()
        work = hm.tmpdir()
        wav_path = hm.write_bytes(os.path.join(work, "in.wav"), wav)
        dur = hm.wav_duration(wav_path)
        n = int(dur * hm.FPS)

        t = time.time()
        frames = hm.base_frames(hm.decode_image(portrait_png), n, seed=int(opts.get("seed", 7)))
        fm, boxes, last = hm.FaceMesh(static=False), [], None
        for f in frames:
            pts = fm.points(f)
            if pts is not None:
                last = hm.musetalk_box(pts, f.shape)
            if last is None:
                raise RuntimeError("no face found in the portrait")
            boxes.append(last)
        fm.close()
        boxes = hm.smooth_boxes(boxes)
        extra_margin = int(opts.get("extra_margin", 10))
        latents = []
        for (x1, y1, x2, y2), f in zip(boxes, frames):
            y2 = min(y2 + extra_margin, f.shape[0])
            crop = cv2.resize(f[y1:y2, x1:x2], (256, 256), interpolation=cv2.INTER_LANCZOS4)
            latents.append(self.vae.get_latents_for_unet(crop))
        timings["prep_s"] = round(time.time() - t, 2)

        t = time.time()
        with torch.no_grad():
            feats, length = self.audio_processor.get_audio_feature(wav_path)
            chunks = self.audio_processor.get_whisper_chunk(feats, self.device, self.dtype, self.whisper, length,
                                                            fps=hm.FPS, audio_padding_length_left=2,
                                                            audio_padding_length_right=2)
            ts = torch.tensor([0], device=self.device)
            res = []
            for wb, lb in datagen(whisper_chunks=chunks, vae_encode_latents=latents,
                                  batch_size=int(opts.get("batch_size", 16)), delay_frame=0, device=self.device):
                af = self.pe(wb.to(self.device))
                pred = self.unet.model(lb.to(self.device, dtype=self.dtype), ts, encoder_hidden_states=af).sample
                res.extend(self.vae.decode_latents(pred))
        if not hk.ON_CPU:
            torch.cuda.synchronize()
        timings["infer_s"] = round(time.time() - t, 2)

        t = time.time()
        out_frames = []
        for i, rf in enumerate(res):
            x1, y1, x2, y2 = boxes[i % len(boxes)]
            ori = copy.deepcopy(frames[i % len(frames)])
            y2 = min(y2 + extra_margin, ori.shape[0])
            rf = cv2.resize(rf.astype(np.uint8), (x2 - x1, y2 - y1))
            out_frames.append(get_image(ori, rf, [x1, y1, x2, y2], mode="jaw", fp=self.fp))
        timings["blend_s"] = round(time.time() - t, 2)

        t = time.time()
        meta = {"model": "MuseTalk 1.5", "licence": "MIT", "presenter_id": opts.get("presenter_id"),
                "synthetic_face": True}
        out = os.path.join(work, "out.mp4")
        hm.encode_frames(out_frames, wav_path, out, meta=meta)
        timings["encode_s"] = round(time.time() - t, 2)
        timings["render_s"] = round(time.time() - t_all, 2)
        data = open(out, "rb").read()
        return {"mp4": data, "duration_s": round(dur, 3), "frames": len(out_frames), "timings": timings,
                "meta": {**meta, hm.AI_FLAG: True}, "device": hk.DEVICE}
