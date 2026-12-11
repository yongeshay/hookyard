#!/usr/bin/env python3
"""Make the demo speech files with an offline TTS (sherpa-onnx running the Piper "lessac" English voice).

This is a development helper, not part of the engine: the outputs are committed under render/demo/assets so CI does
not need a TTS. To regenerate:
  pip install --break-system-packages "sherpa-onnx==1.12.40" numpy  # 2.x failed to load this voice
  curl -L -o m.tar.bz2 https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/vits-piper-en_US-lessac-medium.tar.bz2
  tar xjf m.tar.bz2
  python render/demo/make_speech.py vits-piper-en_US-lessac-medium
Needs ffmpeg to write FLAC. The speech is synthetic; the real voice plug-in (M3) replaces it later.
"""
import json
import subprocess
import sys
from pathlib import Path

import numpy as np
import sherpa_onnx

HERE = Path(__file__).parent


def main(model_dir: str) -> None:
    d = Path(model_dir)
    cfg = sherpa_onnx.OfflineTtsConfig(model=sherpa_onnx.OfflineTtsModelConfig(vits=sherpa_onnx.OfflineTtsVitsModelConfig(
        model=str(d / "en_US-lessac-medium.onnx"), tokens=str(d / "tokens.txt"), data_dir=str(d / "espeak-ng-data")),
        num_threads=2))
    tts = sherpa_onnx.OfflineTts(cfg)
    out = HERE / "assets"
    out.mkdir(exist_ok=True)
    script = json.loads((HERE / "script.json").read_text())
    jobs = [("voice", " ".join(s["line"] for s in script["shots"]))]
    jobs += [(f"hook_{chr(65 + i)}", t) for i, t in enumerate(json.loads((HERE / "hooks.json").read_text()))]
    for name, text in jobs:
        audio = tts.generate(text, sid=0, speed=0.75)
        pcm = (np.clip(np.array(audio.samples), -1, 1) * 32767).astype("<i2").tobytes()
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "s16le", "-ar", str(audio.sample_rate), "-ac", "1", "-i", "-",
                        "-c:a", "flac", str(out / f"{name}.flac")], input=pcm, check=True)
        print(name, round(len(audio.samples) / audio.sample_rate, 2), "s")


if __name__ == "__main__":
    main(sys.argv[1])
