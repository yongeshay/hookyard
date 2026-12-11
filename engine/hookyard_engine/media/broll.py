"""B-roll picker: place the brand's own product media on the "point" beats. Pure.

Media comes from the brand kit (`extra.media`: [{path, kind: image|video, tags: [...], label}]). The first point gets a
full-frame cutaway, the next a picture-in-picture card, and so on. Stills get a slow push-in (done by the renderer).
No media in the kit means no b-roll, and the edit goes on without it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .safe import SAFE_BOX, W, Box
from .timeline import OutBeat

MIN_CUTAWAY = 1.2
MAX_CUTAWAY = 3.2
# Where the product picture is drawn (1080x1920 pixels). A full-frame cutaway keeps the product in the upper part of
# the frame, under the AI label and above the caption band; captions that fall in a cutaway move below it (or are
# hidden if they would still touch it). The picture-in-picture card sits upper right.
CUTAWAY_BOX = (0, SAFE_BOX[1] + 90, W, 1290)
PIP_BOX = (W - 352 - 70, 290, W - 70, 290 + 464)
# A typographic card (kind "card", media/cards.py) covers the whole frame; its text stays inside CARD_BOX, which ends
# above the captions band, so captions keep their place while a card is up.
CARD_BOX = (SAFE_BOX[0], 430, SAFE_BOX[2], 1010)


def product_box(mode: str) -> Box:
    return Box(*{"cutaway": CUTAWAY_BOX, "card": CARD_BOX}.get(mode, PIP_BOX))


@dataclass(frozen=True)
class BrollItem:
    path: str
    kind: str                      # "image" | "video"
    tags: tuple[str, ...] = ()
    label: str = ""


@dataclass(frozen=True)
class Placement:
    item: int                      # index into the items list
    mode: str                      # "cutaway" | "pip"
    start: float                   # out time
    end: float


def load_items(raw: list[dict] | None) -> list[BrollItem]:
    items = []
    for r in raw or []:
        kind = str(r.get("kind") or ("video" if str(r.get("path", "")).lower().endswith((".mp4", ".mov", ".webm")) else "image"))
        if r.get("path") and kind in ("image", "video", "card"):
            items.append(BrollItem(str(r["path"]), kind, tuple(str(t).lower() for t in r.get("tags", [])), str(r.get("label", ""))))
    return items


def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z]{3,}", text.lower()))


def pick(items: list[BrollItem], shot: str, used: set[int]) -> int:   # -1: no card fits this beat
    """Best tag overlap with the shot note, preferring media not used yet; ties go to the earliest item. Typographic
    cards are never repeated while an unused one is left (the same text twice reads as a mistake)."""
    shot_words = _words(shot)

    def overlap(i):
        return len(shot_words & (set(items[i].tags) | _words(items[i].label)))
    if items and all(it.kind == "card" for it in items):
        best = sorted(range(len(items)), key=lambda i: (i in used, -overlap(i), i))[0]
        # a card is shown only when it says what the beat says: a card about something else reads as a second,
        # unrelated claim (first real video: "160+ assessments" over a line about visualisations)
        return best if overlap(best) > 0 else -1
    scored = sorted(range(len(items)), key=lambda i: (-overlap(i), i in used, i))
    return scored[0]


def plan_broll(beats: list[OutBeat], items: list[BrollItem]) -> list[Placement]:
    if not items:
        return []
    out, used, n_points = [], set(), 0
    for b in beats:
        if b.kind != "point":
            continue
        start = b.start + 0.5
        end = min(b.end - 0.15, start + MAX_CUTAWAY)
        mode = "cutaway" if n_points % 2 == 0 else "pip"
        n_points += 1
        if end - start < MIN_CUTAWAY:
            continue
        i = pick(items, f"{b.shot} {getattr(b, 'line', '')}", used)
        if i < 0:
            continue
        used.add(i)
        out.append(Placement(i, "card" if items[i].kind == "card" else mode, round(start, 3), round(end, 3)))
    return out
