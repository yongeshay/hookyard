"""Music matcher. OFF by default; uses only tracks the brand uploaded and confirmed it holds the rights to. Pure.

Nothing is downloaded or bundled. A profile's music setting looks like:
  {"enabled": true, "volume_db": -22, "tracks": [{"id": "t1", "path": "...", "title": "...", "mood": "upbeat", "rights_confirmed": true}]}
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Track:
    id: str
    path: str
    title: str = ""
    mood: str = ""


DEFAULTS = {"enabled": False, "volume_db": -22.0, "duck_ratio": 8.0, "tracks": []}


def usable_tracks(cfg: dict | None) -> tuple[list[Track], list[str]]:
    """(tracks the brand confirmed it may use, reasons for any that were skipped)."""
    tracks, skipped = [], []
    for t in (cfg or {}).get("tracks", []):
        if not t.get("path") or not t.get("id"):
            skipped.append(f"track {t.get('id') or '?'}: no file")
        elif t.get("rights_confirmed") is not True:
            skipped.append(f"track {t['id']}: rights not confirmed by the brand")
        else:
            tracks.append(Track(str(t["id"]), str(t["path"]), str(t.get("title", "")), str(t.get("mood", ""))))
    return tracks, skipped


def choose(cfg: dict | None, seed: int = 0, mood: str | None = None) -> tuple[Track | None, dict]:
    """Pick one track (same seed, same pick). Returns (track or None, note for the video metadata)."""
    cfg = {**DEFAULTS, **(cfg or {})}
    if not cfg["enabled"]:
        return None, {"music": "off"}
    tracks, skipped = usable_tracks(cfg)
    if not tracks:
        return None, {"music": "off", "reason": "no usable tracks", "skipped": skipped}
    pool = [t for t in tracks if mood and t.mood == mood] or tracks
    t = pool[seed % len(pool)]
    return t, {"music": "on", "track_id": t.id, "title": t.title, "volume_db": float(cfg["volume_db"]), "path": t.path, "skipped": skipped}
