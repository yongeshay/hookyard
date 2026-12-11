"""A directed voice that makes tones instead of speech: for tests of the read director and the assembly (needs numpy only).
Select with HOOKYARD_VOICE=stub_directed. Pitch follows the sentence's energy, length follows its letters, so a test can
tell that the director's choices arrive in the audio."""
from __future__ import annotations

from plugins.voice._directed import DirectedVoice

STYLES = {"neutral": {}, "expressive": {}}


class Plugin(DirectedVoice):
    name = "stub_directed"
    rate = 16000
    STYLES = STYLES

    def list_voices(self) -> list[dict]:
        return [{"id": "tone-a", "name": "Tone A", "group": "woman"}, {"id": "tone-b", "name": "Tone B", "group": "man"}]

    def unit_params(self, unit, style: str) -> dict:
        return {"hz": round(180 + 120 * unit.energy * (1.3 if style == "expressive" else 1.0), 1), "pace": unit.pace}

    def synth_unit(self, unit, voice_id: str, params: dict, seed: int):
        import numpy as np
        secs = max(0.4, len(unit.text) * 0.065 / params["pace"])
        t = np.arange(int(secs * self.rate)) / self.rate
        rng = np.random.default_rng(seed)
        x = 0.3 * np.sin(2 * np.pi * params["hz"] * t) + 0.002 * rng.standard_normal(len(t))
        pad = np.zeros(int(0.12 * self.rate))
        return np.concatenate([pad, x, pad]).astype("float32")
