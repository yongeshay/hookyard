"""Chatterbox 500M (Resemble AI; MIT) speaking in a SYNTHETIC woman's voice. Select with HOOKYARD_VOICE=chatterbox_female.

Round one's 500M model had the most natural pitch movement but only a man's stock voice. Chatterbox can condition on a short
reference clip, so the clip here is made by us from Kokoro-82M (Apache-2.0) American voice `af_heart` (about 9 s; see
`_chatterbox_core.reference_clip`). No real person's recording is ever used or cloned. The output carries Resemble AI's PerTh
watermark like every Chatterbox output (left on).

Two settings: `calm` (exaggeration 0.5, the authors' default; cfg_weight 0.4: a little slower and more deliberate) and `lively`
(exaggeration 0.7, cfg_weight 0.3; the authors say higher exaggeration also speeds speech up). Beat energy moves exaggeration
by at most +-0.05 so the read does not swing between sentences. Sentences of a beat are read as one text (smooth joins).
`HOOKYARD_VOICE_STYLE=calm|lively` (default calm), `HOOKYARD_CB_REF_VOICE` (Kokoro voice for the reference, default af_heart).
"""
from __future__ import annotations

import os

from plugins.voice import _chatterbox_core as core
from plugins.voice._directed import DirectedVoice

STYLES = {
    "calm": {"exaggeration": 0.50, "cfg_weight": 0.40, "temperature": 0.75},
    "lively": {"exaggeration": 0.70, "cfg_weight": 0.30, "temperature": 0.80},
}
VOICES = [{"id": "kokoro-ref", "name": "Chatterbox on a synthetic Kokoro af_heart reference (US, woman)", "group": "woman"}]


class Plugin(DirectedVoice):
    name = "chatterbox_female"
    rate = core.SAMPLE_RATE
    STYLES = STYLES
    group_by_beat = True

    def list_voices(self) -> list[dict]:
        return [dict(v) for v in VOICES]

    def release(self) -> None:
        core.unload()

    def engine_label(self) -> str:
        return "chatterbox-500m+synthetic-reference"

    def unit_params(self, unit, style: str) -> dict:
        t = STYLES[style if style in STYLES else "calm"]
        return {"exaggeration": round(t["exaggeration"] + (unit.energy - 0.6) * 0.2, 3), "cfg_weight": t["cfg_weight"],
                "temperature": t["temperature"]}

    def synth_unit(self, unit, voice_id: str, params: dict, seed: int):
        ref = core.reference_clip(os.environ.get("HOOKYARD_CB_REF_VOICE") or "af_heart")
        core.use_reference(ref, params["exaggeration"])
        return core.synthesize(unit.text, seed=seed, **params)
