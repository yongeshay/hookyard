#!/usr/bin/env python3
"""Presenter bake-off on GitHub Actions CPU runners (presenter-ab.yml): the same synthetic portrait and the same voice,
filmed by each candidate engine, then measured with the same proxies (ci/presenter_metrics.py).

  python ci/presenter_ab.py inputs --out ab                       # ~8 s of Kokoro bf_emma (brand-free sentences)
  python ci/presenter_ab.py film --cand motion-realtime --shard 0 --of 1 --inputs ab --out clips
  python ci/presenter_ab.py report --clips clips --inputs ab --landmarker face_landmarker.task --out report

Candidates:
  musetalk         the current free route (MuseTalk 1.5 on the still, TAESD decoder, idle sway): local_musetalk
  motion-realtime  Ampixa talkinghead, slim realtime renderer, head motion 1.0 + speech-rhythm gestures: local_motion
  motion-full      the same motion with Ditto's original (full) decoder: sharper, about 3x the compute
A candidate filmed in several shards (--of N) is cut at even frame boundaries and every shard renders its piece of ONE
motion timeline of the whole clip (the way the product films body chunks), so the joined clip also tests the joins.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "engine"), str(ROOT), str(ROOT / "ci")]

CLIP_S = 8.0                     # target; the clip ends in the pause nearest before ~8.6 s
PRESENTER = "h01"
VOICE_ID = "bf_emma"             # the voice of the sample spec-test video (ci/remakes/sample-spec-test-1.json)
TEXT = ("Check your skincare routine against a written guide. You want to understand why some steps feel different. "
        "You look for a way to ground your choices.")
CANDIDATES = {
    "musetalk": {"plugin": "local_musetalk", "env": {"HOOKYARD_MUSETALK_DECODER": "taesd"},
                 "what": "MuseTalk 1.5 on the still portrait (mouth region only) + idle sway: the current free route"},
    "motion-realtime": {"plugin": "local_motion", "env": {"HOOKYARD_MOTION_RENDERER": "realtime"},
                        "what": "Ampixa talkinghead (distilled Ditto + LivePortrait), realtime renderer, gestures auto"},
    "motion-full": {"plugin": "local_motion", "env": {"HOOKYARD_MOTION_RENDERER": "full"},
                    "what": "Ampixa talkinghead with Ditto's original (full) decoder, gestures auto"},
}


def sh(*cmd: str) -> None:
    subprocess.run(list(cmd), check=True)


def cmd_inputs(a) -> int:
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    if a.voice:                       # a local voice file (e.g. an earlier read); cut at CLIP_S
        src, cut = Path(a.voice), CLIP_S
    else:                             # Kokoro, same voice as the sample video, brand-free sentences
        from hookyard_engine.config import load_settings
        from hookyard_engine.media.audio import detect_silences
        from hookyard_engine.registry import get_plugin
        src = out / "read.wav"
        src.write_bytes(get_plugin("voice", "kokoro", settings=load_settings()).synthesize(TEXT, VOICE_ID).data)
        dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(src)],
                                   capture_output=True, text=True, check=True).stdout)
        mids = [(x + y) / 2 for x, y in detect_silences(src) if 5.0 <= (x + y) / 2 <= CLIP_S + 0.6]
        cut = round(round((mids[-1] if mids else min(dur, CLIP_S)) * 25) / 25, 2)
    sh("ffmpeg", "-v", "error", "-y", "-i", str(src), "-t", f"{cut:.3f}", "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le",
       str(out / "voice8.wav"))
    (out / "inputs.json").write_text(json.dumps({"clip_s": cut, "voice_id": VOICE_ID if not a.voice else None,
                                                 "text": None if a.voice else TEXT, "source": str(a.voice or "kokoro")}))
    return 0


def clip_seconds(inputs: Path) -> float:
    p = inputs / "inputs.json"
    return float(json.loads(p.read_text())["clip_s"]) if p.exists() else CLIP_S


def _slice(wav: Path, start: float, end: float, out: Path) -> None:
    from hookyard_engine.media import footage as fm
    out.write_bytes(fm.slice_wav(wav.read_bytes(), start, end))


def cmd_film(a) -> int:
    cand = CANDIDATES[a.cand]
    for k, v in cand["env"].items():
        os.environ[k] = v
    from hookyard_engine.config import load_settings
    from hookyard_engine.registry import get_plugin
    inputs, out = Path(a.inputs), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    voice = inputs / "voice8.wav"
    shard, of = int(a.shard), int(a.of)
    frames = int(round(clip_seconds(inputs) * 25))
    f0, f1 = frames * shard // of, frames * (shard + 1) // of
    start, end = f0 / 25, f1 / 25
    piece = out / f"{a.cand}-{shard}.wav"
    _slice(voice, start, end, piece)
    av = get_plugin("avatar", cand["plugin"], settings=load_settings())
    t0 = time.monotonic()
    extra = {"voice_wav": str(voice), "start_s": start} if cand["plugin"] == "local_motion" and of > 1 else {}
    r = av.render_file(PRESENTER, str(piece), str(out / f"{a.cand}-{shard}.mp4"), **extra)
    wall = time.monotonic() - t0
    load_s = getattr(getattr(av, "_mt", None), "load_s", None)
    rec = {"cand": a.cand, "shard": shard, "of": of, "start_s": start, "end_s": end, "footage_s": r["duration_s"],
           "frames": r["frames"], "compute_s": round(wall, 1), "load_s": load_s, "timings": r["timings"],
           "engine": av.engine(), "nproc": os.cpu_count()}
    (out / f"{a.cand}-{shard}.json").write_text(json.dumps(rec, indent=2))
    print(json.dumps(rec))
    return 0


def join(parts: list[Path], voice: Path, out: Path) -> None:
    from hookyard_engine.media import footage as fm
    if len(parts) == 1:
        sh("ffmpeg", "-v", "error", "-y", "-i", str(parts[0]), "-i", str(voice), "-map", "0:v", "-map", "1:a", "-c:v", "copy",
           "-c:a", "aac", "-b:a", "128k", "-shortest", str(out))
        return
    fm.join_clips(parts, voice, out, comment="ai_generated_presenter=true")


def shrink(src: Path, dst: Path, limit: int = 7_500_000) -> None:
    """Small MP4 for the samples branch: the clip's own size, H.264 CRF 23, AAC 96k (re-encoded harder if over limit)."""
    for crf in (23, 27, 31):
        sh("ffmpeg", "-v", "error", "-y", "-i", str(src), "-c:v", "libx264", "-preset", "medium", "-crf", str(crf),
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart",
           "-metadata", "comment=ai_generated_presenter=true; presenter bake-off, synthetic face, never published", str(dst))
        if dst.stat().st_size <= limit:
            return


