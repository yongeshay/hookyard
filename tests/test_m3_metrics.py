import json
import os
import sys

import pytest

from gpu import budget, capacity

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "ci"))


def test_capacity_maths_matches_plan():
    assert capacity.FOOTAGE_PER_VIDEO_S == 85
    c5 = capacity.capacity("T4", warm_gpu_s_per_s=2.0, cold_start_s=60, credits_usd=5.0, storage_gib=4.0)
    c30 = capacity.capacity("T4", warm_gpu_s_per_s=2.0, cold_start_s=60, credits_usd=30.0, storage_gib=4.0)
    r = capacity.rate_per_s("T4")
    per_video = (60 + budget.SCALEDOWN_S + 85 * 2.0) * r
    assert c5["usd_per_base_video_85s"] == pytest.approx(per_video, rel=1e-3)
    usable5 = 5.0 - 4.0 * 0.09 * 1.1
    assert c5["base_videos_per_month"] == pytest.approx(usable5 / per_video, rel=1e-2)
    assert c30["base_videos_per_week"] > 6 * c5["base_videos_per_week"]
    assert c5["finished_videos_per_week"] == pytest.approx(c5["base_videos_per_week"] * 20, abs=20)
    with pytest.raises(ValueError):
        capacity.capacity("T4", 0, 0, 5)


def test_sync_score_separates_synced_from_unsynced():
    np = pytest.importorskip("numpy")
    import m3_sync_score as s
    rng = np.random.default_rng(0)
    n = 125
    energy = np.abs(rng.normal(0, 1, n)).cumsum() % 3 + 0.05 + 0.5 * np.sin(np.arange(n) / 3) ** 2
    mouth = 0.02 * np.log(energy + 1e-4) + rng.normal(0, 0.002, n)
    good = s.score_series(np.roll(mouth, 1), energy)  # mouth one frame late
    assert good["sync_r"] > 0.6 and good["pass"] and good["best_lag_frames"] == 1
    frozen = s.score_series(np.zeros(n), energy)
    assert frozen["sync_r"] == 0 and not frozen["pass"]
    noise = s.score_series(rng.normal(0, 1, n), energy)
    assert not noise["pass"]


def test_bakeoff_winner_rule():
    import m3_bakeoff as b
    cands = {
        "musetalk": {"ran": True, "sync": {"pass": True, "sync_r": 0.4}, "est_cost_per_footage_minute_usd": 0.05},
        "latentsync": {"ran": True, "sync": {"pass": True, "sync_r": 0.5}, "est_cost_per_footage_minute_usd": 0.20},
        "echomimic": {"ran": False},
        "voice": {"ran": True},
    }
    assert b.choose(cands)[:2] == ("musetalk", "latentsync")
    cands["musetalk"]["sync"]["pass"] = False
    assert b.choose(cands)[:2] == ("latentsync", None)
    assert b.choose({"echomimic": {"ran": False}})[0] is None
    for n in (3, 5, 25):
        assert n in b.LINES and "Fernwick" in b.LINES[n]
