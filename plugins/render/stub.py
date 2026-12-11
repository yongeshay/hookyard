from hookyard_engine.slots import Media, Render
from plugins._stubutil import fake_bytes


class Plugin(Render):
    name = "stub"

    def compose(self, footage: Media, audio: Media, captions: str, music: str | None = None) -> Media:
        return Media(fake_bytes("video", footage.data, audio.data, captions, music),
                     duration_s=max(footage.duration_s, audio.duration_s), mime="video/stub")

    def swap_hook(self, base: Media, hook_text: str, label: str) -> Media:
        return Media(fake_bytes("variant", base.data, hook_text, label), duration_s=base.duration_s, mime="video/stub")
