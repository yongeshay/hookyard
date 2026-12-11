"""Chatterbox-Turbo (Resemble AI; MIT code and weights; 350M, one-step decoder) on the local CPU, spoken through the read
director. Select with HOOKYARD_VOICE=chatterbox_turbo. Free; about 3 s of compute per second of speech on a 2-vCPU runner,
about twice as fast as `chatterbox`, and its built-in voice is a woman's (median pitch about 225 Hz), which `chatterbox`'s is not.

Needs the same packages as `chatterbox` and the weights from `ResembleAI/chatterbox-turbo` (about 3 GB, cached in Actions).
What this model really has: sampling temperature, top-k, top-p, repetition penalty, paralinguistic tags such as [chuckle]
(not used: a brand script has no place for them), and punctuation. The `exaggeration` and `cfg_weight` controls of
`chatterbox` do not exist here (the library ignores them), so expression comes from the sentence-by-sentence direction and the
temperature. Built-in PerTh watermark in every output, as for `chatterbox`.
"""
from __future__ import annotations

from plugins.voice import _chatterbox_core as core
from plugins.voice._directed import DirectedVoice

STYLES = {   # sampling temperature per beat
    "neutral": {"hook": 0.8, "situation": 0.8, "point": 0.8, "proof": 0.8, "offer": 0.8, "cta": 0.7},
    "expressive": {"hook": 1.05, "situation": 0.95, "point": 1.0, "proof": 1.0, "offer": 1.0, "cta": 0.8},
}
VOICES = [{"id": "default", "name": "Chatterbox-Turbo built-in voice (authors' stock voice)", "group": "woman"}]


class Plugin(DirectedVoice):
    name = "chatterbox_turbo"
    rate = core.SAMPLE_RATE
    STYLES = STYLES

    def list_voices(self) -> list[dict]:
        return [dict(v) for v in VOICES]

    def release(self) -> None:
        core.unload()

    def engine_label(self) -> str:
        return "chatterbox-turbo-350m"

    def unit_params(self, unit, style: str) -> dict:
        table = STYLES[style]
        return {"temperature": table.get(unit.beat, table["point"])}

    def synth_unit(self, unit, voice_id: str, params: dict, seed: int):
        return core.synthesize_turbo(unit.text, seed=seed, **params)
