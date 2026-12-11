#!/usr/bin/env python3
"""Objective PROXY checks for a talking-presenter clip, so a change of presenter engine can be compared without anyone
watching closely. None of these is a judgement of how good the clip looks; each one only measures one thing:

  python ci/presenter_metrics.py clip.mp4 --landmarker face_landmarker.task [--source portrait.png]
                                 [--timing timing.json] [--json out.json]

Per frame (25 fps), MediaPipe Face Landmarker (Apache-2.0; model file `face_landmarker.task`, the one shipped with
the talkinghead weights and in Google's MediaPipe model list) gives 478 landmarks and the face's rotation matrix.

- head pose: yaw / pitch / roll in degrees from the rotation matrix; standard deviation over the clip (how much the
  head moves) and the mean absolute frame-to-frame change (how jerky it is). A still portrait gives ~0.
- blinks: eye aspect ratio (eyelid gap / eye width, both eyes) dips below 60% of the clip's median for 1 to 12
  frames = one blink; per minute too (people blink about 10 to 20 times a minute when talking).
- mouth: inner-lip gap divided by the inter-ocular distance (so head distance does not change it); amplitude = 95th
  minus 5th percentile, plus the peak. Correlation with the voice's loudness (RMS per 40 ms) at the best lag within
  +-4 frames (at the clip's own frame rate), against a chance level from shifted audio: ci/m3_sync_score.py `score_series` (its weaknesses apply: a
  loud "m" is a closed mouth, so even perfect lip-sync gives r of only ~0.3 to 0.6).
- identity stability (landmark shape, no face-recognition model): the face's rigid points (eye corners, nose bridge,
  brow ends, face outline above the jaw) Procrustes-aligned to the source portrait's; RMS residual in % of the
  inter-ocular distance. Expression changes add to it, so it is an upper bound on drift, not an identity score.
  No face-embedding model is used: the common ones (InsightFace / ArcFace weights, FaceNet on VGGFace2) are licensed
  for non-commercial research only.
- flicker: mean absolute frame-to-frame change (0-255) in a background patch away from the face (should be ~0 for a
  locked-off shot) and the mean absolute SECOND temporal difference inside the face box (smooth motion is low,
  shimmer/boiling texture is high).
- mouth sharpness: variance of the Laplacian in the mouth box (grey, resized to 96 px wide), median over frames,
  also as a ratio to the source portrait's mouth (1.0 = as sharp as the photo).
- compute: compute seconds per second of footage from --timing ({"compute_s": .., "footage_s": ..}).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import tempfile

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
FPS = 25
L_EYE = (33, 133, 159, 145, 160, 144, 158, 153)          # outer, inner, upper/lower lid pairs
R_EYE = (263, 362, 386, 374, 387, 373, 385, 380)
IOD = (33, 263)                                            # outer eye corners
LIP_IN = (13, 14)
MOUTH = (61, 291, 0, 17)                                   # corners, top of upper lip, bottom of lower lip
RIGID = (33, 133, 263, 362, 168, 6, 197, 195, 5, 4, 1, 70, 63, 105, 66, 107, 336, 296, 334, 293, 300,
         10, 338, 297, 332, 284, 251, 389, 356, 454, 109, 67, 103, 54, 21, 162, 127, 234)


class Landmarker:
    def __init__(self, model: str, video: bool = True):
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision
        self.mp = mp
        mode = vision.RunningMode.VIDEO if video else vision.RunningMode.IMAGE
        self.video = video
        self.fps = FPS
        self.lm = vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=model), running_mode=mode, num_faces=1,
            output_facial_transformation_matrixes=True, output_face_blendshapes=False,
            min_face_detection_confidence=0.4, min_face_presence_confidence=0.4, min_tracking_confidence=0.4))

    def __call__(self, bgr, i: int = 0):
        import cv2
        h, w = bgr.shape[:2]
        img = self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        r = self.lm.detect_for_video(img, int(i * 1000 / self.fps)) if self.video else self.lm.detect(img)
        if not r.face_landmarks:
            return None, None
        pts = np.array([[p.x * w, p.y * h] for p in r.face_landmarks[0]], dtype=np.float64)
        rot = np.array(r.facial_transformation_matrixes[0])[:3, :3] if r.facial_transformation_matrixes else None
        return pts, rot

    def close(self):
        self.lm.close()


def euler(rot: np.ndarray) -> tuple[float, float, float]:
    """(yaw, pitch, roll) in degrees from a rotation matrix (y up, x right, z towards the camera)."""
    sy = math.hypot(rot[0, 0], rot[1, 0])
    pitch = math.degrees(math.atan2(rot[2, 1], rot[2, 2]))
    yaw = math.degrees(math.atan2(-rot[2, 0], sy))
    roll = math.degrees(math.atan2(rot[1, 0], rot[0, 0]))
    return yaw, pitch, roll


def ear(pts: np.ndarray, eye) -> float:
    o, i, *lids = eye
    width = np.linalg.norm(pts[o] - pts[i]) + 1e-6
    gaps = [np.linalg.norm(pts[lids[k]] - pts[lids[k + 1]]) for k in range(0, len(lids), 2)]
    return float(np.mean(gaps) / width)


def procrustes_rms(a: np.ndarray, b: np.ndarray) -> float:
    """RMS distance after the best similarity transform of a onto b, in units of b's scale (caller normalises)."""
    a0, b0 = a - a.mean(0), b - b.mean(0)
    na, nb = np.linalg.norm(a0), np.linalg.norm(b0)
    a0, b0 = a0 / na, b0 / nb
    u, _, vt = np.linalg.svd(a0.T @ b0)
    r = u @ vt
    d = a0 @ r - b0
    return float(np.sqrt((d ** 2).sum(1).mean()) * nb)


