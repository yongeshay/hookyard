#!/usr/bin/env python3
"""One synthetic presenter portrait with SDXL base 1.0 on a CPU (no GPU, no Modal). Run once per presenter, never per video.

  python ci/make_portrait.py --spec assets/presenters/h01.json --weights ~/hk-models/sdxl --out out/h01.png

The spec JSON (assets/presenters/<id>.json) holds the prompt, seed, size and steps; the script writes the PNG and a run
record (seconds per step, peak memory) next to it. Synthetic adult who does not exist: the prompt names no person, no
celebrity and no "in the style of"; the negative prompt excludes minors.

Memory: a 2 vCPU / 7 GB GitHub runner cannot hold SDXL's UNet in fp32 (10.3 GB). The UNet is kept in bfloat16 and each
layer is cast to fp32 only while it runs (diffusers layerwise casting), so it computes in fp32 with about 5 GB resident.
The two text encoders run first in fp32 and are freed before the UNet loads. The VAE (fp16-fix, MIT) decodes in fp32,
tiled.
"""
from __future__ import annotations

import argparse
import gc
import json
import os
import resource
import sys
import time

SDXL = "stabilityai/stable-diffusion-xl-base-1.0"
SDXL_REV = "462165984030d82259a11f4367a4eed129e94a7b"
VAE_FIX = "madebyollin/sdxl-vae-fp16-fix"
SDXL_FILES = ["model_index.json", "scheduler/*", "tokenizer/*", "tokenizer_2/*",
              "text_encoder/config.json", "text_encoder/model.fp16.safetensors",
              "text_encoder_2/config.json", "text_encoder_2/model.fp16.safetensors",
              "unet/config.json", "unet/diffusion_pytorch_model.fp16.safetensors"]


def download(weights: str) -> None:
    from huggingface_hub import snapshot_download
    if not os.path.exists(os.path.join(weights, "sdxl", "unet", "diffusion_pytorch_model.fp16.safetensors")):
        snapshot_download(SDXL, local_dir=os.path.join(weights, "sdxl"), allow_patterns=SDXL_FILES, revision=SDXL_REV)
    if not os.path.exists(os.path.join(weights, "sdxl-vae-fp16-fix", "diffusion_pytorch_model.safetensors")):
        snapshot_download(VAE_FIX, local_dir=os.path.join(weights, "sdxl-vae-fp16-fix"),
                          allow_patterns=["config.json", "diffusion_pytorch_model.safetensors"])


def rss_gb() -> float:
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6, 2)


def now_gb() -> float:
    try:
        with open("/proc/self/status") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1e6, 2)
    except OSError:
        pass
    return -1.0