def join_seam(parts: list[Path], joined: Path) -> dict | None:
    """Mean absolute pixel change across each join vs the median frame-to-frame change elsewhere (1.0 = invisible)."""
    if len(parts) < 2:
        return None
    import cv2
    import numpy as np
    cap = cv2.VideoCapture(str(joined))
    frames = []
    while True:
        ok, f = cap.read()
        if not ok:
            break
        frames.append(cv2.cvtColor(f, cv2.COLOR_BGR2GRAY).astype(np.float32))
    cap.release()
    diffs = [float(np.abs(frames[i] - frames[i - 1]).mean()) for i in range(1, len(frames))]
    from hookyard_engine.media.ffmpeg import probe
    cuts, n = [], 0
    for p in parts[:-1]:
        n += int(round(probe(p).duration_s * 25))
        cuts.append(n)
    med = float(np.median(diffs)) or 1e-6
    return {"cut_frames": cuts, "diff_at_cut": [round(diffs[c - 1], 3) for c in cuts if 0 < c <= len(diffs)],
            "median_diff": round(med, 3), "ratio": [round(diffs[c - 1] / med, 2) for c in cuts if 0 < c <= len(diffs)]}


def _cpu() -> str:
    try:
        return next(l.split(":", 1)[1].strip() for l in open("/proc/cpuinfo") if l.startswith("model name"))
    except (OSError, StopIteration):
        return "?"


def cmd_report(a) -> int:
    from presenter_metrics import contact_sheets, measure
    clips, inputs, out = Path(a.clips), Path(a.inputs), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    voice = inputs / "voice8.wav"
    still = out / "portrait.png"
    from plugins.avatar.local_musetalk import still_916
    import cv2
    cv2.imwrite(str(still), still_916(ROOT / "assets" / "presenters" / f"{PRESENTER}.png"))
    meta = json.loads((inputs / "inputs.json").read_text()) if (inputs / "inputs.json").exists() else {}
    report = {"what": "presenter bake-off: same portrait, same voice clip, each engine on the same CPU machine; "
                      "measures are proxies (ci/presenter_metrics.py)",
              "presenter": PRESENTER, "voice": meta, "machine": {"nproc": os.cpu_count(), "cpu": _cpu()}, "candidates": {}}
    for cand in CANDIDATES:
        recs = sorted((json.loads(p.read_text()) for p in clips.glob(f"**/{cand}-*.json")), key=lambda r: r["shard"])
        parts = [next(iter(clips.glob(f"**/{cand}-{r['shard']}.mp4"))) for r in recs]
        if not recs or len(recs) != recs[0]["of"]:
            report["candidates"][cand] = {"error": f"{len(recs)} of {recs[0]['of'] if recs else '?'} shards filmed"}
            continue
        joined = out / f"{cand}-joined.mp4"
        join(parts, voice, joined)
        compute = sum(r["compute_s"] for r in recs)
        footage = sum(r["footage_s"] for r in recs)
        timing = {"compute_s": compute, "footage_s": footage, "shards": len(recs),
                  "load_s": [r.get("load_s") for r in recs], "per_shard": [r["timings"] for r in recs]}
        try:
            m = measure(str(joined), a.landmarker, str(still), timing)
        except Exception as exc:  # noqa: BLE001
            m = {"error": f"{type(exc).__name__}: {exc}"[:300]}
        m["what"] = CANDIDATES[cand]["what"]
        m["engine"] = recs[0]["engine"]
        m["joins"] = join_seam(parts, joined)
        small = out / f"{cand}.mp4"
        shrink(joined, small)
        m["file"] = small.name
        m["file_bytes"] = small.stat().st_size
        m["contact_sheets"] = [Path(p).name for p in contact_sheets(str(joined), str(out / cand))]
        report["candidates"][cand] = m
        joined.unlink()
    still.unlink()
    (out / "presenter-ab.json").write_text(json.dumps(report, indent=2, default=str))
    print(json.dumps(report, indent=1, default=str)[:6000])
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    i = sub.add_parser("inputs")
    i.add_argument("--out", default="ab")
    i.add_argument("--voice", help="a local copy of the voice file instead of the samples branch")
    f = sub.add_parser("film")
    f.add_argument("--cand", required=True, choices=sorted(CANDIDATES))
    f.add_argument("--shard", default="0")
    f.add_argument("--of", default="1")
    f.add_argument("--inputs", default="ab")
    f.add_argument("--out", default="clips")
    r = sub.add_parser("report")
    r.add_argument("--clips", default="clips")
    r.add_argument("--inputs", default="ab")
    r.add_argument("--landmarker", required=True)
    r.add_argument("--out", default="report")
    a = ap.parse_args(argv)
    return {"inputs": cmd_inputs, "film": cmd_film, "report": cmd_report}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
