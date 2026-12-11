#!/usr/bin/env python3
"""Placeholder inputs for the Edit stage while the real voice and presenter plug-ins (M3) are not merged.

presenter: an obviously fake 9:16 "talking" cartoon (flat shapes, mouth driven by the speech loudness, a banner that says
PLACEHOLDER) so cuts, captions and joins can be judged by eye. Any real avatar mp4 works in its place.
product images: synthetic shapes and text labelled DEMO, standing in for the brand's own product media.

  python render/demo/placeholder.py presenter assets/voice.flac out.mp4
  python render/demo/placeholder.py products outdir
Needs ffmpeg, pillow, numpy.
"""
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FPS = 30
W, H = 540, 960          # drawn small, upscaled by ffmpeg to 1080x1920


def _font(size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(FONT, size)
    except OSError:
        return ImageFont.load_default()


def _envelope(audio: str, n_frames: int) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", audio, "-ac", "1", "-ar", "16000", "-f", "f32le", "-"],
                         capture_output=True, check=True).stdout
    x = np.frombuffer(raw, dtype="<f4")
    hop = 16000 // FPS
    env = np.zeros(n_frames)
    for i in range(n_frames):
        seg = x[i * hop:(i + 1) * hop + hop // 2]
        env[i] = float(np.sqrt(np.mean(seg ** 2))) if seg.size else 0.0
    peak = max(env.max(), 1e-6)
    return np.clip(env / (0.55 * peak), 0, 1)


def _frame(i: int, mouth: float, hue: int) -> Image.Image:
    img = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(img)
    for y in range(0, H, 4):                      # soft vertical gradient
        t = y / H
        d.rectangle([0, y, W, y + 4], fill=(int(40 + 30 * t), int(70 + 40 * t + hue), int(95 + 45 * t)))
    # three out-of-step sways so the clip is never still, as a real presenter never is (a still clip would look frozen)
    bob = int(5 * math.sin(i / 11) + 4 * math.sin(i / 7.3))
    sway = int(9 * math.sin(i / 23) + 5 * math.sin(i / 5.1 + hue))
    d.rounded_rectangle([90 + sway // 2, 560 + bob, 450 + sway // 2, 1000], radius=120, fill=(230, 120, 90))            # torso
    d.rectangle([232 + sway, 520 + bob, 308 + sway, 580 + bob], fill=(236, 190, 160))                                 # neck
    d.ellipse([140 + sway, 230 + bob, 400 + sway, 540 + bob], fill=(240, 196, 166))                                   # head
    d.pieslice([130 + sway, 205 + bob, 410 + sway, 440 + bob], 180, 360, fill=(70, 50, 45))                           # hair
    blink = (i % 70) < 4
    for ex in (215, 325):
        eh = 3 if blink else 15
        d.ellipse([ex - 13 + sway, 370 + bob - eh, ex + 13 + sway, 370 + bob + eh], fill=(35, 35, 45))
    m = 8 + int(34 * mouth)
    d.ellipse([245 + sway, 440 + bob, 295 + sway, 440 + bob + m], fill=(120, 40, 50))                                 # mouth opens with the voice
    d.rectangle([0, 700, W, 760], fill=(20, 20, 30))
    d.text((W // 2, 730), "PLACEHOLDER PRESENTER", font=_font(30), fill=(255, 220, 90), anchor="mm")
    d.text((W // 2, 790), "not a real person - ffmpeg test clip", font=_font(20), fill=(220, 220, 230), anchor="mm")
    return img


def make_presenter(audio: str, out: str, hue: int = 0, tail: float = 0.0) -> float:
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", audio],
                               capture_output=True, text=True, check=True).stdout.strip()) + tail
    n = int(math.ceil(dur * FPS))
    env = _envelope(audio, n)
    enc = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS),
                            "-i", "-", "-vf", "scale=1080:1920:flags=lanczos", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                            "-pix_fmt", "yuv420p", "-r", str(FPS), out], stdin=subprocess.PIPE)
    for i in range(n):
        enc.stdin.write(_frame(i, float(env[i]), hue).tobytes())
    enc.stdin.close()
    if enc.wait() != 0:
        raise RuntimeError("ffmpeg failed")
    return dur


def make_products(outdir: str) -> list[dict]:
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    specs = [("flask", "DEMO: the flask", (40, 120, 110), ["flask", "bottle", "trail", "product", "close"]),
             ("lid", "DEMO: dishwasher lid", (110, 70, 140), ["lid", "dishwasher", "rack"]),
             ("cupholder", "DEMO: cup holder fit", (150, 90, 40), ["cup", "holder", "fits", "standard"])]
    items = []
    for name, label, col, tags in specs:
        img = Image.new("RGB", (1080, 1350), col)          # 4:5, like a typical product photo
        d = ImageDraw.Draw(img)
        d.rounded_rectangle([390, 330, 690, 1100], radius=90, fill=(235, 240, 245), outline=(20, 20, 30), width=8)   # body
        d.rounded_rectangle([450, 230, 630, 340], radius=30, fill=(30, 30, 40))                                     # lid
        d.rectangle([390, 560, 690, 640], fill=col)
        d.text((540, 200), label, font=_font(46), fill=(255, 255, 255), anchor="mm")
        d.text((540, 1230), "DEMO IMAGE", font=_font(70), fill=(255, 230, 90), anchor="mm")
        d.text((540, 1305), "synthetic placeholder", font=_font(34), fill=(255, 255, 255), anchor="mm")
        p = out / f"{name}.png"
        img.save(p)
        items.append({"path": str(p), "kind": "image", "tags": tags, "label": label})
    return items


if __name__ == "__main__":
    if sys.argv[1] == "presenter":
        print(make_presenter(sys.argv[2], sys.argv[3]))
    elif sys.argv[1] == "products":
        print(make_products(sys.argv[2]))
