from hookyard_engine.slots import Trends
from plugins._stubutil import number

KINDS = ["format", "hook", "sound", "ad"]


class Plugin(Trends):
    name = "stub"

    def fetch(self, profile: dict, limit: int = 40, brief: dict | None = None) -> list[dict]:
        out = []
        for i in range(limit):
            kind = KINDS[i % len(KINDS)]
            out.append({
                "kind": kind,
                "title": f"Stub {kind} {i + 1}",
                "evidence_url": f"https://example.invalid/stub/{kind}/{i + 1}",
                "score": number(profile.get("slug"), kind, i, mod=100) / 100,
                "source": "stub",
                "evidence": "stub",
                "observed": None,
                "data": {"source": "stub"},
            })
        return out
