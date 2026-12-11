"""Platform safe areas, label positions and the caption box. Pure.

All numbers are pixels on the 1080x1920 canvas. The top 12% and bottom 20% belong to the platform's own interface.
"""
from __future__ import annotations

from dataclasses import dataclass

W, H = 1080, 1920
SAFE_TOP = 0.12
SAFE_BOTTOM = 0.20
SIDE = 0.08               # keeps text off the edges; the right rail of each app is mostly lower down, so we also cap width

SAFE_BOX = (round(W * SIDE), round(H * SAFE_TOP), round(W * (1 - SIDE)), round(H * (1 - SAFE_BOTTOM)))   # x0, y0, x1, y1
CAPTION_CENTER_Y = 1180   # about 61% down: clear of the label above and the post caption below
CAPTION_MAX_W = 864
LABEL_TEXT = "AI-generated presenter"

# Where the AI label sits, per platform. All stay inside SAFE_BOX (just under the top interface strip).
LABEL_POSITIONS = {"tiktok": "top-left", "reels": "top-left", "shorts": "top-left"}
LABEL_ANCHORS = {"top-left": (SAFE_BOX[0], SAFE_BOX[1] + 16, 7), "top-center": (W // 2, SAFE_BOX[1] + 16, 8),
                 "top-right": (SAFE_BOX[2], SAFE_BOX[1] + 16, 9)}   # x, y, ASS alignment (7 top-left, 8 top-centre, 9 top-right)

# Spec-test notices (a private test with a real third-party brand): a second permanent label under the AI label and the
# brand kit's required disclaimer for the whole video, both small, inside the safe area and clear of the captions band
# (captions are centred at CAPTION_CENTER_Y, at most two lines: about y 1087 to 1273; a typographic card stops at y 1010).
NOTICE_SIZE = 30
NOTICE_PAD = 10
NOTICE_ANCHORS = {"spec_label": (SAFE_BOX[0], SAFE_BOX[1] + 16 + 74 + 10, 7),      # under the AI label, left-aligned
                  "disclaimer": (W // 2, SAFE_BOX[3] - NOTICE_PAD - 8, 2)}                          # bottom of the safe area, centred
NOTICE_KINDS = tuple(NOTICE_ANCHORS)

# Presenter plug-ins that are not AI avatars (real footage). Everything else counts as an AI presenter.
HUMAN_PRESENTER_PLUGINS = frozenset({"human", "upload"})


def label_position(platform: str | None = None, override: str | None = None) -> str:
    pos = override or LABEL_POSITIONS.get((platform or "").lower(), "top-left")
    return pos if pos in LABEL_ANCHORS else "top-left"


def ai_label_required(avatar_plugin: str) -> bool:
    """The label cannot be switched off while the presenter plug-in is an AI avatar."""
    return avatar_plugin.lower() not in HUMAN_PRESENTER_PLUGINS


def resolve_ai_label(requested: bool | None, avatar_plugin: str) -> bool:
    """True when the label must be burned. `requested=False` is honoured only for non-AI presenters."""
    return True if ai_label_required(avatar_plugin) else (True if requested is None else bool(requested))


@dataclass(frozen=True)
class Box:
    x0: float
    y0: float
    x1: float
    y1: float

    def inside(self, outer: tuple[float, float, float, float] = SAFE_BOX) -> bool:
        return self.x0 >= outer[0] and self.y0 >= outer[1] and self.x1 <= outer[2] and self.y1 <= outer[3]

    def overlaps(self, other: "Box") -> bool:
        return self.x0 < other.x1 and other.x0 < self.x1 and self.y0 < other.y1 and other.y0 < self.y1


def caption_box(widths: list[float], line_height: float, center_y: float = CAPTION_CENTER_Y) -> Box:
    """Box a centred block of caption lines occupies (widest line, all lines)."""
    w = max(widths) if widths else 0.0
    h = line_height * len(widths)
    return Box(W / 2 - w / 2, center_y - h / 2, W / 2 + w / 2, center_y + h / 2)
