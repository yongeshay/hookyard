"""Kokoro-82M (Apache-2.0) spoken through the read director, with a livelier stock voice. Select with
HOOKYARD_VOICE=kokoro_directed. The cheapest directed route (faster than real time on a CPU runner); `kokoro` itself is unchanged.

What Kokoro really has: a speed parameter per call, a stress mark on a word (`[word](+2)`, a small effect: it only promotes
the word's stress to primary), punctuation, and 54 stock voices of which we use the English ones. Word timings
are taken from whisper.cpp like the other directed plug-ins (sentence spans when it is absent). `HOOKYARD_VOICE_STYLE=neutral|expressive`.
"""
from __future__ import annotations

import os
import re

from plugins.voice import _kokoro_core as core
from plugins.voice._directed import DirectedVoice, style_name

# Livelier stock voices first (measured in docs/PROGRESS.md "Voice, expressive route"); the caster picks among them.
LIVELY = ["af_bella", "af_heart", "af_sarah", "bf_isabella", "am_puck", "am_fenrir"]
# "natural": one even speed everywhere (no per-beat swings, which make audible joins), the stress mark off, and the sentences of a
# beat given to Kokoro as one text so it carries its own rhythm across them; only the beat pauses are ours. The voice to use with
# it is the model card's top-graded American woman, af_heart (VOICES.md overall grade A).
NATURAL_VOICE = "af_heart"
SPEED = {"natural": {}, "neutral": {"hook": 1.03, "cta": 0.96}, "expressive": {"hook": 1.10, "situation": 1.02, "point": 1.02, "cta": 0.93}}


class Plugin(DirectedVoice):
    name = "kokoro_directed"
    NATURAL_VOICE = NATURAL_VOICE          # the voice of the `natural` style (the Gemini fallback reads it from here)
    rate = core.SAMPLE_RATE
    STYLES = SPEED

    def list_voices(self) -> list[dict]:
        by_id = {v["id"]: v for v in core.VOICES}
        return [dict(by_id[i]) for i in LIVELY if i in by_id]

    def engine_label(self) -> str:
        return "kokoro-82m+director"

    def groups(self, reading, style: str):
        self.group_by_beat = style == "natural"
        return super().groups(reading, style)

    def default_voice(self) -> str:
        return NATURAL_VOICE if style_name() == "natural" else super().default_voice()

    def unit_params(self, unit, style: str) -> dict:
        table = SPEED[style]
        return {"speed": round(table.get(unit.beat, 1.0) * float(os.environ.get("HOOKYARD_KOKORO_NATURAL_SPEED", "0.92") if style == "natural" else 1.0), 3),
                "stress": style != "natural"}

    def synth_unit(self, unit, voice_id: str, params: dict, seed: int):
        import numpy as np
        text = unit.text
        if unit.emphasis and params.get("stress", True):                                   # the hook's key word gets Kokoro's stress mark
            text = re.sub(rf"\b{re.escape(unit.emphasis)}\b", f"[{unit.emphasis}](+2)", text, count=1)
        pipe = core._pipeline(core.VOICE_IDS[voice_id]["lang"])
        parts = []
        for res in pipe(text, voice=voice_id, speed=params["speed"]):
            a = res.audio
            if a is None:
                continue
            parts.append((a.detach().cpu().numpy() if hasattr(a, "detach") else np.asarray(a)).astype("float32"))
        if not parts:
            raise RuntimeError("Kokoro returned no audio")
        return np.concatenate(parts)
