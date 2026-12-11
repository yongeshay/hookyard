"""Kokoro-82M text-to-speech (Apache-2.0, https://huggingface.co/hexgrad/Kokoro-82M), CPU.

Used by the `kokoro` voice plug-in (runs in-process, e.g. on a GitHub Actions runner) and copied into the
Modal CPU image for `modal_kokoro`. Imports torch/kokoro lazily so the engine and tests never need them.
"""
from __future__ import annotations

import io
import threading

SAMPLE_RATE = 24000
REPO_ID = "hexgrad/Kokoro-82M"

# Voices shipped with Kokoro-82M. group = voice group the caster matches on; lang = KPipeline lang_code.
VOICES = [
    {"id": "af_heart", "name": "Heart (US, woman)", "group": "woman", "accent": "us", "lang": "a"},
    {"id": "af_bella", "name": "Bella (US, woman)", "group": "woman", "accent": "us", "lang": "a"},
    {"id": "af_nicole", "name": "Nicole (US, woman)", "group": "woman", "accent": "us", "lang": "a"},
    {"id": "af_sarah", "name": "Sarah (US, woman)", "group": "woman", "accent": "us", "lang": "a"},
    {"id": "bf_emma", "name": "Emma (UK, woman)", "group": "woman", "accent": "uk", "lang": "b"},
    {"id": "bf_isabella", "name": "Isabella (UK, woman)", "group": "woman", "accent": "uk", "lang": "b"},
    {"id": "am_michael", "name": "Michael (US, man)", "group": "man", "accent": "us", "lang": "a"},
    {"id": "am_fenrir", "name": "Fenrir (US, man)", "group": "man", "accent": "us", "lang": "a"},
    {"id": "am_puck", "name": "Puck (US, man)", "group": "man", "accent": "us", "lang": "a"},
    {"id": "am_eric", "name": "Eric (US, man)", "group": "man", "accent": "us", "lang": "a"},
    {"id": "bm_george", "name": "George (UK, man)", "group": "man", "accent": "uk", "lang": "b"},
    {"id": "bm_fable", "name": "Fable (UK, man)", "group": "man", "accent": "uk", "lang": "b"},
]
VOICE_IDS = {v["id"]: v for v in VOICES}

_pipelines: dict = {}
_lock = threading.Lock()


def _pipeline(lang: str):
    with _lock:
        if lang not in _pipelines:
            from kokoro import KPipeline  # heavy import, only when we really synthesize
            _pipelines[lang] = KPipeline(lang_code=lang, repo_id=REPO_ID)
        return _pipelines[lang]


def synthesize(text: str, voice_id: str, speed: float = 1.0) -> dict:
    """-> {"wav": bytes (16-bit PCM WAV, 24 kHz mono), "duration_s", "words": [{"word", "start", "end"}],
    "voice_id", "sample_rate"}. Word times are seconds from the start of the file (None when Kokoro gives none)."""
    if voice_id not in VOICE_IDS:
        raise ValueError(f"unknown Kokoro voice {voice_id!r}")
    import numpy as np
    import soundfile as sf

    pipe = _pipeline(VOICE_IDS[voice_id]["lang"])
    chunks, words, offset = [], [], 0.0
    for result in pipe(text, voice=voice_id, speed=speed):
        audio = result.audio
        if audio is None:
            continue
        audio = audio.detach().cpu().numpy() if hasattr(audio, "detach") else np.asarray(audio)
        for tok in (getattr(result, "tokens", None) or []):
            st, en = getattr(tok, "start_ts", None), getattr(tok, "end_ts", None)
            word = (getattr(tok, "text", "") or "").strip()
            if not word or not any(ch.isalnum() for ch in word):
                continue
            words.append({"word": word,
                          "start": None if st is None else round(offset + float(st), 3),
                          "end": None if en is None else round(offset + float(en), 3)})
        chunks.append(audio.astype("float32"))
        offset += len(audio) / SAMPLE_RATE
    if not chunks:
        raise RuntimeError("Kokoro returned no audio")
    pcm = np.concatenate(chunks)
    buf = io.BytesIO()
    sf.write(buf, pcm, SAMPLE_RATE, format="WAV", subtype="PCM_16")
    return {"wav": buf.getvalue(), "duration_s": round(len(pcm) / SAMPLE_RATE, 3), "words": words,
            "voice_id": voice_id, "sample_rate": SAMPLE_RATE}
