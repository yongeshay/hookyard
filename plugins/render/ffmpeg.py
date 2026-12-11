"""Real render plug-in: ffmpeg + whisper.cpp on CPU. Select it with HOOKYARD_RENDER=ffmpeg.

The slot interface passes bytes (Media). A finished video needs more than that (the script's beats and shot notes, the brand's
media, music, label settings), so the engine's departments call `edit_video` / `make_variants` directly and this plug-in is the
Media-shaped door for everything else: `compose` for plain text + footage + voice, `swap_hook_clip` for a presenter clip.
Plain `swap_hook(base, text, label)` cannot work (a hook is a presenter and a voice, not a string), so it says so.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from hookyard_engine.departments import edit, variants
from hookyard_engine.media import safe
from hookyard_engine.media.ffmpeg import MediaError, need
from hookyard_engine.media.whisper import find_whisper
from hookyard_engine.slots import Media, Render


class Plugin(Render):
    name = "ffmpeg"

    def available(self) -> bool:
        """True when ffmpeg, ffprobe and whisper.cpp with a model are all present."""
        try:
            need("ffmpeg"), need("ffprobe"), find_whisper()
        except MediaError:
            return False
        return True

    def compose(self, footage: Media, audio: Media, captions: str, music: str | None = None) -> Media:
        """Finished 9:16 video from presenter mp4 bytes, speech wav bytes and the spoken text. `music` must be None
        (music comes from the brand's own tracks, see media/music.py)."""
        if music:
            raise MediaError("music is chosen from the brand's own tracks, not passed as a string")
        sentences = [s.strip() for s in captions.replace("?", "?|").replace(".", ".|").replace("!", "!|").split("|") if s.strip()]
        beats = ["hook", "situation"] + ["point"] * max(0, len(sentences) - 3) + ["cta"] if len(sentences) >= 3 else ["hook"] * len(sentences)
        shots = [{"beat": b, "line": s, "shot": ""} for b, s in zip(beats, sentences)]
        label = safe.resolve_ai_label(None, self.settings.plugin_name("avatar"))
        with tempfile.TemporaryDirectory(prefix="hk-render-") as tmp:
            root = Path(tmp)
            (root / "presenter.mp4").write_bytes(footage.data)
            (root / "voice.wav").write_bytes(audio.data)
            base = edit.edit_video(edit.EditInputs(str(root / "presenter.mp4"), str(root / "voice.wav"), shots,
                                                   label=edit.LabelOpts(required=label)), root / "work")
            if not base.gates["ok"]:
                raise MediaError("video failed quality gates twice: " + ", ".join(base.gates["failed"]))
            data = Path(base.path).read_bytes()
            return Media(data, base.duration_s, "video/mp4")

    def swap_hook(self, base: Media, hook_text: str, label: str) -> Media:
        raise MediaError("the ffmpeg render plug-in swaps a hook from a presenter clip: use swap_hook_clip(base_ref, clip)")

    def swap_hook_clip(self, ref: "variants.BaseRef", clip: "variants.HookClip", out_mp4: str) -> dict:
        """One variant on files: returns the record (gates, join checks, timings). The caller owns the files."""
        with tempfile.TemporaryDirectory(prefix="hk-hook-") as tmp:
            return variants.make_variant(clip, ref, tmp, out_mp4)
