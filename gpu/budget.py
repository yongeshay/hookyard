"""Modal spend guard. Pure Python (no modal import) so it is unit-tested offline.

The ledger lives on the `ci-status` branch at `status/modal-ledger.json`:

    {"cap_usd": 3.0, "total_usd": 0.42, "volume_gib": 7.1, "volume_gib_at": "2026-12-10T...",
     "entries": [{"id", "ts", "kind": "run"|"storage"|"build", "state": "reserved"|"settled",
                  "workflow", "candidate", "gpu", "gpu_s", "cpu_s", "usd", "note"}]}

Flow for every workflow run that touches Modal:
  1. reserve(): read the ledger, compute the worst case for this run (its GPU-seconds budget at the GPU's rate,
     plus CPU, plus a margin, plus storage accrued since the last entry) and refuse if total + worst case > cap.
     Otherwise append a "reserved" entry for the worst case and push the ledger. If the run then crashes, the
     reservation stays on the books (we over-count, never under-count).
  2. settle(): replace the reservation by the measured cost.

Cost model (Modal list prices read from https://modal.com/pricing on 2026-12-10):
  billed seconds of a call ~= client wall time of the call (includes cold start and model load) + scaledown window.
  usd = gpu_s * gpu_rate + cpu_s * cores * cpu_rate + cpu_s * mem_gib * mem_rate, times SAFETY.
"""
from __future__ import annotations

import json
import math
import uuid
from datetime import datetime, timezone

CAP_USD = 3.0  # total Modal budget for the whole build. Do not raise it here; the lead decides.
# Per-milestone sub-caps inside CAP_USD (runs tagged with that milestone; storage accrual is not a milestone's run).
MILESTONE_CAPS = {"m8": 1.50}
SAFETY = 1.10  # 10% on top of every estimate (rounding, request overheads, price drift)

# USD per second (Modal list price, 2026-12-10)
GPU_RATE = {"T4": 0.000150, "L4": 0.000206, "A10": 0.000275, "A10G": 0.000275, "L40S": 0.000553}
CPU_CORE_RATE = 0.0000131  # per physical core per second
MEM_GIB_RATE = 0.00000222  # per GiB per second
VOLUME_GIB_MONTH = 0.09    # per GiB per month
SCALEDOWN_S = 2            # every Modal function here uses scaledown_window=2

# Resources each GPU class declares in gpu/*.py (kept in step by tests/test_budget.py)
DEFAULT_CORES = 2.0
DEFAULT_MEM_GIB = 16.0
# CPU-only model containers (HOOKYARD_DEVICE=cpu, used while the account cannot run GPUs)
CPU_ENGINE_CORES = 8.0
CPU_ENGINE_MEM_GIB = 24.0


class BudgetRefused(Exception):
    """Starting this run could push the ledger past the cap."""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def call_cost(gpu: str | None, seconds: float, cores: float = DEFAULT_CORES, mem_gib: float = DEFAULT_MEM_GIB) -> float:
    """Estimated USD for one container that was alive `seconds` (pass the client wall time; scaledown is added)."""
    if seconds < 0:
        raise ValueError("seconds must be >= 0")
    s = seconds + SCALEDOWN_S
    gpu_usd = 0.0
    if gpu:
        if gpu not in GPU_RATE:
            raise ValueError(f"unknown GPU {gpu!r}; known: {sorted(GPU_RATE)}")
        gpu_usd = s * GPU_RATE[gpu]
    usd = gpu_usd + s * cores * CPU_CORE_RATE + s * mem_gib * MEM_GIB_RATE
    return round(usd * SAFETY, 6)


def storage_cost(gib: float, days: float) -> float:
    return round(max(gib, 0.0) * max(days, 0.0) * VOLUME_GIB_MONTH / 30.0 * SAFETY, 6)


def empty_ledger(cap: float = CAP_USD) -> dict:
    return {"cap_usd": cap, "total_usd": 0.0, "volume_gib": 0.0, "volume_gib_at": None, "entries": []}


def load(text: str | None) -> dict:
    if not text or not text.strip():
        return empty_ledger()
    led = json.loads(text)
    base = empty_ledger()
    base.update(led)
    base["cap_usd"] = CAP_USD  # the cap in code wins; a ledger file cannot raise it
    recompute(base)
    return base


def recompute(led: dict) -> float:
    led["total_usd"] = round(sum(float(e.get("usd", 0)) for e in led["entries"]), 6)
    return led["total_usd"]


def _days_since(iso: str | None, now: datetime) -> float:
    if not iso:
        return 0.0
    then = datetime.fromisoformat(iso)
    return max((now - then).total_seconds() / 86400.0, 0.0)


def accrue_storage(led: dict, now: datetime | None = None) -> float:
    """Book Volume storage since the last booking (GiB recorded at the end of the last run)."""
    now = now or datetime.now(timezone.utc)
    days = _days_since(led.get("volume_gib_at"), now)
    usd = storage_cost(float(led.get("volume_gib") or 0), days)
    if usd > 0:
        led["entries"].append({"id": uuid.uuid4().hex[:12], "ts": now.isoformat(), "kind": "storage",
                               "state": "settled", "usd": usd,
                               "note": f"{led.get('volume_gib', 0):.2f} GiB for {days:.2f} days"})
    led["volume_gib_at"] = now.isoformat()
    recompute(led)
    return usd


def milestone_total(led: dict, milestone: str) -> float:
    return round(sum(float(e.get("usd", 0)) for e in led["entries"] if e.get("milestone") == milestone), 6)