def blinks(series: np.ndarray) -> list[int]:
    if len(series) == 0:
        return []
    thr = 0.6 * float(np.median(series))
    out, run, start = [], 0, 0
    for i, v in enumerate(list(series) + [thr + 1]):
        if v < thr:
            if run == 0:
                start = i
            run += 1
        else:
            if 1 <= run <= 12:
                out.append(start)
            run = 0
    return out


def lap_var(gray) -> float:
    import cv2
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def mouth_crop(bgr, pts):
    import cv2
    xs, ys = pts[list(MOUTH), 0], pts[list(MOUTH), 1]
    iod = np.linalg.norm(pts[IOD[0]] - pts[IOD[1]])
    x1, x2 = int(xs.min() - 0.15 * iod), int(xs.max() + 0.15 * iod)
    y1, y2 = int(ys.min() - 0.12 * iod), int(ys.max() + 0.12 * iod)
    h, w = bgr.shape[:2]
    x1, y1, x2, y2 = max(0, x1), max(0, y1), min(w, x2), min(h, y2)
    if x2 - x1 < 8 or y2 - y1 < 8:
        return None
    g = cv2.cvtColor(bgr[y1:y2, x1:x2], cv2.COLOR_BGR2GRAY)
    return cv2.resize(g, (96, max(8, int(96 * (y2 - y1) / (x2 - x1)))), interpolation=cv2.INTER_AREA)


def audio_energy(video: str, n_frames: int, fps: float) -> np.ndarray:
    """RMS loudness of the clip's audio per video frame, at the clip's own frame rate (the edit renders 30 fps)."""
    import soundfile as sf
    with tempfile.TemporaryDirectory() as d:
        wav = os.path.join(d, "a.wav")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", video, "-vn", "-ac", "1", "-ar", "16000", wav], check=True)
        pcm, sr = sf.read(wav, dtype="float32")
    out = np.zeros(n_frames, dtype=np.float32)
    for i in range(n_frames):
        seg = pcm[int(i * sr / fps):int((i + 1) * sr / fps)]
        out[i] = float(np.sqrt(np.mean(seg ** 2))) if len(seg) else 0.0
    return out


