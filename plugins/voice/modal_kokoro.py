"""Kokoro-82M in a Modal CPU function (app `hookyard-voice`). Select with HOOKYARD_VOICE=modal_kokoro.

Needs the `modal` client and MODAL_TOKEN_ID / MODAL_TOKEN_SECRET in the environment, so it only runs inside
GitHub Actions. Costs CPU seconds on Modal (no GPU); prefer `kokoro` where the runner can do the work itself.
"""
from hookyard_engine.slots import Media, Voice
from plugins.voice import _kokoro_core as core

APP, FUNCTION = "hookyard-voice", "tts"


class Plugin(Voice):
    name = "modal_kokoro"
    paid = True              # Modal credit: checked against the Modal monthly budget before every call
    timeout_s = 300
    # a CPU container for up to timeout_s, priced like gpu/budget.call_cost(None, 300, 1 core, 4 GiB)
    WORST_CASE_USD = 0.03

    def list_voices(self) -> list[dict]:
        return [dict(v) for v in core.VOICES]

    def _remote(self):
        import modal  # only needed when this plug-in is selected
        return modal.Function.from_name(APP, FUNCTION)

    def synthesize(self, text: str, voice_id: str | None = None) -> Media:
        self.require_modal_budget(self.WORST_CASE_USD, "modal_kokoro tts")
        call = self._remote().spawn(text, voice_id or core.VOICES[0]["id"])
        try:
            out = call.get(timeout=self.timeout_s)
        except TimeoutError:
            call.cancel()
            raise
        return Media(out["wav"], duration_s=out["duration_s"], mime="audio/wav",
                     meta={"words": out["words"], "voice_id": out["voice_id"], "engine": "kokoro-82m@modal"})
