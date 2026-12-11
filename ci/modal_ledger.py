"""Reserve and settle Modal spend on the ledger (status/modal-ledger.json on ci-status).

  python ci/modal_ledger.py reserve LEDGER_IN LEDGER_OUT ENTRY_OUT --workflow W --candidate C --gpu T4 \
      --budget-gpu-s 300 [--cpu-budget-s 600] [--extra-gib 6]
      exit 0: reservation written; exit 3: refused (cap would be passed), ENTRY_OUT holds the reason.
  python ci/modal_ledger.py settle LEDGER_IN LEDGER_OUT ENTRY_ID USAGE_JSON
      USAGE_JSON = {"calls": [{"gpu", "seconds", "cores", "mem_gib", "what"}], "volume_gib": float|null, "note": str}
  python ci/modal_ledger.py show LEDGER_IN

LEDGER_IN may be missing or empty (first run). Nothing secret is read or written.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from gpu import budget  # noqa: E402


def _read(path: str) -> dict:
    text = open(path).read() if path and os.path.exists(path) else ""
    return budget.load(text)


def _write(path: str, led: dict) -> None:
    with open(path, "w") as fh:
        fh.write(budget.dumps(led))


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("reserve")
    r.add_argument("ledger_in"); r.add_argument("ledger_out"); r.add_argument("entry_out")
    r.add_argument("--workflow", required=True); r.add_argument("--candidate", required=True)
    r.add_argument("--gpu", default=""); r.add_argument("--budget-gpu-s", type=float, required=True)
    r.add_argument("--cpu-budget-s", type=float, default=0.0); r.add_argument("--extra-gib", type=float, default=0.0)
    r.add_argument("--cores", type=float, default=budget.DEFAULT_CORES)
    r.add_argument("--mem-gib", type=float, default=budget.DEFAULT_MEM_GIB)
    r.add_argument("--milestone", default=None, help="also enforce this milestone's sub-cap (gpu/budget.py MILESTONE_CAPS)")
    s = sub.add_parser("settle")
    s.add_argument("ledger_in"); s.add_argument("ledger_out"); s.add_argument("entry_id"); s.add_argument("usage")
    sh = sub.add_parser("show")
    sh.add_argument("ledger_in")
    a = ap.parse_args(argv)

    led = _read(a.ledger_in)
    if a.cmd == "show":
        print(json.dumps({"total_usd": led["total_usd"], "cap_usd": led["cap_usd"],
                          "left_usd": round(led["cap_usd"] - led["total_usd"], 4),
                          "milestones": {m: {"spent_usd": budget.milestone_total(led, m), "cap_usd": c}
                                         for m, c in budget.MILESTONE_CAPS.items()}}))
        return 0
    if a.cmd == "reserve":
        try:
            e = budget.reserve(led, workflow=a.workflow, candidate=a.candidate, gpu=a.gpu or None,
                               budget_gpu_s=a.budget_gpu_s, cpu_budget_s=a.cpu_budget_s, extra_gib=a.extra_gib,
                               cores=a.cores, mem_gib=a.mem_gib, milestone=a.milestone)
        except budget.BudgetRefused as exc:
            with open(a.entry_out, "w") as fh:
                json.dump({"refused": True, "reason": str(exc), "total_usd": led["total_usd"], "milestone": a.milestone,
                           "cap_usd": led["cap_usd"]}, fh)
            print(f"REFUSED: {exc}")
            return 3
        _write(a.ledger_out, led)
        with open(a.entry_out, "w") as fh:
            json.dump(e, fh)
        print(f"reserved ${e['usd']:.4f} (ledger total now ${led['total_usd']:.4f} of ${led['cap_usd']:.2f})")
        return 0
    usage = json.load(open(a.usage)) if os.path.exists(a.usage) else {}
    calls = usage.get("calls") or []
    gpu_s = sum(float(c["seconds"]) for c in calls if c.get("gpu"))
    cpu_s = sum(float(c["seconds"]) for c in calls if not c.get("gpu"))
    try:
        budget.settle(led, a.entry_id, gpu_s=gpu_s, cpu_s=cpu_s, calls=calls or None,
                      volume_gib=usage.get("volume_gib"), note=usage.get("note", ""))
    except KeyError:
        print("reservation not found on the ledger; leaving it untouched", file=sys.stderr)
        return 1
    _write(a.ledger_out, led)
    print(f"settled: ledger total ${led['total_usd']:.4f} of ${led['cap_usd']:.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