def measure(video: str, landmarker: str, source: str | None = None, timing: dict | None = None) -> dict:
    import cv2

    from m3_sync_score import score_series
    ref_pts = ref_sharp = None
    if source:
        lm1 = Landmarker(landmarker, video=False)
        src = cv2.imread(source)
        ref_pts, _ = lm1(src)
        lm1.close()
        if ref_pts is not None:
            mc = mouth_crop(src, ref_pts)
            ref_sharp = lap_var(mc) if mc is not None else None
    lm = Landmarker(landmarker, video=True)
    cap = cv2.VideoCapture(video)
    fps = cap.get(cv2.CAP_PROP_FPS) or FPS
    lm.fps = fps
    pose, ears, mouth, drift, sharp, bg, face2 = [], [], [], [], [], [], []
    prev = prev2 = None
    box = None
    i = found = 0
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        pts, rot = lm(frame, i)
        g = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)
        if pts is not None:
            found += 1
            iod = float(np.linalg.norm(pts[IOD[0]] - pts[IOD[1]])) + 1e-6
            if rot is not None:
                pose.append(euler(rot))
            ears.append((ear(pts, L_EYE) + ear(pts, R_EYE)) / 2)
            mouth.append(float(np.linalg.norm(pts[LIP_IN[0]] - pts[LIP_IN[1]]) / iod))
            base = ref_pts if ref_pts is not None else None
            if base is None and i == 0:
                ref_pts = pts.copy()
                base = ref_pts
            if base is not None:
                drift.append(100.0 * procrustes_rms(pts[list(RIGID)], base[list(RIGID)])
                             / float(np.linalg.norm(base[IOD[0]] - base[IOD[1]])))
            mc = mouth_crop(frame, pts)
            if mc is not None:
                sharp.append(lap_var(mc))
            if box is None:
                x1, y1 = pts.min(0)
                x2, y2 = pts.max(0)
                box = (int(x1), int(y1), int(x2), int(y2))
        else:
            ears.append(ears[-1] if ears else 0.0)
            mouth.append(mouth[-1] if mouth else 0.0)
        h, w = g.shape
        patch = g[int(0.02 * h):int(0.12 * h), int(0.03 * w):int(0.2 * w)]   # top-left corner: wall, never the face
        if prev is not None:
            bg.append(float(np.abs(patch - prev[0]).mean()))
        if box is not None and prev is not None and prev2 is not None:
            x1, y1, x2, y2 = box
            f0, f1, f2 = prev2[1], prev[1], g[y1:y2, x1:x2]
            if f0.shape == f1.shape == f2.shape and f2.size:
                face2.append(float(np.abs(f2 - 2 * f1 + f0).mean()))
        fb = g[box[1]:box[3], box[0]:box[2]] if box is not None else g[:1, :1]
        prev2, prev = prev, (patch, fb)
        i += 1
    cap.release()
    lm.close()
    n = i
    if n == 0:
        raise ValueError(f"{video}: no frames")
    out: dict = {"frames": n, "fps": round(fps, 2), "duration_s": round(n / fps, 2),
                 "face_found_fraction": round(found / n, 3)}
    if pose:
        p = np.array(pose)
        p = p - np.median(p, 0)
        out["head_pose_std_deg"] = {k: round(float(v), 2) for k, v in zip(("yaw", "pitch", "roll"), p.std(0))}
        out["head_pose_range_deg"] = {k: round(float(v), 2) for k, v in
                                      zip(("yaw", "pitch", "roll"), np.percentile(p, 95, 0) - np.percentile(p, 5, 0))}
        out["head_pose_jerk_deg_per_frame"] = round(float(np.abs(np.diff(p, axis=0)).mean()), 3) if len(p) > 1 else 0.0
    e = np.array(ears)
    b = blinks(e)
    out["blinks"] = {"count": len(b), "per_minute": round(len(b) / (n / fps) * 60, 1), "at_s": [round(x / fps, 2) for x in b],
                     "ear_median": round(float(np.median(e)), 3)}
    m = np.array(mouth)
    energy = audio_energy(video, n, fps)
    sync = score_series(m, energy)
    out["mouth"] = {"open_p95_minus_p5": round(float(np.percentile(m, 95) - np.percentile(m, 5)), 4),
                    "open_max": round(float(m.max()), 4), "open_median": round(float(np.median(m)), 4),
                    "unit": "inner-lip gap / inter-ocular distance"}
    out["sync_proxy"] = {k: sync[k] for k in ("sync_r", "best_lag_frames", "null_r", "pass")}
    out["sync_proxy"]["margin_over_chance"] = (round(sync["sync_r"] - sync["null_r"], 3) if sync["null_r"] is not None else None)
    if drift:
        d = np.array(drift)
        out["identity_shape_drift_pct_iod"] = {"median": round(float(np.median(d)), 2), "p95": round(float(np.percentile(d, 95)), 2),
                                               "reference": "source portrait" if source else "first frame"}
    out["flicker"] = {"background_mean_abs_diff": round(float(np.mean(bg)), 3) if bg else None,
                      "face_second_diff": round(float(np.mean(face2)), 3) if face2 else None}
    if sharp:
        s = float(np.median(sharp))
        out["mouth_sharpness"] = {"laplacian_var_median": round(s, 1),
                                  "vs_source": round(s / ref_sharp, 2) if ref_sharp else None}
    if timing and timing.get("footage_s"):
        out["compute_s_per_footage_s"] = round(float(timing["compute_s"]) / float(timing["footage_s"]), 1)
        out["compute"] = timing
    out["note"] = "proxies only (see ci/presenter_metrics.py): none of these says whether the clip looks good"
    return out


