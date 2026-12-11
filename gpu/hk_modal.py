"""Shared Modal pieces: the two Volumes and common image steps. Imported by every gpu/app_*.py.

Volumes
- `hookyard-weights` mounted at /weights: model weights, downloaded once by each app's CPU `prepare` function.
  Can be emptied after the bake-off to stop paying for storage ($0.09 per GiB-month).
- `hookyard-data` mounted at /data: presenter portraits and stored files (served read-only by app_storage).

Every function sets a timeout and scaledown_window=2 (the minimum), so an idle GPU container is gone within
seconds. Callers also pass a per-call timeout derived from the run's GPU-seconds budget (see gpu/budget.py).
"""
from __future__ import annotations

import os

import modal

WEIGHTS = modal.Volume.from_name("hookyard-weights", create_if_missing=True)
DATA = modal.Volume.from_name("hookyard-data", create_if_missing=True)
WEIGHTS_DIR, DATA_DIR = "/weights", "/data"

SCALEDOWN = 2
GPU_TIMEOUT = 900      # hard ceiling per call; the runner lowers it per call from the budget
PREPARE_TIMEOUT = 1800  # weight downloads (CPU only)
GPU_CPU, GPU_MEM_MB = 2.0, 16384  # keep in step with gpu/budget.py DEFAULT_CORES / DEFAULT_MEM_GIB

APT = ["ffmpeg", "git", "libgl1", "libglib2.0-0", "wget"]

# Where the model classes run. Set at deploy time (HOOKYARD_DEVICE=cpu modal deploy -m gpu.app_x) and baked into
# the image env, so the container defines the same class as the deploy did. "t4" = GPU (needs a payment method on
# the Modal account); "cpu" = CPU container, app name gets a "-cpu" suffix.
DEVICE = (os.environ.get("HOOKYARD_DEVICE") or "t4").strip().lower()
if DEVICE not in {"t4", "cpu"}:
    raise ValueError(f"HOOKYARD_DEVICE must be t4 or cpu, not {DEVICE!r}")
ON_CPU = DEVICE == "cpu"
CPU_CORES, CPU_MEM_MB = 8.0, 24576  # keep in step with gpu/budget.py CPU_ENGINE_CORES / CPU_ENGINE_MEM_GIB


def app_name(base: str) -> str:
    return base + ("-cpu" if ON_CPU else "")


def cls_resources() -> dict:
    if ON_CPU:
        return {"cpu": CPU_CORES, "memory": CPU_MEM_MB}
    return {"gpu": "T4", "cpu": GPU_CPU, "memory": GPU_MEM_MB}


def device_env(image: modal.Image) -> modal.Image:
    return image.env({"HOOKYARD_DEVICE": DEVICE})


def with_shared(image: modal.Image) -> modal.Image:
    """Add our own helper modules last (Modal requires local files to be the final image step)."""
    return image.add_local_python_source("gpu")


def hf_download(repo_id: str, local_dir: str, allow_patterns: list[str] | None = None,
                revision: str | None = None) -> None:
    from huggingface_hub import snapshot_download
    snapshot_download(repo_id=repo_id, local_dir=local_dir, allow_patterns=allow_patterns, revision=revision)


def dir_gib(path: str) -> float:
    import os
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return round(total / 2**30, 3)
