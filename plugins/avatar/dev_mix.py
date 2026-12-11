"""Development mix for the first run of the rehearsal workflow (HOOKYARD_AVATAR=dev_mix): the FIRST clip of a batch is
rendered for real by `modal_presenter` (one short clip, a few cents), every other clip by the offline `placeholder`.
Proves the Modal path, storage and the whole chain on a 3 s clip before the real run spends anything more."""
from __future__ import annotations

from hookyard_engine.slots import Avatar, Media
from plugins.avatar import modal_presenter, placeholder


class Plugin(Avatar):
    name = "dev_mix"
    renders_mp4 = True
    score_first_clip_only = True      # only the first clip is real lip-sync; score that one

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.real = modal_presenter.Plugin(*a, **k)
        self.fake = placeholder.Plugin(*a, **k)
        self.real_keys: list[str] = []

    def list_avatars(self) -> list[dict]:
        return self.real.list_avatars()

    def render(self, avatar_id: str, audio: Media, script: str) -> Media:
        return self.fake.render(avatar_id, audio, script)

    def render_many(self, avatar_id, jobs, on_done=None) -> dict[str, Media]:
        out = {}
        if jobs and not self.real_keys:
            out.update(self.real.render_many(avatar_id, jobs[:1], on_done))
            self.real_keys.append(jobs[0][0])
            jobs = jobs[1:]
        out.update(self.fake.render_many(avatar_id, jobs, on_done))
        return out

    def estimate_usd(self, footage_s: list[float]) -> float:
        return self.real.estimate_usd(footage_s[:1])

    def usage(self) -> list[dict]:
        return self.real.usage()

    def sync_score(self, mp4: bytes) -> dict | None:
        return self.real.sync_score(mp4)
