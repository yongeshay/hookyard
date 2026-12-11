"""Capacity from the bake-off winner: python ci/m3_capacity.py bakeoff.json capacity.json

Uses the winner's measured warm seconds per second of footage and its measured cold start. Volume storage that
stays (the winner's weights plus the presenter gallery) is taken off the credits first.
"""
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from gpu import capacity  # noqa: E402

KEEP_GIB = {"musetalk": 3.9, "latentsync": 5.4, "echomimic": 12.3}  # weights that stay cached for the winner
GALLERY_GIB = 0.05


def main(src: str, dst: str) -> int:
    st = json.load(open(src))
    out = {"updated": datetime.now(timezone.utc).isoformat(), "winner": st.get("winner"),
           "footage_per_base_video_s": capacity.FOOTAGE_PER_VIDEO_S,
           "assumptions": "one container start per base video (25 s base + 20 hooks x 3 s); warm rate measured on the "
                          "winner; prices from modal.com/pricing on 2026-12-10 plus 10% margin; storage of cached weights "
                          "taken off the credits", "scenarios": {}}
    for name in [st.get("winner"), st.get("fallback")]:
        c = st.get("candidates", {}).get(name or "", {})
        if not c.get("ran"):
            continue
        gib = KEEP_GIB.get(name.split("@")[0], 5.0) + GALLERY_GIB
        out["scenarios"][name] = {
            "gpu": c["gpu"] or "none (CPU container)", "device": c.get("device", "t4"), "gpu_s_per_s_warm": c["gpu_s_per_s_warm"], "cold_start_s": c["cold_start_s"],
            "at_5_usd": capacity.capacity(c["gpu"], c["gpu_s_per_s_warm"], c["cold_start_s"], 5.0, gib),
            "at_30_usd": capacity.capacity(c["gpu"], c["gpu_s_per_s_warm"], c["cold_start_s"], 30.0, gib),
        }
    json.dump(out, open(dst, "w"), indent=2, sort_keys=True)
    print(json.dumps(out, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
