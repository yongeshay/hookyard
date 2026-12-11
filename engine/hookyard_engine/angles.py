"""The named hook angles. Every hook is written for exactly one of these (plus `review` for quoted real reviews)."""

ANGLES: dict[str, str] = {
    "price": "value and cost: what it costs, what you get for the money, cheaper than the usual route",
    "problem": "name a specific everyday problem the audience has, then point at the fix",
    "curiosity": "an open loop or surprising fact that makes the viewer want the next sentence",
    "how-to": "a quick practical tip or step list the viewer can use right away",
    "comparison": "this versus the usual way of doing it, without naming or attacking any competitor",
    "myth": "bust a common misconception about the category",
    "routine": "slot the product into a daily or weekly routine the audience already has",
}
REVIEW_ANGLE = "review"
ALL_ANGLES = list(ANGLES) + [REVIEW_ANGLE]


def split_counts(n: int, angles: list[str] | None = None) -> dict[str, int]:
    """Spread n hooks over the angles as evenly as possible (earlier angles take the remainder)."""
    angles = list(angles or ANGLES)
    base, extra = divmod(n, len(angles))
    return {a: base + (1 if i < extra else 0) for i, a in enumerate(angles)}


# Angles a brand's tone rules rule out (brand_kits.extra.banned_categories): no price angle without prices, no
# comparison angle without comparisons, no "problem" angle when the problem would be the viewer's own face.
ANGLE_BLOCKED_BY = {"price": "price", "comparison": "comparison or superlative", "problem": "shaming"}


def angles_for(brief: dict | None) -> list[str]:
    banned = set((brief or {}).get("banned_categories") or [])
    return [a for a in ANGLES if ANGLE_BLOCKED_BY.get(a) not in banned]
