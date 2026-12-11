from hookyard_engine.slots import Media, Voice
from plugins._stubutil import fake_bytes


class Plugin(Voice):
    name = "stub"

    def list_voices(self) -> list[dict]:
        return [{"id": "stub-a", "name": "Stub Voice A", "group": "woman"},
                {"id": "stub-b", "name": "Stub Voice B", "group": "man"}]

    def synthesize(self, text: str, voice_id: str | None = None) -> Media:
        voice_id = voice_id or "stub-a"
        words, t = [], 0.0
        for w in text.split():
            words.append({"word": w, "start": round(t, 2), "end": round(t + 0.36, 2)})
            t += 0.4
        return Media(fake_bytes("voice", voice_id, text), duration_s=round(len(text.split()) / 2.5, 2), mime="audio/stub",
                     meta={"words": words, "voice_id": voice_id})
