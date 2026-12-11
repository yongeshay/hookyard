"""Timeline maths for the cutter. Pure functions, no ffmpeg.

Two clocks: "source" time is the voice file as recorded; "out" time is the finished video after dead air is trimmed.
`kept` is the list of source intervals that survive. Everything the renderer needs follows from kept + the beat boundaries.
"""
from __future__ import annotations

from dataclasses import dataclass

FPS = 30
ZOOMS = (1.0, 1.10, 1.04, 1.14)   # punch-in per beat, cycling: every beat boundary is a visible cut on one presenter shot


@dataclass(frozen=True)
class Word:
    text: str
    start: float
    end: float


@dataclass(frozen=True)
class Beat:
    kind: str       # hook | situation | point | cta
    line: str
    shot: str
    start: float    # first spoken word start
    end: float      # last spoken word end


@dataclass(frozen=True)
class Piece:
    """One continuous run of presenter footage: source seconds [src_a, src_b) shown for the same length on screen."""
    src_a: float
    src_b: float
    beat: int
    zoom: float

    @property
    def dur(self) -> float:
        return self.src_b - self.src_a


def snap(t: float, fps: int = FPS) -> float:
    """Round a time to the frame grid."""
    return round(t * fps) / fps


def trim_silences(silences: list[tuple[float, float]], total: float, *, max_gap: float = 0.35, keep_gap: float = 0.20,
                  lead: float = 0.08, tail: float = 0.25) -> list[tuple[float, float]]:
    """Source intervals to keep. A silence longer than `max_gap` shrinks to `keep_gap` (cut from its middle, so both
    neighbours keep a natural breath); leading dead air shrinks to `lead` and trailing dead air to `tail`."""
    cuts: list[tuple[float, float]] = []
    start, end = 0.0, total
    for a, b in sorted(silences):
        a, b = max(0.0, a), min(total, b)
        if b <= a:
            continue
        if a <= 0.05:                       # leading silence
            start = max(0.0, b - lead)
        elif b >= total - 0.05:             # trailing silence
            end = min(total, a + tail)
        elif b - a > max_gap:
            cuts.append((a + keep_gap / 2, b - keep_gap / 2))
    kept, cur = [], start
    for a, b in cuts:
        if a > cur and a < end:
            kept.append((cur, a))
        cur = max(cur, b)
    if end > cur:
        kept.append((cur, end))
    kept = [(snap(a), snap(b)) for a, b in kept]       # every cut on the frame grid, so pieces are whole frames
    return [(a, b) for a, b in kept if b - a > 1e-6]


def out_duration(kept: list[tuple[float, float]]) -> float:
    return sum(b - a for a, b in kept)


def to_out(t: float, kept: list[tuple[float, float]]) -> float:
    """Source time -> out time. A time inside a removed region maps to the seam where it was removed."""
    acc = 0.0
    for a, b in kept:
        if t < a:
            return acc
        if t <= b:
            return acc + (t - a)
        acc += b - a
    return acc


def to_src(t_out: float, kept: list[tuple[float, float]]) -> float:
    acc = 0.0
    for a, b in kept:
        if t_out <= acc + (b - a) + 1e-9:
            return a + max(0.0, t_out - acc)
        acc += b - a
    return kept[-1][1] if kept else 0.0


def assign_beats(shots: list[dict], words: list[Word]) -> list[Beat]:
    """Give every beat its words, in order. `words` are script words with times (see whisper.align_to_script):
    beat i takes as many words as its spoken line has."""
    beats, i = [], 0
    for s in shots:
        n = len(str(s["line"]).split())
        chunk = words[i:i + n]
        i += n
        if not chunk:
            raise ValueError(f"no words left for beat {s.get('beat')!r}: script and words disagree")
        beats.append(Beat(str(s["beat"]), str(s["line"]), str(s.get("shot", "")), chunk[0].start, chunk[-1].end))
    return beats


PAUSE_SEARCH_S = 0.6     # a measured pause this close to the word-time midpoint wins over the midpoint


def beat_cuts_out(beats: list[Beat], kept: list[tuple[float, float]], total_out: float,
                  silences: list[tuple[float, float]] | None = None) -> list[float]:
    """Out-time cut points between beats: the middle of the pause between two beats, snapped to the frame grid.
    Word times from speech recognition can be off by a word, so when `silences` (source-time pauses measured in the
    audio) are given, the cut goes to the middle of the measured pause nearest the word-time midpoint (within
    PAUSE_SEARCH_S). Returns len(beats)+1 boundaries starting at 0 and ending at total_out."""
    pauses = [((to_out(a, kept) + to_out(b, kept)) / 2) for a, b in (silences or []) if to_out(b, kept) - to_out(a, kept) >= 0.05]
    cuts = [0.0]
    for prev, nxt in zip(beats, beats[1:]):
        mid = (to_out(prev.end, kept) + to_out(nxt.start, kept)) / 2
        near = [p for p in pauses if abs(p - mid) <= PAUSE_SEARCH_S]
        if near:
            mid = min(near, key=lambda p: abs(p - mid))
        cuts.append(min(max(snap(mid), cuts[-1] + 1 / FPS), total_out))
    cuts.append(total_out)
    return cuts


def make_pieces(kept: list[tuple[float, float]], cuts: list[float], lo: float = 0.0, hi: float | None = None) -> list[Piece]:
    """Presenter pieces covering out-time [lo, hi): split at every trimmed seam and every beat boundary, zoom by beat."""
    hi = cuts[-1] if hi is None else hi
    pieces, acc = [], 0.0
    for a, b in kept:
        seg_lo, seg_hi = acc, acc + (b - a)
        acc = seg_hi
        bounds = sorted({seg_lo, seg_hi, *[c for c in cuts if seg_lo < c < seg_hi]})
        for x, y in zip(bounds, bounds[1:]):
            x2, y2 = max(x, lo), min(y, hi)
            if y2 - x2 < 1e-6:
                continue
            beat = max(i for i, c in enumerate(cuts[:-1]) if c <= x + 1e-9)
            pieces.append(Piece(a + (x2 - seg_lo), a + (y2 - seg_lo), beat, ZOOMS[beat % len(ZOOMS)]))
    return pieces


@dataclass(frozen=True)
class OutBeat:
    """A beat placed on the finished timeline (out time, snapped to frames)."""
    index: int
    kind: str
    shot: str
    start: float
    end: float
    line: str = ""                  # the spoken words of the beat (the B-roll picker matches on them too)


def out_beats(beats: list[Beat], cuts: list[float]) -> list[OutBeat]:
    return [OutBeat(i, b.kind, b.shot, cuts[i], cuts[i + 1], b.line) for i, b in enumerate(beats)]
