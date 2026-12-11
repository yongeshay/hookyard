"""Thin wrappers around ffmpeg and ffprobe. Every failure is a MediaError (its class name goes in ci-status)."""
from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path


class MediaError(RuntimeError):
    """A tool failed or produced something unusable."""


class ToolMissing(MediaError):
    pass


def need(tool: str) -> str:
    path = shutil.which(tool)
    if not path:
        raise ToolMissing(f"{tool} is not installed")
    return path


def run(cmd: list[str], *, timeout: float = 900) -> subprocess.CompletedProcess:
    """Run a tool, return the finished process; raise MediaError with the tail of stderr on failure."""
    try:
        done = subprocess.run([str(c) for c in cmd], capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise MediaError(f"{Path(str(cmd[0])).name} timed out after {timeout:.0f}s") from exc
    if done.returncode != 0:
        tail = done.stderr.decode("utf-8", "replace").strip().splitlines()[-6:]
        raise MediaError(f"{Path(str(cmd[0])).name} failed ({done.returncode}): " + " | ".join(tail))
    return done


def ffmpeg(*args: object, timeout: float = 900) -> subprocess.CompletedProcess:
    return run([need("ffmpeg"), "-y", "-hide_banner", "-nostdin", "-v", "error", *args], timeout=timeout)


@dataclass(frozen=True)
class Probe:
    ok: bool
    duration_s: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    video_codec: str = ""
    pix_fmt: str = ""
    audio_codec: str = ""
    audio_rate: int = 0
    has_audio: bool = False
    size_bytes: int = 0
    error: str = ""


def _fps(text: str) -> float:
    try:
        num, _, den = text.partition("/")
        return float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        return 0.0


def probe(path: str | Path) -> Probe:
    """ffprobe summary; ok=False (never an exception) when the file cannot be read."""
    path = Path(path)
    if not path.exists():
        return Probe(False, error="file missing")
    try:
        done = run([need("ffprobe"), "-v", "error", "-show_format", "-show_streams", "-of", "json", path], timeout=60)
        info = json.loads(done.stdout or b"{}")
    except (MediaError, ValueError) as exc:
        return Probe(False, error=str(exc)[:200])
    streams = info.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    fmt = info.get("format", {})
    if v is None and a is None:
        return Probe(False, error="no audio or video stream")
    v = v or {}
    return Probe(True, duration_s=float(fmt.get("duration") or v.get("duration") or 0), width=int(v.get("width", 0)),
                 height=int(v.get("height", 0)), fps=_fps(v.get("avg_frame_rate", "0/1")),
                 video_codec=v.get("codec_name", ""), pix_fmt=v.get("pix_fmt", ""),
                 audio_codec=(a or {}).get("codec_name", ""), audio_rate=int((a or {}).get("sample_rate", 0) or 0),
                 has_audio=a is not None, size_bytes=int(fmt.get("size", 0) or 0))


def video_timing(path: str | Path) -> dict:
    """Frame rate from the video packet timestamps: {"fps", "constant", "frames"}. The container's average rate is
    skewed by the audio/video start offset, so the gate uses this instead."""
    done = subprocess.run([need("ffprobe"), "-v", "error", "-select_streams", "v:0", "-show_entries", "packet=pts_time",
                           "-of", "csv=p=0", str(path)], capture_output=True, timeout=120)
    pts = sorted(float(x.strip(",")) for x in done.stdout.decode().split() if x.strip(","))
    if len(pts) < 3:
        return {"fps": 0.0, "constant": False, "frames": len(pts)}
    deltas = [b - a for a, b in zip(pts, pts[1:])]
    med = sorted(deltas)[len(deltas) // 2]
    return {"fps": round(1 / med, 3), "constant": all(abs(d - med) < 0.002 for d in deltas), "frames": len(pts)}


def decodes_clean(path: str | Path) -> tuple[bool, str]:
    """Decode every frame and sample; True when ffmpeg reports no error at all."""
    done = subprocess.run([need("ffmpeg"), "-v", "error", "-nostdin", "-i", str(path), "-f", "null", "-"],
                          capture_output=True, timeout=600)
    err = done.stderr.decode("utf-8", "replace").strip()
    return done.returncode == 0 and not err, err[:300]


def decode_audio(path: str | Path, *, rate: int = 16000, start: float | None = None, dur: float | None = None):
    """Decode audio to a mono float32 numpy array."""
    import numpy as np

    cmd = [need("ffmpeg"), "-v", "error", "-nostdin"]
    if start is not None:
        cmd += ["-ss", f"{start:.4f}"]
    if dur is not None:
        cmd += ["-t", f"{dur:.4f}"]
    cmd += ["-i", str(path), "-vn", "-ac", "1", "-ar", str(rate), "-f", "f32le", "-"]
    return np.frombuffer(run(cmd, timeout=120).stdout, dtype="<f4")


def audio_stats(path: str | Path) -> dict:
    """Integrated loudness (LUFS, ebur128), sample peak (dBFS), clipped sample count and mean level of the audio."""
    import numpy as np

    x = decode_audio(path, rate=48000)
    if x.size == 0:
        return {"samples": 0, "peak_db": None, "clipped": 0, "mean_db": None, "lufs": None}
    peak = float(np.max(np.abs(x)))
    done = subprocess.run([need("ffmpeg"), "-nostdin", "-hide_banner", "-i", str(path), "-vn", "-af", "ebur128=peak=true",
                           "-f", "null", "-"], capture_output=True, timeout=300)
    text = done.stderr.decode("utf-8", "replace")
    lufs = None
    if "Integrated loudness:" in text:
        tail = text.rsplit("Integrated loudness:", 1)[1]
        for line in tail.splitlines():
            if line.strip().startswith("I:"):
                lufs = float(line.split()[1])
                break
    rms = float(np.sqrt(np.mean(np.square(x)))) + 1e-12
    return {"samples": int(x.size), "peak_db": round(20 * np.log10(peak + 1e-12), 2), "clipped": int(np.sum(np.abs(x) >= 0.999)),
            "mean_db": round(20 * np.log10(rms), 2), "lufs": lufs}
