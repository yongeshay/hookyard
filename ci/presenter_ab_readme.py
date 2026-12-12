#!/usr/bin/env python3
"""README.txt for real/presenter-ab/ on the samples branch, from status/presenter-ab.json (plain words, for the owner).

  python ci/presenter_ab_readme.py report/presenter-ab.json report/README.txt
"""
from __future__ import annotations

import json
import sys

ORDER = ("musetalk", "motion-realtime", "motion-full")
NAMES = {"musetalk": "1  musetalk.mp4         the CURRENT route: MuseTalk redraws the mouth on a still photo",
         "motion-realtime": "2  motion-realtime.mp4  NEW route: whole head animated from the voice (talkinghead, realtime renderer)",
         "motion-full": "3  motion-full.mp4      NEW route with the bigger original decoder (sharper, about 3x the compute)"}


def g(d: dict, *path, default="-"):
    for p in path:
        if not isinstance(d, dict) or p not in d:
            return default
        d = d[p]
    return d


def main(src: str, dst: str) -> int:
    try:
        r = json.load(open(src))
    except (OSError, ValueError):
        r = {"candidates": {}}
    lines = ["PRESENTER BAKE-OFF - same synthetic portrait (h01), same ~8 seconds of voice (Kokoro bf_emma, the voice of the sample spec-test video).",
             "Synthetic face (a generated person who does not exist). Internal test, never published, not affiliated with any brand.",
             "", "Files (play them side by side, with sound):"]
    for c in ORDER:
        if c in r.get("candidates", {}):
            lines.append("  " + NAMES[c])
    lines += ["  <name>_spread.jpg = 12 frames across the clip; <name>_run.jpg = 6 consecutive frames of the face", "",
              "Measured on the runner (PROXIES: they count movement, they do not judge whether it looks good):", ""]
    hdr = f"{'':26}" + "".join(f"{c:>17}" for c in ORDER if c in r.get("candidates", {}))
    lines.append(hdr)
    rows = [("head turn (yaw sd, deg)", ("head_pose_std_deg", "yaw")), ("head nod (pitch sd, deg)", ("head_pose_std_deg", "pitch")),
            ("head tilt (roll sd, deg)", ("head_pose_std_deg", "roll")), ("blinks in 8 s", ("blinks", "count")),
            ("mouth opening range", ("mouth", "open_p95_minus_p5")), ("mouth vs voice r", ("sync_proxy", "sync_r")),
            ("  chance level r", ("sync_proxy", "null_r")), ("face shape drift % (p95)", ("identity_shape_drift_pct_iod", "p95")),
            ("face shimmer (lower=calmer)", ("flicker", "face_second_diff")),
            ("mouth sharpness vs photo", ("mouth_sharpness", "vs_source")),
            ("CPU s per video second", ("compute_s_per_footage_s",)), ("file size (bytes)", ("file_bytes",))]
    for label, path in rows:
        lines.append(f"{label:26}" + "".join(f"{str(g(r['candidates'][c], *path)):>17}" for c in ORDER if c in r["candidates"]))
    lines += ["", "How to read it: the current route barely moves the head (near-zero pose numbers; what moves is the whole",
              "frame's idle sway) and never blinks. The new route turns, nods and tilts the head and opens the mouth about",
              "2.5x wider. Blinks come every 2.4 to 4 s after the first few seconds, so an 8 s clip shows 0 to 2 (a 23 s",
              "video showed 4). 'mouth vs voice r' only says the mouth opens when the voice is loud (0.3-0.6 is typical even",
              "for real video). 'face shimmer' and 'shape drift' rise mostly BECAUSE the head moves; they are not an",
              "artefact score. Full numbers: status/presenter-ab.json on ci-status.",
              f"Runner minutes for this bake-off: {g(r, 'runner_minutes', 'total_billed')}."]
    open(dst, "w").write("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
