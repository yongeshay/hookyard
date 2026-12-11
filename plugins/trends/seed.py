"""Seed source: a hand-written library of well-known short-video formats and hook structures.

Works with no keys and no network. It is NOT live data: every row says so, carries no numbers, and has
evidence "seed". The file is plugins/trends/seed_library.json.
"""
import json
from pathlib import Path

from hookyard_engine.slots import Trends

LIBRARY = Path(__file__).with_name("seed_library.json")
LABEL = "seed library, not live"


def load_library() -> dict:
    return json.loads(LIBRARY.read_text(encoding="utf-8"))


class Plugin(Trends):
    name = "seed"

    def fetch(self, profile: dict, limit: int = 40, brief: dict | None = None) -> list[dict]:
        lib = load_library()
        rows = [{
            "kind": e["kind"], "title": e["title"], "source": "seed", "evidence": "seed", "evidence_url": None,
            "observed": None, "score": None,
            "data": {"label": LABEL, "library_id": e["id"], "library_version": lib["version"],
                     "structure": e["structure"], "tags": e["tags"]},
        } for e in lib["entries"]][:limit]
        self._status = {"seed": f"ok: {len(rows)} rows ({LABEL})"}
        return rows

    def status(self) -> dict[str, str]:
        return dict(getattr(self, "_status", {}))
