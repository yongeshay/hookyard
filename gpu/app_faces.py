"""Synthetic presenter portraits with SDXL base 1.0 (CreativeML OpenRAIL++-M) on one T4. Run once per gallery.

Deploy: modal deploy -m gpu.app_faces            (T4; needs a payment method on the Modal account)
        HOOKYARD_DEVICE=cpu modal deploy -m gpu.app_faces   (app hookyard-faces-cpu, 8-core CPU container, fp32)
Weights: /weights/sdxl (fp16 files only, about 7 GB) + /weights/sdxl-vae-fp16-fix (MIT).
Output: /data/presenters/<id>.png and <id>.json (prompt, seed, model, synthetic flag) on the hookyard-data Volume.
"""
from __future__ import annotations

import modal

from gpu import hk_modal as hk

APP_NAME = hk.app_name("hookyard-faces")
SDXL = "stabilityai/stable-diffusion-xl-base-1.0"
SDXL_REV = "462165984030d82259a11f4367a4eed129e94a7b"  # pinned snapshot
VAE_FIX = "madebyollin/sdxl-vae-fp16-fix"
SDXL_FILES = ["model_index.json", "scheduler/*", "tokenizer/*", "tokenizer_2/*",
              "text_encoder/config.json", "text_encoder/model.fp16.safetensors",
              "text_encoder_2/config.json", "text_encoder_2/model.fp16.safetensors",
              "unet/config.json", "unet/diffusion_pytorch_model.fp16.safetensors"]

image = hk.with_shared(hk.device_env(
    modal.Image.debian_slim(python_version="3.11")
    .apt_install(*hk.APT)
    .pip_install("torch==2.5.1", "diffusers==0.32.2", "transformers==4.48.0", "accelerate==1.2.1",
                 "safetensors==0.4.5", "huggingface_hub==0.30.2", "pillow==11.0.0", "numpy<2")
    .env({"HF_HUB_DISABLE_PROGRESS_BARS": "1"})
))
app = modal.App(APP_NAME, image=image)


@app.function(volumes={hk.WEIGHTS_DIR: hk.WEIGHTS}, timeout=hk.PREPARE_TIMEOUT, cpu=1.0, memory=4096,
              scaledown_window=hk.SCALEDOWN)
def prepare() -> dict:
    import os
    import time
    t = time.time()
    dst = f"{hk.WEIGHTS_DIR}/sdxl"
    if not os.path.exists(f"{dst}/unet/diffusion_pytorch_model.fp16.safetensors"):
        try:
            hk.hf_download(SDXL, dst, SDXL_FILES, revision=SDXL_REV)
        except Exception:  # noqa: BLE001 - pinned revision missing: take main
            hk.hf_download(SDXL, dst, SDXL_FILES)
    vdst = f"{hk.WEIGHTS_DIR}/sdxl-vae-fp16-fix"
    if not os.path.exists(f"{vdst}/diffusion_pytorch_model.safetensors"):
        hk.hf_download(VAE_FIX, vdst, ["config.json", "diffusion_pytorch_model.safetensors"])
    hk.WEIGHTS.commit()
    return {"seconds": round(time.time() - t, 1), "gib": hk.dir_gib(dst) + hk.dir_gib(vdst)}


@app.cls(**hk.cls_resources(), timeout=hk.GPU_TIMEOUT, scaledown_window=hk.SCALEDOWN,
         max_containers=1, volumes={hk.WEIGHTS_DIR: hk.WEIGHTS, hk.DATA_DIR: hk.DATA})
class Faces:
    @modal.enter()
    def load(self):
        import time

        import torch
        from diffusers import AutoencoderKL, StableDiffusionXLPipeline
        t = time.time()
        self.device = "cpu" if hk.ON_CPU else "cuda"
        dt = torch.float32 if hk.ON_CPU else torch.float16
        if hk.ON_CPU:
            torch.set_num_threads(int(hk.CPU_CORES))
        vae = AutoencoderKL.from_pretrained(f"{hk.WEIGHTS_DIR}/sdxl-vae-fp16-fix", torch_dtype=dt)
        self.pipe = StableDiffusionXLPipeline.from_pretrained(
            f"{hk.WEIGHTS_DIR}/sdxl", vae=vae, torch_dtype=dt, variant="fp16", use_safetensors=True,
        ).to(self.device)
        self.pipe.set_progress_bar_config(disable=True)
        self.load_s = round(time.time() - t, 2)

    @modal.method()
    def generate(self, gallery: dict, ids: list[str] | None = None, steps: int | None = None) -> dict:
        """gallery = plugins/avatar/presenters.json. Returns {"faces": [{"id", "png", "meta"}], "timings"}."""
        import io
        import json
        import os
        import time

        import torch
        out, t0 = [], time.time()
        os.makedirs(f"{hk.DATA_DIR}/presenters", exist_ok=True)
        for p in gallery["presenters"]:
            if ids and p["id"] not in ids:
                continue
            prompt = f"{p['subject']}, {p['set']}, {gallery['style']}"
            t = time.time()
            img = self.pipe(prompt=prompt, negative_prompt=gallery["negative"], width=gallery["width"],
                            height=gallery["height"], num_inference_steps=int(steps or gallery["steps"]),
                            guidance_scale=gallery["guidance"],
                            generator=torch.Generator(self.device).manual_seed(int(p["seed"]))).images[0]
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            meta = {"id": p["id"], "name": p["name"], "voice_group": p["voice_group"], "seed": p["seed"],
                    "prompt": prompt, "negative": gallery["negative"], "model": SDXL, "licence": "CreativeML OpenRAIL++-M",
                    "synthetic": True, "real_person": False, "adult": True, "ai_generated_presenter": True,
                    "steps": int(steps or gallery["steps"]), "device": hk.DEVICE,
                    "seconds": round(time.time() - t, 2)}
            with open(f"{hk.DATA_DIR}/presenters/{p['id']}.png", "wb") as fh:
                fh.write(buf.getvalue())
            with open(f"{hk.DATA_DIR}/presenters/{p['id']}.json", "w") as fh:
                json.dump(meta, fh, indent=2)
            out.append({"id": p["id"], "png": buf.getvalue(), "meta": meta})
        hk.DATA.commit()
        return {"faces": out, "timings": {"load_s": self.load_s, "generate_s": round(time.time() - t0, 2)}}
