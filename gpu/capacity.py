"""Turn measured seconds into a monthly and weekly footage ceiling. Pure Python, tested offline.

Plan maths (docs/PLAN.md): one base video = 25 s base + 20 hooks x 3 s = 85 s of presenter footage when all 20
variants are made. A run of one base video starts one GPU container (cold start + model load once), then renders
85 s of footage at the measured warm rate.
"""
from __future__ import annotations

from . import budget

BASE_S, HOOKS, HOOK_S = 25, 20, 3
FOOTAGE_PER_VIDEO_S = BASE_S + HOOKS * HOOK_S  # 85
WEEKS_PER_MONTH = 52 / 12
PLAN_BASE_VIDEOS_PER_WEEK = 62


def rate_per_s(gpu: str | None, cores: float | None = None, mem_gib: float | None = None) -> float:
    """USD per second a model container is alive (GPU + CPU + memory, with the safety margin).
    gpu=None means a CPU-only model container (budget.CPU_ENGINE_CORES / CPU_ENGINE_MEM_GIB by default)."""
    if cores is None:
        cores = budget.DEFAULT_CORES if gpu else budget.CPU_ENGINE_CORES
    if mem_gib is None:
        mem_gib = budget.DEFAULT_MEM_GIB if gpu else budget.CPU_ENGINE_MEM_GIB
    g = budget.GPU_RATE[gpu] if gpu else 0.0
    return (g + cores * budget.CPU_CORE_RATE + mem_gib * budget.MEM_GIB_RATE) * budget.SAFETY


def capacity(gpu: str | None, warm_gpu_s_per_s: float, cold_start_s: float, credits_usd: float,
             storage_gib: float = 0.0) -> dict:
    """warm_gpu_s_per_s: container seconds per second of finished footage once loaded (includes face prep,
    blending and encoding inside the call). cold_start_s: container boot + model load, paid once per base video."""
    if warm_gpu_s_per_s <= 0:
        raise ValueError("warm_gpu_s_per_s must be > 0")
    r = rate_per_s(gpu)
    storage_usd = storage_gib * budget.VOLUME_GIB_MONTH * budget.SAFETY
    usable = max(credits_usd - storage_usd, 0.0)
    per_video_s = cold_start_s + budget.SCALEDOWN_S + FOOTAGE_PER_VIDEO_S * warm_gpu_s_per_s
    usd_per_video = per_video_s * r
    videos_month = usable / usd_per_video
    return {
        "credits_usd": credits_usd,
        "storage_usd_month": round(storage_usd, 3),
        "usd_per_footage_minute": round(60 * warm_gpu_s_per_s * r, 4),
        "usd_per_base_video_85s": round(usd_per_video, 4),
        "footage_minutes_per_month": round(videos_month * FOOTAGE_PER_VIDEO_S / 60, 1),
        "base_videos_per_month": round(videos_month, 1),
        "base_videos_per_week": round(videos_month / WEEKS_PER_MONTH, 1),
        "finished_videos_per_week": round(videos_month / WEEKS_PER_MONTH * HOOKS, 0),
        "plan_target_base_videos_per_week": PLAN_BASE_VIDEOS_PER_WEEK,
        "share_of_plan_target": round(videos_month / WEEKS_PER_MONTH / PLAN_BASE_VIDEOS_PER_WEEK, 3),
    }
