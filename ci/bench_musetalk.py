#!/usr/bin/env python3
"""Measure the free CPU presenter route on this machine: MuseTalk 1.5 in-process (gpu/musetalk_local.py) on short clips.

  python ci/bench_musetalk.py --still still.png --wav voice.wav --clip-s 3 --decoders taesd,full --out bench.json

Writes compute seconds per second of footage per decoder, with the machine it ran on (nproc, CPU model, memory), and
keeps the clips for a look (`--keep DIR`).
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import resource
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT)]


def machine() -> dict:
    info = {"nproc": os.cpu_count(), "python": platform.python_version()}
    try:
        cpu = [ln.split(":", 1)[1].strip() for ln in open("/proc/cpuinfo") if ln.startswith("model name")]
        info["cpu_model"] = cpu[0] if cpu else None
        flags = next((ln for ln in open("/proc/cpuinfo") if ln.startswith("flags")), "")
        info["avx512"] = "avx512f" in flags
        info["amx"] = "amx_bf16" in flags
        mem = next(ln for ln in open("/proc/meminfo") if ln.startswith("MemTotal"))
        info["mem_gb"] = round(int(mem.split()[1]) / 1e6, 2)
    except OSError:
        pass
    return info


def cut_wav(src: str, dst: str, seconds: float) -> None:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", src, "-t", f"{seconds:.3f}", "-ar", "24000", "-ac", "1", dst], check=True)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--still", required=True)
    ap.add_argument("--wav", required=True)
    ap.add_argument("--clip-s", type=float, default=3.0)
    ap.add_argument("--decoders", default="taesd,full")
    ap.add_argument("--full-clip-s", type=float, default=None, help="shorter clip for the slow full decoder")
    ap.add_argument("--out", required=True)
    ap.add_argument("--keep", default="")
    a = ap.parse_args(argv)
    import cv2

    from gpu.musetalk_local import MuseTalkCPU
    res = {"machine": machine(), "runs": []}
    keep = Path(a.keep) if a.keep else Path("bench_out")
    keep.mkdir(parents=True, exist_ok=True)
    still = cv2.imread(a.still)
    for dec in [d.strip() for d in a.decoders.split(",") if d.strip()]:
        secs = a.full_clip_s if (dec == "full" and a.full_clip_s) else a.clip_s
        wav = str(keep / f"in_{secs:g}s.wav")
        cut_wav(a.wav, wav, secs)
        t = time.time()
        m = MuseTalkCPU(decoder=dec).load()
        load_s = round(time.time() - t, 1)
        out = str(keep / f"bench_{dec}_{secs:g}s.mp4")
        r = m.render(still, wav, out, meta={"bench": True, "decoder": dec})
        r["load_wall_s"] = load_s
        r["peak_rss_gb"] = round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6, 2)
        res["runs"].append(r)
        print(json.dumps(r), flush=True)
        del m
    Path(a.out).write_text(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
