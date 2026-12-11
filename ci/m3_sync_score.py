"""A simple, honest lip-sync check: does the mouth open and close with the loudness of the voice?

  python ci/m3_sync_score.py video.mp4 [out.json]

Method: per video frame (25 fps), the inner-lip gap from MediaPipe Face Mesh divided by face height, and the
RMS loudness of the audio track in the same 40 ms window. Both series are smoothed lightly and z-scored, then
the Pearson correlation is taken at lags of -4..+4 frames (+-160 ms). `sync_r` is the best of those.
`null_r` is the same correlation against the audio shifted by 1 to 2.5 s (where sync should be gone): the
mean absolute value over those shifts tells how high r gets by chance on this clip.

How weak this is (read before trusting it): loudness is not lip shape (an "m" is loud with a closed mouth,
an "ah" is open), so even perfect lip-sync gives r of roughly 0.3 to 0.6, not 1. It cannot see whether the
mouth shape matches the sound, only whether opening tracks energy. Short clips give noisy r. A frozen mouth
gives r near 0 and is caught. It does not judge picture quality at all. A pass means "the mouth moves with the
voice, roughly in time", nothing more.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

FPS = 25
MAX_LAG = 4
PASS_MARGIN = 0.15   # sync_r must beat null_r by this much
PASS_MIN_R = 0.25


def _z(x: np.ndarray) -> np.ndarray:
    s = x.std()
    return (x - x.mean()) / s if s > 1e-9 else np.zeros_like(x)


def _smooth(x: np.ndarray, k: int = 3) -> np.ndarray:
    if len(x) < k:
        return x
    return np.convolve(x, np.ones(k) / k, mode="same")


def corr_at_lag(a: np.ndarray, b: np.ndarray, lag: int) -> float:
    """Pearson r of a[t] vs b[t - lag] (positive lag: mouth follows the audio)."""
    if lag > 0:
        a, b = a[lag:], b[:-lag]
    elif lag < 0:
        a, b = a[:lag], b[-lag:]
    n = min(len(a), len(b))
    if n < 10:
        return 0.0
    a, b = _z(a[:n]), _z(b[:n])
    return float(np.mean(a * b))


def score_series(mouth: np.ndarray, energy: np.ndarray) -> dict:
    n = min(len(mouth), len(energy))
    m, e = _smooth(mouth[:n]), _smooth(np.log(energy[:n] + 1e-4))
    lags = {lag: corr_at_lag(m, e, lag) for lag in range(-MAX_LAG, MAX_LAG + 1)}
    best_lag = max(lags, key=lambda k: lags[k])
    shifts = [s for s in range(int(1.0 * FPS), int(2.5 * FPS) + 1, 5) if s < n - 10]
    null = [abs(corr_at_lag(m, np.roll(e, s), 0)) for s in shifts]
    null_r = float(np.mean(null)) if null else None
    r = lags[best_lag]
    ok = r >= PASS_MIN_R and (null_r is None or r - null_r >= PASS_MARGIN)
    return {"sync_r": round(r, 3), "best_lag_frames": best_lag, "null_r": None if null_r is None else round(null_r, 3),
            "mouth_motion_std": round(float(np.std(mouth[:n])), 4), "frames": int(n), "pass": bool(ok)}


def audio_energy(video: str, n_frames: int) -> np.ndarray:
    with tempfile.TemporaryDirectory() as d:
        wav = os.path.join(d, "a.wav")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", video, "-vn", "-ac", "1", "-ar", "16000", wav], check=True)
        import soundfile as sf
        pcm, sr = sf.read(wav, dtype="float32")
    hop = sr // FPS
    out = np.zeros(n_frames, dtype=np.float32)
    for i in range(n_frames):
        seg = pcm[i * hop:(i + 1) * hop]
        out[i] = float(np.sqrt(np.mean(seg ** 2))) if len(seg) else 0.0
    return out


def mouth_track(video: str) -> tuple[np.ndarray, float]:
    import cv2

    from gpu.hk_media import FaceMesh, mouth_openness
    cap = cv2.VideoCapture(video)
    fps = cap.get(cv2.CAP_PROP_FPS) or FPS
    fm, vals, found = FaceMesh(static=False), [], 0
    last = 0.0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        pts = fm.points(frame)
        if pts is not None:
            last = mouth_openness(pts)
            found += 1
        vals.append(last)
    cap.release()
    fm.close()
    if abs(fps - FPS) > 0.5:
        raise ValueError(f"expected {FPS} fps, got {fps}")
    return np.array(vals, dtype=np.float32), (found / len(vals) if vals else 0.0)


def score_video(video: str) -> dict:
    mouth, face_frac = mouth_track(video)
    energy = audio_energy(video, len(mouth))
    res = score_series(mouth, energy)
    res["face_found_fraction"] = round(face_frac, 3)
    res["method"] = "mouth-opening vs audio-loudness correlation (MediaPipe Face Mesh); weak proxy, see ci/m3_sync_score.py"
    if face_frac < 0.9:
        res["pass"] = False
    return res


if __name__ == "__main__":
    r = score_video(sys.argv[1])
    print(json.dumps(r))
    if len(sys.argv) > 2:
        json.dump(r, open(sys.argv[2], "w"), indent=2)
