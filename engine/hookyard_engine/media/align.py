"""Match recognised words to the known script text, and measure word error rate. Pure.

Whisper hears the audio; the script says what should be there. Captions show the script's own spelling and punctuation,
with the times whisper heard, so a misheard word never reaches the screen. Words whisper missed get interpolated times.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher

from .timeline import Word

_SPELL = {"0": "zero", "1": "one", "2": "two", "3": "three", "4": "four", "5": "five", "6": "six", "7": "seven", "8": "eight",
          "9": "nine", "10": "ten", "12": "twelve", "20": "twenty", "24": "twenty four", "30": "thirty", "48": "forty eight"}


def norm_tokens(text: str) -> list[str]:
    """Lower-case words without punctuation; digits spelled for the few numbers we use; hyphens split."""
    text = re.sub(r"(?<=\d),(?=\d)", "", text.lower().replace("-", " ").replace("’", "'"))
    out: list[str] = []
    for tok in re.findall(r"[a-z0-9']+", text):
        out.extend(_SPELL.get(tok, tok).split())
    return out


def wer(reference: list[str], hypothesis: list[str]) -> float:
    """Word error rate = (substitutions + deletions + insertions) / reference words."""
    n, m = len(reference), len(hypothesis)
    if n == 0:
        return 0.0 if m == 0 else 1.0
    prev = list(range(m + 1))
    for i in range(1, n + 1):
        cur = [i] + [0] * m
        for j in range(1, m + 1):
            cur[j] = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (reference[i - 1] != hypothesis[j - 1]))
        prev = cur
    return prev[m] / n


def align_to_script(script_words: list[str], heard: list[Word]) -> list[Word]:
    """One Word per script word (script spelling), with times from the recognised words.

    equal runs copy times; unequal runs spread the heard span evenly over the script words; script words nobody heard get
    times interpolated between their neighbours. Raises ValueError when nothing matched at all (the audio is not this script).
    """
    ref = [" ".join(norm_tokens(w)) or w.lower() for w in script_words]
    hyp = [" ".join(norm_tokens(h.text)) or h.text.lower() for h in heard]
    times: list[tuple[float, float] | None] = [None] * len(script_words)
    matched = 0
    for tag, i1, i2, j1, j2 in SequenceMatcher(a=ref, b=hyp, autojunk=False).get_opcodes():
        if tag == "equal":
            for k in range(i2 - i1):
                times[i1 + k] = (heard[j1 + k].start, heard[j1 + k].end)
            matched += i2 - i1
        elif tag == "replace":
            lo, hi = heard[j1].start, heard[j2 - 1].end
            n = i2 - i1
            for k in range(n):
                times[i1 + k] = (lo + (hi - lo) * k / n, lo + (hi - lo) * (k + 1) / n)
    if matched == 0:
        raise ValueError("none of the script words were recognised in the audio")
    # fill gaps by interpolation between the nearest timed neighbours
    for i, t in enumerate(times):
        if t is not None:
            continue
        a = next((k for k in range(i - 1, -1, -1) if times[k] is not None), None)
        b = next((k for k in range(i + 1, len(times)) if times[k] is not None), None)
        left = times[a][1] if a is not None else (times[b][0] if b is not None else 0.0)
        right = times[b][0] if b is not None else left + 0.3 * (i - (a or 0))
        span_lo = a + 1 if a is not None else 0
        span_hi = b if b is not None else len(times)
        n = span_hi - span_lo
        k = i - span_lo
        step = max(0.0, right - left) / max(n, 1)
        times[i] = (left + step * k, left + step * (k + 1))
    return [Word(w, t[0], max(t[1], t[0] + 0.05)) for w, t in zip(script_words, times)]


def _close(a: str, b: str) -> bool:
    """Same word, or a near spelling of it (the recogniser says "lunchime", the caption says "lunchtime")."""
    return a == b or SequenceMatcher(a=a, b=b).ratio() >= 0.7


def coverage(heard: list[Word], shown: list[Word], tol: float = 0.7) -> tuple[float, int, int]:
    """Share of spoken words (as heard in the finished audio) that a caption shows at about the same time.
    A caption counts when it is the same word or a near spelling of it, within `tol` seconds. Each caption word
    matches at most one spoken word. Returns (share, words matched, words heard)."""
    spoken = [(h, t) for h in heard for t in norm_tokens(h.text)]
    if not spoken:
        return 1.0, 0, 0
    pool = [(w.start, t) for w in shown for t in norm_tokens(w.text)]
    used = [False] * len(pool)
    hit = 0
    for h, tok in spoken:
        best, best_d = None, tol
        for i, (ts, tt) in enumerate(pool):
            d = abs(ts - h.start)
            if not used[i] and _close(tt, tok) and d <= best_d:
                best, best_d = i, d
        if best is not None:
            used[best] = True
            hit += 1
    return hit / len(spoken), hit, len(spoken)
