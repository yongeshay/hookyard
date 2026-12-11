"""Audio tools: silence detection, silence trimming, loudness normalisation, mixing. Needs ffmpeg."""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from .ffmpeg import MediaError, ffmpeg, need, probe

TARGET_LUFS = -16.0
TRUE_PEAK = -2.5   # leaves room for the AAC encoder's overshoot (M8: -1.5 gave a -0.6 dBFS peak in the final file)
RATE = 48000


def detect_silences(path: str | Path, noise_db: float = -35.0, min_dur: float = 0.15) -> list[tuple[float, float]]:
    done = subprocess.run([need("ffmpeg"), "-nostdin", "-hide_banner", "-i", str(path), "-vn", "-af",
                           f"silencedetect=n={noise_db}dB:d={min_dur}", "-f", "null", "-"], capture_output=True, timeout=300)
    text = done.stderr.decode("utf-8", "replace")
    starts = [float(x) for x in re.findall(r"silence_start: (-?[\d.]+)", text)]
    ends = [float(x) for x in re.findall(r"silence_end: (-?[\d.]+)", text)]
    total = probe(path).duration_s
    if len(starts) > len(ends):               # silence runs to the end of the file
        ends.append(total)
    return [(max(0.0, a), b) for a, b in zip(starts, ends)]


def trim_to_wav(src: str | Path, kept: list[tuple[float, float]], dst: str | Path, *, fade: float = 0.006) -> None:
    """Join the kept source intervals into one wav, with a tiny fade at every seam so no seam can click."""
    parts, labels = [], []
    for i, (a, b) in enumerate(kept):
        d = b - a
        f = min(fade, d / 4)
        parts.append(f"[0:a]atrim={a:.4f}:{b:.4f},asetpts=PTS-STARTPTS,afade=t=in:d={f:.4f},afade=t=out:st={max(0.0, d - f):.4f}:d={f:.4f}[a{i}]")
        labels.append(f"[a{i}]")
    graph = ";".join(parts) + f";{''.join(labels)}concat=n={len(kept)}:v=0:a=1[out]"
    ffmpeg("-i", src, "-filter_complex", graph, "-map", "[out]", "-ar", RATE, "-ac", 1, "-c:a", "pcm_s16le", dst)


def normalise(src: str | Path, dst: str | Path, *, lufs: float = TARGET_LUFS, true_peak: float = TRUE_PEAK, headroom_db: float = 0.0) -> dict:
    """Two-pass loudnorm to `lufs`, then a limiter, 48 kHz mono wav. Returns the measured input loudness."""
    done = subprocess.run([need("ffmpeg"), "-nostdin", "-hide_banner", "-i", str(src), "-af",
                           f"loudnorm=I={lufs}:TP={true_peak}:LRA=11:print_format=json", "-f", "null", "-"],
                          capture_output=True, timeout=300)
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", done.stderr.decode("utf-8", "replace"), re.S)
    if not m:
        raise MediaError("loudnorm gave no measurement")
    meas = json.loads(m.group(0))
    if meas.get("input_i") in ("-inf", None):
        raise MediaError("audio is silent")
    af = (f"loudnorm=I={lufs}:TP={true_peak}:LRA=11:measured_I={meas['input_i']}:measured_TP={meas['input_tp']}:"
          f"measured_LRA={meas['input_lra']}:measured_thresh={meas['input_thresh']}:offset={meas['target_offset']}:linear=true,"
          f"volume={-headroom_db}dB,alimiter=limit={10 ** ((true_peak - headroom_db) / 20):.4f}:level=0")
    ffmpeg("-i", src, "-af", af, "-ar", RATE, "-ac", 1, "-c:a", "pcm_s16le", dst)
    return {"input_lufs": float(meas["input_i"]), "input_peak_db": float(meas["input_tp"])}
