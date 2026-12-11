"""Presenter footage in pieces: split one voice track into chunks on beat boundaries, render each chunk, join them back.

Why: a lip-sync model works on a still portrait with an idle motion that restarts with every call, and a CPU container
takes ~94 s per second of footage, so one long call is slow to retry and runs into the per-call timeout. Chunks are cut in
the pause between beats (where the edit puts a visible cut and a new punch-in anyway), and every chunk boundary sits on
the 25 fps frame grid of the presenter clips, so the joined video stays frame-exact against the full voice track.
Needs ffmpeg; the WAV handling is stdlib only.
"""
from __future__ import annotations

import io
import wave
from dataclasses import dataclass
from pathlib import Path

from . import align
from .ffmpeg import MediaError, ffmpeg, probe
from .timeline import Word

CLIP_FPS = 25            # presenter clips from the Modal engines (gpu/hk_media.py FPS)
MAX_CHUNK_S = 8.0        # keeps one CPU call well under the 900 s per-call cap (8 s x 94 + cold start)
MIN_CHUNK_S = 1.2
PAD_SAMPLES = 12         # so int(duration * fps) gives exactly the intended frame count


@dataclass(frozen=True)
class Chunk:
    index: int
    start: float          # seconds in the full voice track (frame grid)
    end: float
    beats: tuple[str, ...]


def snap(t: float, fps: int = CLIP_FPS) -> float:
    return round(round(t * fps) / fps, 6)


def beat_word_ranges(shots: list[dict], words: list[dict]) -> list[tuple[str, float, float]]:
    """[(beat, first word start, last word end)] for each shot line, from voice word timings (Kokoro) aligned to the
    script words. Timings missing for a word are filled by the aligner."""
    heard = [Word(str(w["word"]), float(w["start"]), float(w["end"])) for w in words
             if w.get("start") is not None and w.get("end") is not None]
    lines = [str(s.get("line", "")).split() for s in shots]
    script_words = [w for ln in lines for w in ln]
    if not heard or not script_words:
        return []
    aligned = align.align_to_script(script_words, heard)
    out, i = [], 0
    for s, ln in zip(shots, lines):
        if not ln:
            continue
        seg = aligned[i:i + len(ln)]
        i += len(ln)
        out.append((str(s.get("beat", "")), seg[0].start, seg[-1].end))
    return out


def plan_chunks(shots: list[dict], words: list[dict], total_s: float, silences: list[tuple[float, float]] | None = None,
                max_chunk_s: float = MAX_CHUNK_S) -> list[Chunk]:
    """Group consecutive beats into chunks of at most `max_chunk_s` (a single beat longer than that is split at its
    longest inner pause). Boundaries go in the middle of the pause between beats (the middle of a detected silence when
    one lies there), snapped to the frame grid. The first chunk is always the hook beat on its own."""
    ranges = beat_word_ranges(shots, words)
    if not ranges:
        return _even_chunks(total_s, max_chunk_s)
    silences = silences or []

    def cut_between(a_end: float, b_start: float) -> float:
        inside = [(s, e) for s, e in silences if s < b_start and e > a_end]
        if inside:
            s, e = max(inside, key=lambda x: min(x[1], b_start) - max(x[0], a_end))
            return snap((max(s, a_end) + min(e, b_start)) / 2)
        return snap((a_end + b_start) / 2)

    cuts = [cut_between(ranges[k][2], ranges[k + 1][1]) for k in range(len(ranges) - 1)]
    edges = [0.0] + cuts + [snap(total_s) if snap(total_s) <= total_s else snap(total_s) - 1 / CLIP_FPS]
    beats = [(ranges[k][0], edges[k], edges[k + 1]) for k in range(len(ranges))]
    chunks: list[list] = [[beats[0]]]                      # the hook alone (it is also the base video's hook segment)
    for b in beats[1:]:
        cur = chunks[-1]
        if len(chunks) > 1 and b[2] - cur[0][1] <= max_chunk_s:
            cur.append(b)
        else:
            chunks.append([b])
    out = []
    for c in chunks:
        start, end, names = c[0][1], c[-1][2], tuple(x[0] for x in c)
        if end - start <= max_chunk_s:
            out.append((start, end, names))
            continue
        n = int((end - start) // max_chunk_s) + 1     # an over-long beat: split evenly, preferring silences
        step = (end - start) / n
        pts = [start]
        for k in range(1, n):
            target = start + k * step
            near = [((s + e) / 2) for s, e in silences if start + MIN_CHUNK_S < (s + e) / 2 < end - MIN_CHUNK_S]
            pts.append(snap(min(near, key=lambda m: abs(m - target)) if near and min(abs(m - target) for m in near) < step / 3 else target))
        pts.append(end)
        out += [(pts[k], pts[k + 1], names) for k in range(n)]
    return [Chunk(i, round(a, 6), round(b, 6), names) for i, (a, b, names) in enumerate(out)]


def _even_chunks(total_s: float, max_chunk_s: float) -> list[Chunk]:
    n = max(1, int(total_s // max_chunk_s) + 1)
    pts = [snap(total_s * k / n) for k in range(n)] + [total_s]
    return [Chunk(i, pts[i], pts[i + 1], ()) for i in range(n)]


def wav_info(data: bytes) -> tuple[int, int, int, int]:
    """(channels, sample width, rate, frames) of a PCM WAV."""
    with wave.open(io.BytesIO(data)) as w:
        return w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()


def slice_wav(data: bytes, start_s: float, end_s: float, pad: int = PAD_SAMPLES) -> bytes:
    """Exact sample slice of a PCM WAV (plus `pad` samples, never past the end)."""
    with wave.open(io.BytesIO(data)) as w:
        ch, sw, rate, n = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
        a = int(round(start_s * rate))
        b = min(n, int(round(end_s * rate)) + pad)
        w.setpos(a)
        frames = w.readframes(max(0, b - a))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as o:
        o.setnchannels(ch)
        o.setsampwidth(sw)
        o.setframerate(rate)
        o.writeframes(frames)
    return buf.getvalue()


def join_clips(clips: list[str | Path], voice_wav: str | Path, out: str | Path, *, fps: int = CLIP_FPS,
               comment: str = "") -> float:
    """Concatenate presenter clips (video only, normalised to the first clip's size and `fps`) and lay the full voice
    track under them. Returns the joined video duration in seconds."""
    if not clips:
        raise MediaError("no clips to join")
    p0 = probe(clips[0])
    if not p0.ok or not p0.width:
        raise MediaError(f"first clip unreadable: {p0.error}")
    w, h = p0.width, p0.height
    args: list[str] = []
    for c in clips:
        args += ["-i", str(c)]
    args += ["-i", str(voice_wav)]
    n = len(clips)
    chains = [f"[{i}:v]fps={fps},scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1,setpts=PTS-STARTPTS[c{i}]"
              for i in range(n)]
    graph = ";".join(chains) + ";" + "".join(f"[c{i}]" for i in range(n)) + f"concat=n={n}:v=1:a=0[v]"
    meta = ["-metadata", f"comment={comment}"] if comment else []
    ffmpeg(*args, "-filter_complex", graph, "-map", "[v]", "-map", f"{n}:a:0", "-c:v", "libx264", "-preset", "veryfast",
           "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(fps), "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart",
           *meta, str(out))
    return probe(out).duration_s