def worst_case(gpu: str | None, budget_gpu_s: float, cpu_budget_s: float = 0.0,
               cores: float = DEFAULT_CORES, mem_gib: float = DEFAULT_MEM_GIB, storage_gib_days: float = 0.0) -> float:
    """Most this run can cost if every guard holds: its GPU budget fully used plus CPU-only work (downloads)."""
    usd = call_cost(gpu, budget_gpu_s, cores, mem_gib) if budget_gpu_s > 0 else 0.0
    if cpu_budget_s > 0:
        usd += call_cost(None, cpu_budget_s, 1.0, 4.0)
    usd += storage_cost(storage_gib_days, 1.0)
    return round(usd, 6)


def reserve(led: dict, *, workflow: str, candidate: str, gpu: str | None, budget_gpu_s: float,
            cpu_budget_s: float = 0.0, extra_gib: float = 0.0, now: datetime | None = None,
            cores: float = DEFAULT_CORES, mem_gib: float = DEFAULT_MEM_GIB, milestone: str | None = None) -> dict:
    """Book the worst case for a run, or raise BudgetRefused. Returns the reservation entry.
    With `milestone` (e.g. "m8") the run must also fit that milestone's sub-cap in MILESTONE_CAPS.
    `budget_gpu_s` is the model-container seconds budget; for a CPU model container pass gpu=None plus its cores."""
    if budget_gpu_s < 0 or cpu_budget_s < 0:
        raise ValueError("budgets must be >= 0")
    accrue_storage(led, now)
    # a day of storage for what is already there plus what this run may download
    wc = worst_case(gpu, budget_gpu_s, cpu_budget_s, cores=cores, mem_gib=mem_gib,
                    storage_gib_days=float(led.get("volume_gib") or 0) + extra_gib)
    total = recompute(led)
    if total + wc > led["cap_usd"] + 1e-9:
        raise BudgetRefused(f"ledger total ${total:.4f} + worst case ${wc:.4f} would pass the cap ${led['cap_usd']:.2f}")
    if milestone is not None:
        if milestone not in MILESTONE_CAPS:
            raise ValueError(f"unknown milestone {milestone!r}; known: {sorted(MILESTONE_CAPS)}")
        spent = milestone_total(led, milestone)
        if spent + wc > MILESTONE_CAPS[milestone] + 1e-9:
            raise BudgetRefused(f"{milestone} spend ${spent:.4f} + worst case ${wc:.4f} would pass its ${MILESTONE_CAPS[milestone]:.2f} cap")
    entry = {"id": uuid.uuid4().hex[:12], "ts": (now or datetime.now(timezone.utc)).isoformat(), "kind": "run",
             "state": "reserved", "workflow": workflow, "candidate": candidate, "gpu": gpu,
             "budget_gpu_s": budget_gpu_s, "cpu_budget_s": cpu_budget_s, "gpu_s": None, "cpu_s": None,
             "usd": wc, "note": "worst case reserved before the run"}
    if milestone is not None:
        entry["milestone"] = milestone
    led["entries"].append(entry)
    recompute(led)
    return entry


def settle(led: dict, entry_id: str, *, gpu_s: float, cpu_s: float = 0.0, gpu: str | None = None,
           volume_gib: float | None = None, note: str = "", calls: list[dict] | None = None,
           now: datetime | None = None) -> dict:
    """Replace a reservation by the measured cost. `calls` = [{"gpu", "seconds", "cores", "mem_gib"}]
    lets one run mix GPU and CPU containers; otherwise gpu_s and cpu_s are priced with the defaults."""
    for e in led["entries"]:
        if e.get("id") == entry_id:
            break
    else:
        raise KeyError(entry_id)
    if calls:
        usd = sum(call_cost(c.get("gpu"), float(c["seconds"]), float(c.get("cores", DEFAULT_CORES)),
                            float(c.get("mem_gib", DEFAULT_MEM_GIB))) for c in calls)
    else:
        usd = (call_cost(gpu or e.get("gpu"), gpu_s) if gpu_s > 0 else 0.0) + \
              (call_cost(None, cpu_s, 1.0, 4.0) if cpu_s > 0 else 0.0)
    e.update({"state": "settled", "gpu_s": round(gpu_s, 2), "cpu_s": round(cpu_s, 2), "usd": round(usd, 6),
              "note": note or "measured", "settled_at": (now or datetime.now(timezone.utc)).isoformat()})
    if calls:
        e["calls"] = calls
    if volume_gib is not None:
        led["volume_gib"] = round(float(volume_gib), 3)
        led["volume_gib_at"] = (now or datetime.now(timezone.utc)).isoformat()
    recompute(led)
    return e


class GpuBudget:
    """Enforced inside one run: GPU-seconds left for further Modal calls."""

    def __init__(self, budget_gpu_s: float, min_call_s: float = 30.0):
        self.budget = float(budget_gpu_s)
        self.used = 0.0
        self.min_call_s = min_call_s

    @property
    def left(self) -> float:
        return max(self.budget - self.used, 0.0)

    def timeout_for_next(self, cap_s: float) -> int:
        """Timeout for the next call, or raise BudgetRefused when too little is left to be useful."""
        left = self.left - SCALEDOWN_S
        if left < self.min_call_s:
            raise BudgetRefused(f"only {self.left:.0f} GPU-s left of {self.budget:.0f}")
        return int(math.floor(min(left, cap_s)))

    def spend(self, seconds: float) -> None:
        self.used += float(seconds) + SCALEDOWN_S


def dumps(led: dict) -> str:
    return json.dumps(led, indent=2, sort_keys=True) + "\n"
