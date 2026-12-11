"""Offline placeholder presenter (CPU, free): an obviously fake cartoon whose mouth follows the voice loudness, with a
PLACEHOLDER banner (render/demo/placeholder.py). HOOKYARD_AVATAR=placeholder. For development and tests only: it lets
the whole chain (cut, captions, variants) run without Modal. Never a product path."""
from __future__ import annotations

import os
import sys
import tempfile

from hookyard_engine.slots import Avatar, Media
from plugins.avatar.modal_presenter import load_gallery

_DEMO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "render", "demo")


class Plugin(Avatar):
    name = "placeholder"
    renders_mp4 = True

    def list_avatars(self) -> list[dict]:
        return [{"id": p["id"], "name": p["name"], "voice_group": p["voice_group"]} for p in load_gallery()["presenters"]]

    def render(self, avatar_id: str, audio: Media, script: str) -> Media:
        if os.path.abspath(_DEMO) not in sys.path:
            sys.path.insert(0, os.path.abspath(_DEMO))
        import placeholder  # render/demo/placeholder.py

        with tempfile.TemporaryDirectory() as d:
            wav, mp4 = os.path.join(d, "in.wav"), os.path.join(d, "out.mp4")
            with open(wav, "wb") as fh:
                fh.write(audio.data)
            placeholder.make_presenter(wav, mp4, hue=sum(map(ord, avatar_id)) % 40)
            with open(mp4, "rb") as fh:
                data = fh.read()
        return Media(data, duration_s=audio.duration_s, mime="video/mp4",
                     meta={"ai_generated_presenter": True, "presenter_id": avatar_id, "engine": "placeholder"})
