"""Chatterbox (Resemble AI; MIT code and weights) on the local CPU, spoken through the read director.
Select with HOOKYARD_VOICE=chatterbox. Free; about 6 to 10 s of compute per second of speech on a 2-vCPU runner.

Needs `pip install chatterbox-tts==0.1.7 "setuptools<81"` (Python 3.11, torch 2.6 CPU) and the weights from Hugging Face
(`ResembleAI/chatterbox`, cached in Actions). The model gives no word timings, so they come from whisper.cpp
(see _directed.py). `HOOKYARD_VOICE_STYLE=neutral|expressive` (default expressive), `HOOKYARD_VOICE_SEED` (default 7).

Controls this model really has: `exaggeration` (emotion intensity; the authors say higher also speeds speech up),
`cfg_weight` (pacing and adherence; lower is slower and more deliberate), `temperature`, plus punctuation. There is no
speed parameter and no word-level emphasis, so the hook's key word is not marked for this model (the whole hook sentence
is read brighter instead). Built-in PerTh watermark in every output: see docs/MODELS.md.
"""
from __future__ import annotations

from plugins.voice import _chatterbox_core as core
from plugins.voice._directed import DirectedVoice

# exaggeration, cfg_weight per beat. neutral = the authors' defaults (0.5 / 0.5) with a small lift on the hook and a
# steadier call to action; expressive follows their "expressive or dramatic speech" advice (higher exaggeration, lower cfg).
STYLES = {
    "neutral": {"hook": (0.60, 0.45), "situation": (0.50, 0.50), "point": (0.50, 0.50), "proof": (0.50, 0.50),
                "offer": (0.50, 0.50), "cta": (0.45, 0.55), "temperature": 0.8},
    "expressive": {"hook": (0.85, 0.30), "situation": (0.70, 0.35), "point": (0.75, 0.35), "proof": (0.75, 0.35),
                   "offer": (0.75, 0.35), "cta": (0.55, 0.50), "temperature": 0.85},
}
VOICES = [{"id": "default", "name": "Chatterbox built-in voice (authors' stock voice)", "group": "man"}]


class Plugin(DirectedVoice):
    name = "chatterbox"
    rate = core.SAMPLE_RATE
    STYLES = STYLES

    def list_voices(self) -> list[dict]:
        return [dict(v) for v in VOICES]

    def release(self) -> None:
        core.unload()

    def engine_label(self) -> str:
        return "chatterbox-500m"

    def unit_params(self, unit, style: str) -> dict:
        table = STYLES[style]
        ex, cfg = table.get(unit.beat, table["point"])
        return {"exaggeration": ex, "cfg_weight": cfg, "temperature": table["temperature"]}

    def synth_unit(self, unit, voice_id: str, params: dict, seed: int):
        return core.synthesize(unit.text, seed=seed, **params)
