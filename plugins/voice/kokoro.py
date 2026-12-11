"""Kokoro-82M on the local CPU (free; Apache-2.0). Select with HOOKYARD_VOICE=kokoro.

Needs `pip install kokoro soundfile` (and `espeak-ng` from apt for rare words). Runs well on a GitHub Actions
runner. Word timings come straight from Kokoro.
"""
from hookyard_engine.slots import Media, Voice
from plugins.voice import _kokoro_core as core


class Plugin(Voice):
    name = "kokoro"

    def list_voices(self) -> list[dict]:
        return [dict(v) for v in core.VOICES]

    supports_speed = True

    def synthesize(self, text: str, voice_id: str | None = None, speed: float = 1.0) -> Media:
        out = core.synthesize(text, voice_id or core.VOICES[0]["id"], speed=speed)
        return Media(out["wav"], duration_s=out["duration_s"], mime="audio/wav",
                     meta={"words": out["words"], "voice_id": out["voice_id"], "engine": "kokoro-82m", "speed": speed})
