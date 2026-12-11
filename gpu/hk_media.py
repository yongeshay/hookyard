"""Media helpers shared by the Modal containers and the CI scripts. Needs numpy, opencv and ffmpeg on PATH;
MediaPipe only for the face functions. No modal import, no network."""
from __future__ import annotations

import json
import math
import os
import subprocess
import tempfile

import numpy as np

FPS = 25
OUT_W, OUT_H = 720, 1280  # 9:16
AI_FLAG = "ai_generated_presenter"


def decode_image(data: bytes):
    import cv2
    img = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        raise ValueError("could not decode image")
    return img


def fit_9x16(img, w: int = OUT_W, h: int = OUT_H, margin: float = 1.06):
    """Cover-crop to w x h, leaving `margin` headroom so the idle motion never shows an edge."""
    import cv2
    ih, iw = img.shape[:2]
    scale = max(w * margin / iw, h * margin / ih)
    big = cv2.resize(img, (int(math.ceil(iw * scale)), int(math.ceil(ih * scale))), interpolation=cv2.INTER_LANCZOS4)
    return big


def base_frames(img, n: int, w: int = OUT_W, h: int = OUT_H, seed: int = 7) -> list:
    """A still portrait made into an idle 'base clip': slow push-in plus a small sway, so the result
    is not a frozen photo with a moving mouth. Deterministic for a given seed."""
    import cv2
    big = fit_9x16(img, w, h)
    bh, bw = big.shape[:2]
    rng = np.random.default_rng(seed)
    ph1, ph2 = rng.uniform(0, 2 * math.pi, 2)
    frames = []
    for i in range(n):
        t = i / FPS
        zoom = 1.0 + 0.02 * min(t / 6.0, 1.0)            # up to 2% push-in over 6 s
        dx = 6.0 * math.sin(2 * math.pi * t / 7.0 + ph1)   # px sway
        dy = 4.0 * math.sin(2 * math.pi * t / 5.0 + ph2)
        ang = 0.4 * math.sin(2 * math.pi * t / 9.0 + ph1)  # degrees
        m = cv2.getRotationMatrix2D((bw / 2, bh / 2), ang, zoom)
        m[0, 2] += dx - (bw - w) / 2
        m[1, 2] += dy - (bh - h) / 2
        frames.append(cv2.warpAffine(big, m, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT))
    return frames


def wav_duration(path: str) -> float:
    import soundfile as sf
    info = sf.info(path)
    return info.frames / float(info.samplerate)


def metadata_args(meta: dict) -> list[str]:
    """MP4 tags. The AI flag always goes in, whatever the caller passes."""
    meta = {**meta, AI_FLAG: True}
    return ["-metadata", "comment=" + json.dumps(meta, sort_keys=True, separators=(",", ":")),
            "-metadata", f"description={AI_FLAG}=true"]


def encode_frames(frames: list, wav_path: str | None, out_path: str, fps: int = FPS, meta: dict | None = None,
                  crf: int = 20) -> None:
    """BGR frames (same size) + optional wav -> H.264/AAC mp4 with the AI flag in its metadata."""
    h, w = frames[0].shape[:2]
    cmd = ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{w}x{h}", "-r", str(fps),
           "-i", "-"]
    if wav_path:
        cmd += ["-i", wav_path, "-c:a", "aac", "-b:a", "128k", "-shortest"]
    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", *metadata_args(meta or {}), out_path]
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    for f in frames:
        p.stdin.write(np.ascontiguousarray(f).tobytes())
    p.stdin.close()
    if p.wait() != 0:
        raise RuntimeError("ffmpeg encode failed")


def finish_mp4(src: str, wav_path: str | None, out_path: str, meta: dict, w: int = OUT_W, h: int = OUT_H) -> None:
    """Re-encode any model output to w x h 9:16 (scale + pad), mux the audio, stamp the AI flag."""
    vf = f"scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,fps={FPS},format=yuv420p"
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", src]
    if wav_path:
        cmd += ["-i", wav_path, "-map", "0:v:0", "-map", "1:a:0", "-c:a", "aac", "-b:a", "128k", "-shortest"]
    cmd += ["-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-movflags", "+faststart",
            *metadata_args(meta), out_path]
    subprocess.run(cmd, check=True)


def read_mp4_meta(path: str) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format_tags:format=duration:stream=width,height,codec_type",
                          "-of", "json", path], capture_output=True, text=True, check=True).stdout
    return json.loads(out)


# ---------------------------------------------------------------- faces (MediaPipe Face Mesh, Apache-2.0)
# Landmark ids in the 468-point mesh
MP_NOSE_MID = 5          # lower nose bridge (stands in for point 29 of the 68-point scheme MuseTalk uses)
MP_CHIN = 152
MP_LIP_TOP, MP_LIP_BOTTOM = 13, 14
MP_FOREHEAD, MP_BROW_L, MP_BROW_R = 10, [70, 63, 105, 66, 107], [300, 293, 334, 296, 336]
MP_NOSE_SET = [197, 195, 5, 4]


class FaceMesh:
    def __init__(self, static: bool = False):
        import mediapipe as mp
        self._fm = mp.solutions.face_mesh.FaceMesh(static_image_mode=static, max_num_faces=1,
                                                   refine_landmarks=False, min_detection_confidence=0.5,
                                                   min_tracking_confidence=0.5)

    def points(self, bgr) -> np.ndarray | None:
        """468 x 2 pixel coordinates, or None when no face is found."""
        import cv2
        h, w = bgr.shape[:2]
        res = self._fm.process(cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB))
        if not res.multi_face_landmarks:
            return None
        lm = res.multi_face_landmarks[0].landmark
        return np.array([[p.x * w, p.y * h] for p in lm], dtype=np.float32)

    def close(self):
        self._fm.close()


def musetalk_box(pts: np.ndarray, frame_shape) -> tuple[int, int, int, int]:
    """MuseTalk's crop rule (upper bound mirrored around the nose, down to the chin, ear to ear)."""
    h, w = frame_shape[:2]
    half_y = pts[MP_NOSE_MID, 1]
    max_y = pts[:, 1].max()
    upper = max(0.0, half_y - (max_y - half_y))
    x1, x2 = max(0, int(pts[:, 0].min())), min(w, int(pts[:, 0].max()))
    return x1, int(upper), x2, min(h, int(max_y))


def smooth_boxes(boxes: list, k: int = 5) -> list:
    arr = np.array(boxes, dtype=np.float32)
    out = arr.copy()
    for i in range(len(arr)):
        lo, hi = max(0, i - k // 2), min(len(arr), i + k // 2 + 1)
        out[i] = arr[lo:hi].mean(axis=0)
    return [tuple(int(round(v)) for v in b) for b in out]


def mouth_openness(pts: np.ndarray) -> float:
    """Inner-lip gap divided by face height (forehead to chin)."""
    face_h = max(float(np.linalg.norm(pts[MP_FOREHEAD] - pts[MP_CHIN])), 1.0)
    return float(np.linalg.norm(pts[MP_LIP_TOP] - pts[MP_LIP_BOTTOM])) / face_h


def tmpdir() -> str:
    return tempfile.mkdtemp(prefix="hk-")


def write_bytes(path: str, data: bytes) -> str:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
    return path
