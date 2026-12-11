"""Caption grouping and ASS subtitle building. Pure apart from reading a font file for measuring text.

Captions are short phrase groups (up to 4 words, at most 2 lines, never wider than CAPTION_MAX_W) in the lower middle of
the frame. The word being spoken is gold and a little larger; the others are white. Libass draws them (ffmpeg `ass` filter).
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .safe import (CAPTION_CENTER_Y, CAPTION_MAX_W, H, LABEL_ANCHORS, LABEL_TEXT, NOTICE_ANCHORS, NOTICE_PAD, NOTICE_SIZE,
                   SAFE_BOX, W, Box, caption_box)

CAP_SIZE = 76
LABEL_SIZE = 38
LINE_HEIGHT = CAP_SIZE * 1.22         # DejaVu line height; a bit generous so the box check stays conservative
CUTAWAY_CAPTION_Y = 1420              # caption centre while a product picture is on screen (below the picture, in safe area)
EMPHASIS = 1.10                       # the current word is drawn 10% larger
HIGHLIGHT = "&H0000D7FF&"             # gold (ASS colours are BGR)
FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
)

Measure = Callable[[str, float], float]   # (text, font size px) -> width px


@dataclass(frozen=True)
class CapWord:
    text: str
    start: float
    end: float


@dataclass(frozen=True)
class Dialogue:
    start: float
    end: float
    text: str
    kind: str        # "caption" | "label"
    box: Box


def find_font() -> str:
    for p in (os.environ.get("HOOKYARD_FONT", ""), *FONT_CANDIDATES):
        if p and Path(p).exists():
            return p
    raise FileNotFoundError("no bold sans font found; install fonts-dejavu-core or set HOOKYARD_FONT")


def font_family(path: str) -> str:
    try:
        from PIL import ImageFont

        return ImageFont.truetype(path, 20).getname()[0]
    except Exception:  # noqa: BLE001 - only used to name the font for libass
        return "DejaVu Sans"


def pil_measure(font_path: str) -> Measure:
    from PIL import ImageFont

    cache: dict[float, ImageFont.FreeTypeFont] = {}

    def measure(text: str, size: float) -> float:
        f = cache.setdefault(size, ImageFont.truetype(font_path, int(size)))
        return float(f.getlength(text))
    return measure


def rough_measure(text: str, size: float) -> float:
    """Fallback when no font is available (and for tests): every character is 0.62 em wide."""
    return len(text) * size * 0.62


def _width(words: list[CapWord], measure: Measure, size: float = CAP_SIZE) -> float:
    return measure(" ".join(w.text for w in words), size) * EMPHASIS   # worst case: every word emphasised


def layout(words: list[CapWord], measure: Measure, max_width: float = CAPTION_MAX_W, max_lines: int = 2) -> list[list[CapWord]] | None:
    """Split words over at most 2 lines that each fit; None when they do not fit. Prefers one line, then the most even split."""
    if _width(words, measure) <= max_width:
        return [words]
    if max_lines >= 2 and len(words) >= 2:
        best = None
        for i in range(1, len(words)):
            a, b = words[:i], words[i:]
            w = max(_width(a, measure), _width(b, measure))
            if w <= max_width and (best is None or w < best[0]):
                best = (w, [a, b])
        if best:
            return best[1]
    return None


def group_words(words: list[CapWord], measure: Measure = rough_measure, *, max_words: int = 4,
                max_width: float = CAPTION_MAX_W) -> list[list[CapWord]]:
    """Short phrase groups. A group ends at sentence punctuation, at a comma once it has 2 words, at max_words,
    or when the next word would not fit; a lone word that is not a sentence end is merged into its neighbour if it fits."""
    groups: list[list[CapWord]] = []
    cur: list[CapWord] = []
    for w in words:
        if cur and (len(cur) >= max_words or layout(cur + [w], measure, max_width) is None):
            groups.append(cur)
            cur = []
        cur.append(w)
        t = w.text.rstrip("\"')”")
        if t.endswith((".", "?", "!")) or (t.endswith((",", ";", ":", "—")) and len(cur) >= 2):
            groups.append(cur)
            cur = []
    if cur:
        groups.append(cur)
    merged: list[list[CapWord]] = []
    for g in groups:
        lone = len(g) == 1 and not g[0].text.rstrip("\"')”").endswith((".", "?", "!"))
        if lone and merged and len(merged[-1]) < max_words and layout(merged[-1] + g, measure, max_width):
            merged[-1] = merged[-1] + g
        else:
            merged.append(g)
    return merged


def _ts(t: float) -> str:
    t = max(0.0, t)
    cs = int(round(t * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _esc(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")")


def caption_dialogues(words: list[CapWord], measure: Measure, *, seg_start: float = 0.0, seg_end: float | None = None,
                      max_width: float = CAPTION_MAX_W, center_y: float = CAPTION_CENTER_Y,
                      avoid: list[tuple[float, float, Box]] | tuple = ()) -> list[Dialogue]:
    """One Dialogue per (group, spoken word), times relative to the segment start. Words outside the segment are dropped.
    `avoid` = [(start, end, box)] in the same (absolute) time as the words: product pictures on screen. A caption group
    shown while one is up moves to CUTAWAY_CAPTION_Y; if it would still touch the picture there, it is not shown."""
    seg_end = max(w.end for w in words) if seg_end is None and words else seg_end
    inside = [CapWord(w.text, w.start - seg_start, w.end - seg_start) for w in words if seg_start - 1e-6 <= w.start < (seg_end or 0) - 1e-6]
    limit = (seg_end or 0) - seg_start
    groups = group_words(inside, measure, max_width=max_width)
    out: list[Dialogue] = []
    prev_end = 0.0
    for gi, g in enumerate(groups):
        lines = layout(g, measure, max_width) or [g]
        widths = [_width(line, measure) for line in lines]
        nxt = groups[gi + 1][0].start if gi + 1 < len(groups) else limit
        g_start = max(prev_end, g[0].start - 0.03)
        g_end = min(limit, nxt if nxt - g[-1].end < 0.4 else g[-1].end + 0.30)
        prev_end = g_end
        cy = center_y
        box = caption_box(widths, LINE_HEIGHT, cy)
        on_screen = [b for (a0, a1, b) in avoid if a0 < g_end + seg_start and g_start + seg_start < a1]
        if any(box.overlaps(b) for b in on_screen):
            cy = CUTAWAY_CAPTION_Y
            box = caption_box(widths, LINE_HEIGHT, cy)
            if any(box.overlaps(b) for b in on_screen) or not box.inside(SAFE_BOX):
                continue                                   # hidden for this beat rather than drawn over the product
        for wi, active in enumerate(g):
            a = g_start if wi == 0 else active.start
            b = g_end if wi == len(g) - 1 else g[wi + 1].start
            if b - a < 0.02:
                continue
            parts = []
            for line in lines:
                parts.append(" ".join(
                    (f"{{\\c{HIGHLIGHT}\\fscx{int(EMPHASIS * 100)}\\fscy{int(EMPHASIS * 100)}}}{_esc(w.text)}{{\\r}}" if w is active else _esc(w.text))
                    for w in line))
            text = f"{{\\an5\\pos({W // 2},{int(cy)})}}" + "\\N".join(parts)
            out.append(Dialogue(a, b, text, "caption", box))
    return out


def label_dialogue(duration: float, position: str, measure: Measure, text: str = LABEL_TEXT) -> Dialogue:
    x, y, an = LABEL_ANCHORS.get(position, LABEL_ANCHORS["top-left"])
    pad = 14
    w = measure(text, LABEL_SIZE) + 2 * pad
    x0 = {7: x, 8: x - w / 2, 9: x - w}[an]
    box = Box(x0, y, x0 + w, y + LABEL_SIZE * 1.22 + 2 * pad)
    return Dialogue(0.0, duration, f"{{\\an{an}\\pos({x},{y})}}{_esc(text)}", "label", box)


def notice_dialogues(duration: float, notices: list[dict] | tuple, measure: Measure) -> list[Dialogue]:
    """Permanent small notices for the whole segment: [{"kind": "spec_label"|"disclaimer", "text": str}]. Each is drawn
    in a dark box like the AI label, at its fixed anchor (safe.NOTICE_ANCHORS). Kinds other than those are ignored."""
    out = []
    for n in notices or ():
        kind, text = str(n.get("kind", "")), str(n.get("text", "")).strip()
        if kind not in NOTICE_ANCHORS or not text:
            continue
        x, y, an = NOTICE_ANCHORS[kind]
        w = measure(text, NOTICE_SIZE) + 2 * NOTICE_PAD
        h = NOTICE_SIZE * 1.22 + 2 * NOTICE_PAD
        x0 = {7: x, 8: x - w / 2, 2: x - w / 2}[an]
        y0 = y - h if an == 2 else y
        out.append(Dialogue(0.0, duration, f"{{\\an{an}\\pos({x},{y})}}{_esc(text)}", kind, Box(x0, y0, x0 + w, y0 + h)))
    return out


def build_ass(dialogues: list[Dialogue], family: str = "DejaVu Sans") -> str:
    header = (
        "[Script Info]\nScriptType: v4.00+\n"
        f"PlayResX: {W}\nPlayResY: {H}\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, "
        "Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Cap,{family},{CAP_SIZE},&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,7,2,5,0,0,0,1\n"
        f"Style: Label,{family},{LABEL_SIZE},&H00FFFFFF,&H00FFFFFF,&H99000000,&H00000000,-1,0,0,0,100,100,0,0,3,14,0,7,0,0,0,1\n"
        f"Style: Notice,{family},{NOTICE_SIZE},&H00FFFFFF,&H00FFFFFF,&H99000000,&H00000000,-1,0,0,0,100,100,0,0,3,{NOTICE_PAD},0,7,0,0,0,1\n\n"
        "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n")
    style = {"label": "Label", "caption": "Cap"}
    lines = [f"Dialogue: {1 if d.kind == 'caption' else 2},{_ts(d.start)},{_ts(d.end)},{style.get(d.kind, 'Notice')},,0,0,0,,{d.text}"
             for d in dialogues]
    return header + "\n".join(lines) + "\n"


def all_inside_safe(dialogues: list[Dialogue], safe: tuple[float, float, float, float] = SAFE_BOX) -> bool:
    return all(d.box.inside(safe) for d in dialogues)


def captions_clear_of_label(dialogues: list[Dialogue]) -> bool:
    labels = [d.box for d in dialogues if d.kind == "label"]
    return not any(c.box.overlaps(lb) for c in dialogues if c.kind == "caption" for lb in labels)
