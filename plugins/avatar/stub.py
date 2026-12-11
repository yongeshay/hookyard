from hookyard_engine.slots import Avatar, Media
from plugins._stubutil import fake_bytes


class Plugin(Avatar):
    name = "stub"

    def list_avatars(self) -> list[dict]:
        return [{"id": f"stub-avatar-{i:02d}", "name": f"Synthetic face {i:02d}",
                 "voice_group": "woman" if i % 2 else "man"} for i in range(1, 9)]

    def render(self, avatar_id: str, audio: Media, script: str) -> Media:
        return Media(fake_bytes("footage", avatar_id, script), duration_s=audio.duration_s, mime="video/stub",
                     meta={"ai_generated_presenter": True, "presenter_id": avatar_id, "engine": "stub"})
