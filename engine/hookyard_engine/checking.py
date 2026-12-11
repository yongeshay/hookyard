"""Two-stage claims check with one rewrite attempt.

Stage 1: the regex gate (claims.check_claims). Stage 2: an LLM review of what survived, for things regex
cannot see (implied testimonials, implied health or results claims, claims not on the allowed list).
A rejected item gets exactly one rewrite; if the rewrite fails either stage it is dropped and every
reason is kept. If the reviewer does not answer for an item (no verdict, or the reviewer is down), the item is not
approved: it is marked `unreviewed` and waits for the owner (a `claims_review` approval) instead of being approved.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Callable

from .claims import Review, check_claims

# Openers that read as filler. The hook prompt bans them and the hook cleaner drops any hook that starts with one.
FILLER_OPENERS = (
    "are you tired", "tired of", "are you struggling", "are you looking", "looking for", "struggling with",
    "did you know", "stop scrolling", "wait for it", "imagine ", "let's face it", "lets face it", "ever wondered",
    "ever wonder", "have you ever", "in today's", "here's why", "heres why", "meet the", "introducing",
    "what if i told you", "you won't believe", "you wont believe", "this is your sign", "say goodbye to",
    "hey guys", "hey everyone", "hi guys", "pov:", "attention ", "listen up",
)


def filler_opener(text: str) -> str | None:
    t = text.strip().lstrip("\u201c\"'").lower().replace("\u2019", "'")
    return next((o.strip() for o in FILLER_OPENERS if t.startswith(o)), None)


STAGE2_MISSING = "llm review: no verdict returned for this item"
STAGE2_UNAVAILABLE = "llm review: the reviewer was unavailable"


@dataclass
class Item:
    key: int
    text: str                       # what is checked (for a script: hook + body + cta)
    kind: str = "hook"              # hook | script
    angle: str = ""
    claims: list[str] = field(default_factory=list)
    verified_quote: bool = False    # a quote hook built from a supplied review
    rewritable: bool = True
    extra: dict = field(default_factory=dict)
    # What the LLM reviewer sees when it must differ from `text`: the same words without the honest on-screen label
    # of a demo review. `review` holds {"quote", "author", "source"} so quote and attribution are judged separately.
    review_text: str | None = None
    review: dict | None = None
    on_screen: list[str] = field(default_factory=list)   # shot notes (what is shown), reviewed with the text


@dataclass
class Outcome:
    ok: bool
    reasons: list[str]
    stages: dict                    # {"regex": {"ok", "reasons"}, "llm": {"ok", "reasons"} | None}
    unreviewed: bool = False        # passed the deterministic gate, but the reviewer gave no verdict (fail closed)


def _review_payload(it: Item) -> dict:
    d = {"id": it.key, "kind": it.kind, "text": it.review_text or it.text, "verified_review_quote": it.verified_quote}
    if it.review:
        d["review"] = dict(it.review)
    if it.on_screen:
        d["on_screen"] = list(it.on_screen)
    return d


def check_items(brain, items: list[Item], brief: dict, allowed: list[str], reviews: list[Review],
                extra_check: Callable[[Item], list[str]] | None = None) -> dict[int, Outcome]:
    out: dict[int, Outcome] = {}
    survivors: list[Item] = []
    for it in items:
        banned = (brief or {}).get("banned_categories") or []
        res = check_claims(it.text, allowed, it.claims, reviews, banned)
        for shot in it.on_screen if banned else []:          # what is shown is held to the tone rules too
            res.reasons += [f"on screen: {r}" for r in check_claims(shot, allowed, [], reviews, banned).reasons
                            if r.startswith("brand tone rule")]
        res.ok = not res.reasons
        reasons = [f"regex: {r}" for r in res.reasons]
        if extra_check:
            reasons += [f"shape: {r}" for r in extra_check(it)]
        out[it.key] = Outcome(not reasons, reasons, {"regex": {"ok": not reasons, "reasons": reasons}, "llm": None})
        if not reasons:
            survivors.append(it)
    if survivors:
        try:
            verdicts = brain.review_claims([_review_payload(it) for it in survivors], brief, allowed) or {}
            down = None
        except Exception as exc:  # noqa: BLE001 - an absent reviewer approves nothing (fail closed), and says why
            verdicts, down = {}, f"{STAGE2_UNAVAILABLE} ({type(exc).__name__})"
        for it in survivors:
            v = verdicts.get(it.key)
            if v is None:
                ok, why = False, [down or STAGE2_MISSING]
                o = out[it.key]
                o.stages["llm"] = {"ok": False, "reasons": why, "answered": False}
                o.ok, o.reasons, o.unreviewed = False, why, True
                continue
            else:
                ok, why = bool(v.get("ok")), [f"llm: {r}" for r in v.get("reasons", [])]
                if not ok and not why:
                    why = ["llm: rejected without a reason"]
            o = out[it.key]
            o.stages["llm"] = {"ok": ok, "reasons": why}
            o.ok, o.reasons = ok, why
    return out


def check_with_one_rewrite(brain, items: list[Item], brief: dict, allowed: list[str], reviews: list[Review],
                           rewrite: Callable[[list[tuple[Item, Outcome]]], dict[int, Item]],
                           extra_check: Callable[[Item], list[str]] | None = None
                           ) -> tuple[dict[int, Outcome], dict[int, tuple[Item, Outcome, Outcome | None]]]:
    """Returns (first-attempt outcomes, final) where final[key] = (item as finally judged, outcome, first outcome
    if a rewrite was attempted else None). `rewrite` turns failed (item, outcome) pairs into replacement Items;
    keys it leaves out count as a failed rewrite."""
    first = check_items(brain, items, brief, allowed, reviews, extra_check)
    final: dict[int, tuple[Item, Outcome, Outcome | None]] = {it.key: (it, first[it.key], None) for it in items}
    # a line that only lacks a reviewer verdict is not rewritten (nothing is wrong with it that a rewrite could fix)
    failed = [(it, first[it.key]) for it in items if not first[it.key].ok and it.rewritable and not first[it.key].unreviewed]
    if failed:
        rewrites = rewrite(failed)
        candidates = [rewrites[it.key] for it, _ in failed
                      if it.key in rewrites and rewrites[it.key].text.strip() != it.text.strip()]
        second = check_items(brain, candidates, brief, allowed, reviews, extra_check) if candidates else {}
        for it, o1 in failed:
            new = rewrites.get(it.key)
            earlier = [f"first attempt: {r}" for r in o1.reasons]
            if new is None:
                final[it.key] = (it, replace(o1, reasons=earlier + ["rewrite: none returned"]), o1)
            elif it.key not in second:
                final[it.key] = (new, replace(o1, reasons=earlier + ["rewrite: unchanged"]), o1)
            else:
                o2 = second[it.key]
                reasons = o2.reasons if o2.ok else earlier + [f"rewrite: {r}" for r in o2.reasons]
                final[it.key] = (new, Outcome(o2.ok, reasons, o2.stages, o2.unreviewed), o1)
    return first, final