def contact_sheets(video: str, out_prefix: str, n_spread: int = 12, n_run: int = 6, run_at_s: float | None = None,
                   width: int = 240) -> list[str]:
    """Two JPEGs: `n_spread` frames spread across the clip, and `n_run` consecutive frames (face crop) from the middle
    (or run_at_s), for looking at warping, teeth, eyes and edges."""
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", video],
                               capture_output=True, text=True, check=True).stdout.strip())
    n = max(1, int(dur * FPS))
    step = max(1, n // n_spread)
    a = f"{out_prefix}_spread.jpg"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", video, "-vf",
                    f"select='not(mod(n\\,{step}))',scale={width}:-2,tile={n_spread}x1", "-frames:v", "1", "-q:v", "4", a],
                   check=True)
    start = int((run_at_s if run_at_s is not None else dur / 2) * FPS)
    b = f"{out_prefix}_run.jpg"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", video, "-vf",
                    f"select='between(n\\,{start}\\,{start + n_run - 1})',crop=iw*0.56:ih*0.34:iw*0.22:ih*0.2,"
                    f"scale=320:-2,tile={n_run}x1", "-frames:v", "1", "-q:v", "3", b], check=True)
    return [a, b]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--landmarker", required=True)
    ap.add_argument("--source")
    ap.add_argument("--timing")
    ap.add_argument("--json")
    ap.add_argument("--sheets", help="output prefix for contact sheets")
    a = ap.parse_args(argv)
    timing = json.load(open(a.timing)) if a.timing else None
    r = measure(a.video, a.landmarker, a.source, timing)
    if a.sheets:
        r["contact_sheets"] = [os.path.basename(p) for p in contact_sheets(a.video, a.sheets)]
    print(json.dumps(r, indent=1))
    if a.json:
        with open(a.json, "w") as fh:
            json.dump(r, fh, indent=2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