def generate(spec: dict, weights: str, out_png: str, compute: str = "fp32") -> dict:
    import torch
    from diffusers import (AutoencoderKL, DPMSolverMultistepScheduler, StableDiffusionXLPipeline,
                           UNet2DConditionModel)
    from transformers import CLIPTextModel, CLIPTextModelWithProjection, CLIPTokenizer
    torch.set_num_threads(os.cpu_count() or 2)
    root = os.path.join(weights, "sdxl")
    rec: dict = {"compute": compute, "threads": torch.get_num_threads()}
    t0 = time.time()
    # 1) prompt embeddings with the text encoders in fp32, then free them
    te1 = CLIPTextModel.from_pretrained(root, subfolder="text_encoder", variant="fp16", torch_dtype=torch.float32)
    te2 = CLIPTextModelWithProjection.from_pretrained(root, subfolder="text_encoder_2", variant="fp16", torch_dtype=torch.float32)
    tok1 = CLIPTokenizer.from_pretrained(root, subfolder="tokenizer")
    tok2 = CLIPTokenizer.from_pretrained(root, subfolder="tokenizer_2")
    enc = StableDiffusionXLPipeline(vae=None, text_encoder=te1, text_encoder_2=te2, tokenizer=tok1, tokenizer_2=tok2,
                                    unet=None, scheduler=None)
    with torch.no_grad():
        pe, npe, ppe, nppe = enc.encode_prompt(prompt=spec["prompt"], negative_prompt=spec["negative"], device="cpu",
                                               num_images_per_prompt=1, do_classifier_free_guidance=True)
    del enc, te1, te2
    gc.collect()
    rec["text_s"] = round(time.time() - t0, 1)
    # 2) UNet: bf16 storage; fp32 compute layer by layer (or bf16 compute where the CPU has it, for previews)
    t = time.time()
    unet = UNet2DConditionModel.from_pretrained(root, subfolder="unet", variant="fp16", torch_dtype=torch.bfloat16)
    if compute == "fp32":
        unet.enable_layerwise_casting(storage_dtype=torch.bfloat16, compute_dtype=torch.float32)
        # normalisation layers are skipped by layerwise casting; keep them (small) in fp32 so inputs and weights match
        for m in unet.modules():
            if isinstance(m, (torch.nn.GroupNorm, torch.nn.LayerNorm)):
                m.float()
        dtype = torch.float32
    else:
        dtype = torch.bfloat16
    vae = AutoencoderKL.from_pretrained(os.path.join(weights, "sdxl-vae-fp16-fix"), torch_dtype=torch.float32)
    vae.enable_tiling()
    sched = DPMSolverMultistepScheduler.from_pretrained(root, subfolder="scheduler", use_karras_sigmas=True,
                                                        algorithm_type="dpmsolver++")
    pipe = StableDiffusionXLPipeline(vae=vae, text_encoder=None, text_encoder_2=None, tokenizer=tok1, tokenizer_2=tok2,
                                     unet=unet, scheduler=sched)
    pipe.set_progress_bar_config(disable=True)
    rec["load_s"] = round(time.time() - t, 1)
    steps_t: list[float] = []
    last = [time.time()]

    def on_step(_pipe, i, _t, kw):
        now = time.time()
        steps_t.append(round(now - last[0], 1))
        last[0] = now
        print(f"step {i + 1}/{spec['steps']} {steps_t[-1]} s  (rss {now_gb()} GB, peak {rss_gb()} GB)", flush=True)
        return kw
    t = time.time()
    with torch.no_grad():
        img = pipe(prompt_embeds=pe.to(dtype), negative_prompt_embeds=npe.to(dtype), pooled_prompt_embeds=ppe.to(dtype),
                   negative_pooled_prompt_embeds=nppe.to(dtype), width=int(spec["width"]), height=int(spec["height"]),
                   num_inference_steps=int(spec["steps"]), guidance_scale=float(spec["guidance"]),
                   generator=torch.Generator("cpu").manual_seed(int(spec["seed"])), callback_on_step_end=on_step,
                   output_type="latent").images
        rec["denoise_s"] = round(time.time() - t, 1)
        pipe.unet = None                                         # free the UNet (about 5 GB) before the VAE decode
        del unet
        gc.collect()
        t = time.time()
        lat = img.float() / vae.config.scaling_factor           # the VAE always decodes in fp32 (tiled)
        dec = vae.decode(lat).sample
    img = pipe.image_processor.postprocess(dec, output_type="pil")[0]
    rec["decode_s"] = round(time.time() - t, 1)
    rec["seconds_per_step"] = steps_t
    os.makedirs(os.path.dirname(os.path.abspath(out_png)), exist_ok=True)
    img.save(out_png)
    rec["total_s"] = round(time.time() - t0, 1)
    rec["peak_rss_gb"] = rss_gb()
    return rec


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--spec", required=True)
    ap.add_argument("--weights", default=os.path.expanduser("~/hk-models"))
    ap.add_argument("--out", required=True)
    ap.add_argument("--record", default="")
    ap.add_argument("--compute", choices=["fp32", "bf16"], default="fp32")
    ap.add_argument("--seed", type=int, default=None, help="override the spec's seed (previews)")
    ap.add_argument("--steps", type=int, default=None)
    ap.add_argument("--download", action="store_true")
    a = ap.parse_args(argv)
    spec = json.load(open(a.spec))["generation"]
    if a.seed is not None:
        spec["seed"] = a.seed
    if a.steps is not None:
        spec["steps"] = a.steps
    if a.download:
        download(a.weights)
    rec = generate(spec, a.weights, a.out, a.compute)
    rec.update({"seed": spec["seed"], "steps": spec["steps"], "width": spec["width"], "height": spec["height"]})
    print(json.dumps(rec))
    if a.record:
        json.dump(rec, open(a.record, "w"), indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
