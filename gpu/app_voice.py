"""Kokoro-82M TTS (Apache-2.0) as a Modal CPU function, for the `modal_kokoro` voice plug-in.

Deploy: modal deploy -m gpu.app_voice
No GPU. The default voice route is the `kokoro` plug-in on the GitHub Actions runner (free); this app exists for
callers that cannot run torch themselves (e.g. a small web worker). Weights cache in the hookyard-weights Volume.
"""
from __future__ import annotations

from pathlib import Path

import modal

from gpu import hk_modal as hk

APP_NAME = "hookyard-voice"
CORE = Path(__file__).resolve().parent.parent / "plugins" / "voice" / "_kokoro_core.py"

image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("espeak-ng")
    .pip_install("torch", index_url="https://download.pytorch.org/whl/cpu")
    .pip_install("kokoro==0.9.4", "soundfile", "en_core_web_sm @ https://github.com/explosion/spacy-models/releases/download/en_core_web_sm-3.8.0/en_core_web_sm-3.8.0-py3-none-any.whl")
    .env({"HF_HOME": f"{hk.WEIGHTS_DIR}/hf", "HF_HUB_DISABLE_PROGRESS_BARS": "1"})
    .add_local_file(CORE, "/root/kokoro_core.py")
    .add_local_python_source("gpu")
)
app = modal.App(APP_NAME, image=image)


@app.function(cpu=2.0, memory=4096, timeout=300, scaledown_window=hk.SCALEDOWN, max_containers=2,
              volumes={hk.WEIGHTS_DIR: hk.WEIGHTS})
def tts(text: str, voice_id: str, speed: float = 1.0) -> dict:
    import kokoro_core
    out = kokoro_core.synthesize(text, voice_id, speed)
    hk.WEIGHTS.commit()  # keeps the downloaded Kokoro weights for the next cold start
    return out
