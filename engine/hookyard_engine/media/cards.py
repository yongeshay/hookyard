"""Typographic cutaway cards, made in code (Pillow) from a brand kit's `cutaway_cards` when the kit has no media.

Hookyard's own neutral look, never the brand's: a dark slate background with a soft vertical gradient, one short line of
large off-white text and a thin muted accent bar. No logo, no screenshot, no brand colours or fonts. The card covers the
full 1080x1920 frame; its text stays inside broll.CARD_BOX (above the captions band, below the labels), so captions,
the AI label and spec-test notices keep their places on top of it.
"""
from __future__ import annotations

import re
from pathlib import Path

from .broll import CARD_BOX
from .safe import H, W

BG_TOP, BG_BOTTOM = (27, 31, 39), (37, 43, 54)
TEXT, ACCENT = (242, 242, 236), (127, 183, 168)
MAX_SIZE, MIN_SIZE = 112, 64
STOP = set("a an the of and or to in on for with your you is are at by from".split())


def _font(size: int):
    from PIL import ImageFont

    from .captions import find_font
    return ImageFont.truetype(find_font(), size)


def _wrap(text: str, size: int, max_w: int) -> list[str]:
    f = _font(size)
    words, lines, cur = text.split(), [], ""
    for w in words:
        t = f"{cur} {w}".strip()
        if f.getlength(t) <= max_w or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    return lines + ([cur] if cur else [])


def layout(text: str) -> tuple[int, list[str]]:
    """Largest font size (MAX_SIZE down to MIN_SIZE) at which the text fits CARD_BOX in at most 3 lines."""
    x0, y0, x1, y1 = CARD_BOX
    max_w, max_h = x1 - x0 - 40, y1 - y0 - 120
    for size in range(MAX_SIZE, MIN_SIZE - 1, -4):
        lines = _wrap(text, size, max_w)
        if len(lines) <= 3 and len(lines) * size * 1.18 <= max_h and all(_font(size).getlength(ln) <= max_w for ln in lines):
            return size, lines
    return MIN_SIZE, _wrap(text, MIN_SIZE, max_w)[:3]


def make_card(text: str, out: str | Path) -> Path:
    from PIL import Image, ImageDraw
    im = Image.new("RGB", (W, H), BG_TOP)
    d = ImageDraw.Draw(im)
    for y in range(0, H, 4):
        t = y / H
        d.rectangle([0, y, W, y + 4], fill=tuple(round(a + (b - a) * t) for a, b in zip(BG_TOP, BG_BOTTOM)))
    size, lines = layout(text)
    f = _font(size)
    x0, y0, x1, y1 = CARD_BOX
    line_h = round(size * 1.18)
    block = line_h * len(lines)
    top = (y0 + y1) // 2 - block // 2 + 30
    d.rounded_rectangle([W // 2 - 60, top - 70, W // 2 + 60, top - 58], 6, fill=ACCENT)
    for i, ln in enumerate(lines):
        d.text((W // 2, top + i * line_h), ln, font=f, fill=TEXT, anchor="ma")
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    im.save(out)
    return out


def tags_for(text: str, allowed_claims: list[str] | None = None, brand_words: set[str] | None = None) -> list[str]:
    """Words the B-roll picker matches against a beat (its line and shot note): the card's OWN content words only.
    Widening them with the words of the allowed claim they come from ("face", "analysis") put "160+ assessments" over a
    line about before-and-after visualisations in the first real video; a card must say what the beat says.
    `allowed_claims` is kept for callers and not used."""
    own = {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOP and len(w) >= 3}
    return sorted(own - (brand_words or set()))


def cards_from_kit(cards: list[str], allowed_claims: list[str], out_dir: str | Path, product_name: str = "") -> list[dict]:
    """brand_kits.extra.cutaway_cards -> B-roll items of kind "card" ({path, kind, tags, label})."""
    items = []
    for i, text in enumerate(c for c in cards if str(c).strip()):
        p = make_card(str(text).strip(), Path(out_dir) / f"card{i}.png")
        brand = set(re.findall(r"[a-z0-9]+", product_name.lower()))      # the brand name matches every line: not a tag
        items.append({"path": str(p), "kind": "card", "tags": tags_for(str(text), allowed_claims, brand), "label": str(text).strip()})
    return items
