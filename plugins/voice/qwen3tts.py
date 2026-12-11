"""Qwen3-TTS 0.6B CustomVoice (Alibaba Qwen; Apache-2.0 code and weights) on the local CPU, spoken through the read director.
Select with HOOKYARD_VOICE=qwen3tts. Free; about 5 s of compute per second of speech on a 2-vCPU runner.

Needs `pip install qwen-tts` (its own pin: transformers 4.57.3, so a separate virtualenv from Chatterbox), `sox` is not
needed for synthesis, and the weights from Hugging Face (`Qwen/Qwen3-TTS-12Hz-0.6B-CustomVoice`, cached in Actions).
Word timings come from whisper.cpp (see _directed.py). `HOOKYARD_VOICE_STYLE=neutral|expressive`, `HOOKYARD_VOICE_SEED`.

Controls this checkpoint really has: sampling temperature (it sets how freely pitch and rhythm vary), the text, and
punctuation. The 1.7B sibling takes natural-language style instructions, but is too heavy for a 7 GB CPU runner.
"""
from __future__ import annotations

from plugins.voice import _qwen_core as core
from plugins.voice._directed import DirectedVoice

STYLES = {   # temperature per beat (the model's own default is 0.9)
    "neutral": {"hook": 0.9, "situation": 0.8, "point": 0.8, "proof": 0.8, "offer": 0.8, "cta": 0.7},
    "expressive": {"hook": 1.15, "situation": 1.0, "point": 1.05, "proof": 1.05, "offer": 1.05, "cta": 0.85},
}
VOICES = [
    {"id": "vivian", "name": "Vivian (bright young woman)", "group": "woman"},
    {"id": "serena", "name": "Serena (warm, gentle young woman)", "group": "woman"},
    {"id": "ryan", "name": "Ryan (dynamic man, English)", "group": "man"},
    {"id": "aiden", "name": "Aiden (sunny American man, English)", "group": "man"},
]


class Plugin(DirectedVoice):
    name = "qwen3tts"
    rate = core.SAMPLE_RATE
    STYLES = STYLES
    max_tempo = 1.10    # no speed control in this checkpoint and it reads slowly: at most 10% pitch-preserving tempo to stay inside the 20-32 s gate

    def list_voices(self) -> list[dict]:
        return [dict(v) for v in VOICES]

    def release(self) -> None:
        core.unload()

    def engine_label(self) -> str:
        return "qwen3-tts-12hz-0.6b-customvoice"

    def unit_params(self, unit, style: str) -> dict:
        table = STYLES[style]
        return {"temperature": table.get(unit.beat, table["point"])}

    def synth_unit(self, unit, voice_id: str, params: dict, seed: int):
        return core.synthesize(unit.text, voice_id, seed=seed, **params)
