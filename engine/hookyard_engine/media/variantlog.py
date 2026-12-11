"""Variant bookkeeping: letters A to T, which hooks are done, which failed, what to redo. Pure.

A variant is identified by (video, hook). Its letter is stable: once a hook has a letter it keeps it, so a re-run after a
failure never renames finished variants. State per variant is "done" or "failed"; only hooks without a "done" row are made.
"""
from __future__ import annotations

from dataclasses import dataclass

LETTERS = "ABCDEFGHIJKLMNOPQRST"
MAX_VARIANTS = len(LETTERS)


def label(letter: str) -> str:
    return f"Hook {letter}"


@dataclass(frozen=True)
class Plan:
    hook_id: int
    letter: str
    redo: bool        # True when an earlier attempt failed


def plan(hook_ids: list[int], existing: list[dict]) -> tuple[list[Plan], list[int]]:
    """hook_ids: candidate hooks in priority order. existing: [{hook_id, letter, state}] already stored.
    Returns (hooks to make now with their letters, hook ids dropped because all 20 letters are in use)."""
    by_hook = {e["hook_id"]: e for e in existing}
    taken = {e["letter"] for e in existing}
    free = [ch for ch in LETTERS if ch not in taken]
    todo, dropped = [], []
    for hid in hook_ids:
        e = by_hook.get(hid)
        if e and e["state"] == "done":
            continue
        if e:
            todo.append(Plan(hid, e["letter"], True))
        elif free:
            todo.append(Plan(hid, free.pop(0), False))
        else:
            dropped.append(hid)
    return todo, dropped


def summary(existing: list[dict]) -> dict:
    done = [e for e in existing if e["state"] == "done"]
    failed = [e for e in existing if e["state"] == "failed"]
    return {"done": len(done), "failed": len(failed), "letters_done": sorted(e["letter"] for e in done),
            "letters_failed": sorted(e["letter"] for e in failed)}
