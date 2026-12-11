import json
import subprocess
import sys
from datetime import datetime, timedelta, timezone

import pytest

from gpu import budget


def test_call_cost_uses_rates_and_safety():
    # 100 s on a T4 with 2 cores and 16 GiB, plus the 2 s scaledown window, plus 10%
    s = 102
    expected = (s * 0.000150 + s * 2 * 0.0000131 + s * 16 * 0.00000222) * 1.10
    assert budget.call_cost("T4", 100) == pytest.approx(expected, rel=1e-6)
    assert budget.call_cost("L4", 100) > budget.call_cost("T4", 100) > budget.call_cost(None, 100)
    with pytest.raises(ValueError):
        budget.call_cost("H100x", 1)


def test_reserve_refuses_past_cap_and_cap_cannot_be_raised_by_file():
    led = budget.load(json.dumps({"cap_usd": 999, "entries": [{"usd": 2.95, "kind": "run"}]}))
    assert led["cap_usd"] == budget.CAP_USD == 3.0
    with pytest.raises(budget.BudgetRefused):
        budget.reserve(led, workflow="w", candidate="c", gpu="L4", budget_gpu_s=600)
    # a tiny run still fits
    e = budget.reserve(led, workflow="w", candidate="c", gpu="T4", budget_gpu_s=60)
    assert e["state"] == "reserved" and led["total_usd"] <= 3.0


def test_reserve_then_settle_replaces_worst_case():
    led = budget.load("")
    e = budget.reserve(led, workflow="w", candidate="musetalk", gpu="T4", budget_gpu_s=300, cpu_budget_s=600)
    reserved = led["total_usd"]
    assert reserved == pytest.approx(e["usd"])
    budget.settle(led, e["id"], gpu_s=0, calls=[{"gpu": "T4", "seconds": 40}, {"gpu": None, "seconds": 100,
                                                                                    "cores": 1, "mem_gib": 4}],
                  volume_gib=5.0)
    assert 0 < led["total_usd"] < reserved
    assert led["volume_gib"] == 5.0
    with pytest.raises(KeyError):
        budget.settle(led, "nope", gpu_s=1)


def test_storage_accrues_between_runs():
    t0 = datetime(2026, 12, 10, tzinfo=timezone.utc)
    led = budget.empty_ledger()
    led["volume_gib"], led["volume_gib_at"] = 30.0, t0.isoformat()
    usd = budget.accrue_storage(led, now=t0 + timedelta(days=10))
    assert usd == pytest.approx(30 * 10 * 0.09 / 30 * 1.1)
    assert led["total_usd"] == pytest.approx(usd)


def test_gpu_budget_enforces_timeouts():
    g = budget.GpuBudget(100, min_call_s=30)
    assert g.timeout_for_next(900) == 98
    g.spend(60)
    assert g.timeout_for_next(900) == 36
    g.spend(10)
    with pytest.raises(budget.BudgetRefused):
        g.timeout_for_next(900)


def test_ledger_cli_reserve_refuse_and_settle(tmp_path):
    lin, lout, ent = tmp_path / "in.json", tmp_path / "out.json", tmp_path / "e.json"
    run = lambda *a: subprocess.run([sys.executable, "ci/modal_ledger.py", *map(str, a)], capture_output=True, text=True)
    p = run("reserve", lin, lout, ent, "--workflow", "t", "--candidate", "c", "--gpu", "T4", "--budget-gpu-s", 120)
    assert p.returncode == 0, p.stderr
    eid = json.loads(ent.read_text())["id"]
    usage = tmp_path / "u.json"
    usage.write_text(json.dumps({"calls": [{"gpu": "T4", "seconds": 30}], "volume_gib": 1.0}))
    p = run("settle", lout, lout, eid, usage)
    assert p.returncode == 0, p.stderr
    led = json.loads(lout.read_text())
    assert led["entries"][-1]["state"] == "settled"
    # a huge request is refused with exit 3
    p = run("reserve", lout, lout, ent, "--workflow", "t", "--candidate", "c", "--gpu", "L4", "--budget-gpu-s", 99999)
    assert p.returncode == 3 and json.loads(ent.read_text())["refused"] is True
