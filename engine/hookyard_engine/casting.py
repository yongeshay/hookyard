"""Voice caster: maps a presenter to a voice, deterministically (used by Voice.cast_voice).

Same presenter id + same voice list -> same voice, on every machine and every run. A presenter's
`voice_group` ("woman" / "man") narrows the choice; without one, any voice can be picked.
"""
from __future__ import annotations

import hashlib


def cast_voice(presenter_id: str, voices: list[dict], voice_group: str | None = None) -> dict:
    if not voices:
        raise ValueError("no voices to cast from")
    pool = sorted(voices, key=lambda v: v["id"])
    if voice_group:
        matching = [v for v in pool if v.get("group") == voice_group]
        pool = matching or pool
    idx = int(hashlib.sha256(f"hookyard-voice|{presenter_id}".encode()).hexdigest()[:12], 16) % len(pool)
    return pool[idx]
