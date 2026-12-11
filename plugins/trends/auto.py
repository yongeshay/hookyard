"""Runs every trend source that is configured and merges the rows: live official-API rows first (by observed score),
then the seed library. A source without its key is inactive, not an error; a source that fails is reported and skipped."""
from hookyard_engine.slots import Trends
from plugins.trends import meta_ads, seed, youtube

SOURCES = (youtube.Plugin, meta_ads.Plugin, seed.Plugin)


class Plugin(Trends):
    name = "auto"

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        self.sources = [cls(settings=self.settings, tracker=self.tracker, recorder=self.recorder) for cls in SOURCES]
        self._status: dict[str, str] = {}

    def status(self) -> dict[str, str]:
        return dict(self._status)

    def fetch(self, profile: dict, limit: int = 40, brief: dict | None = None) -> list[dict]:
        live: list[dict] = []
        seeds: list[dict] = []
        self._status = {}
        for src in self.sources:
            try:
                rows = src.fetch(profile, limit, brief)
            except Exception as exc:  # noqa: BLE001 - one broken source must not stop the others
                self._status[src.name] = f"error: {type(exc).__name__}: {exc}"[:120]
                continue
            self._status.update(src.status())
            (seeds if src.name == "seed" else live).extend(rows)
        live.sort(key=lambda r: r["score"] or 0, reverse=True)
        return (live + seeds)[:limit]
