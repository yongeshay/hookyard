#!/usr/bin/env python3
"""Objective checks for a voice read: duration, speaking rate, pitch (Praat via parselmouth), energy, pauses, and the word
error rate of whisper.cpp against the script. Needs numpy, parselmouth and ffmpeg; whisper.cpp for the word error rate
(HOOKYARD_WHISPER_CLI / HOOKYARD_WHISPER_MODEL, see ci/m4_install_tools.sh).

CAVEAT, stated in every report: the spread of F0 (pitch) is only a rough proxy for "not monotone". A voice can move its
pitch a lot and still sound unnatural, or move it little and sound engaged through timing and loudness. The numbers can
catch a flat voice, dropped words and mispronunciations; they cannot say which voice is better to listen to.

  python ci/voice_metrics.py --script script.txt a.mp3 b.mp3
"""
from __future__ import annotations

import argparse
import json
import math
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "engine"), str(ROOT)]

SR = 22050
HOP = 0.010
PITCH_FLOOR, PITCH_CEIL = 75.0, 450.0
BRAND_FORMS = {"lumavale", "lumaville", "lumavail", "lumaval", "lumavel", "loomavale", "loomaville", "luma", "vale"}   # sample brand: spellings of one word
CAVEAT = ("F0 variation is only a rough proxy for 'not monotone'. It can flag a flat voice, but a voice with large pitch "
          "movement can still sound unnatural, and a voice with less can still sound engaged through timing and loudness. "
          "Word error rate catches dropped or mispronounced words, not the quality of the delivery. Listening decides.")


def load_mono(path: str | Path, rate: int = SR):
    import numpy as np
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-f", "f32le", "-ac", "1", "-ar", str(rate), "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, dtype="<f4").astype("float64")


def frame_db(x, rate: int, win: float = 0.025):
    import numpy as np
    n, h = int(win * rate), int(HOP * rate)
    if len(x) < n:
        return np.array([-120.0])
    idx = np.arange(0, len(x) - n, h)
    c = np.cumsum(np.concatenate([[0.0], x * x]))
    ms = (c[idx + n] - c[idx]) / n
    return 10 * np.log10(np.maximum(ms, 1e-12))


def pauses_from(db, floor_below_peak: float = 35.0, min_len: float = 0.15):
    """(start_s, length_s) of silent runs of at least min_len, not counting the leading and trailing silence."""
    import numpy as np
    thr = float(np.percentile(db, 95)) - floor_below_peak
    quiet = db < thr
    runs, i, n = [], 0, len(quiet)
    while i < n:
        if quiet[i]:
            j = i
            while j < n and quiet[j]:
                j += 1
            runs.append((i * HOP, (j - i) * HOP, i == 0, j == n))
            i = j
        else:
            i += 1
    lead = next((l for s, l, a, b in runs if a), 0.0)
    trail = next((l for s, l, a, b in runs if b), 0.0)
    inner = [(round(s, 2), round(l, 2)) for s, l, a, b in runs if not a and not b and l >= min_len]
    return inner, lead, trail, thr


def pitch_stats(x, rate: int, phrases: list[tuple[float, float]]) -> dict:
    import numpy as np
    import parselmouth
    snd = parselmouth.Sound(x, sampling_frequency=rate)
    pitch = snd.to_pitch(time_step=HOP, pitch_floor=PITCH_FLOOR, pitch_ceiling=PITCH_CEIL)
    f0 = pitch.selected_array["frequency"]
    t = pitch.xs()
    voiced = f0 > 0
    if voiced.sum() < 20:
        return {"voiced_fraction": round(float(voiced.mean()), 3), "error": "too little voiced speech to track"}
    v = f0[voiced]
    med = float(np.median(v))
    st = 12 * np.log2(v / med)
    p5, p95 = np.percentile(st, [5, 95])
    within = []                                         # spread inside each phrase (between pauses): intonation, not register
    for a, b in phrases:
        m = voiced & (t >= a) & (t < b)
        if m.sum() >= 15:
            s = 12 * np.log2(f0[m] / np.median(f0[m]))
            within.append(float(np.std(s)))
    return {"median_hz": round(med, 1), "mean_hz": round(float(v.mean()), 1), "sd_hz": round(float(v.std()), 1),
            "sd_semitones": round(float(st.std()), 2), "range_semitones_p5_p95": round(float(p95 - p5), 2),
            "range_semitones_min_max": round(float(st.max() - st.min()), 2),
            "sd_semitones_within_phrases": round(float(np.mean(within)), 2) if within else None,
            "voiced_fraction": round(float(voiced.mean()), 3), "tracker": "Praat autocorrelation (parselmouth), "
            f"{PITCH_FLOOR:.0f}-{PITCH_CEIL:.0f} Hz, {HOP * 1000:.0f} ms step"}


def phrase_spans(db, thr: float, min_pause: float = 0.15) -> list[tuple[float, float]]:
    import numpy as np
    loud = db >= thr
    spans, i, n = [], 0, len(loud)
    gap_frames = int(min_pause / HOP)
    start, last = None, None
    for k in range(n):
        if loud[k]:
            if start is None:
                start = k
            last = k
        elif start is not None and k - last > gap_frames:
            spans.append((start * HOP, (last + 1) * HOP))
            start = None
    if start is not None:
        spans.append((start * HOP, (last + 1) * HOP))
    _ = np
    return spans


def energy_stats(db, thr: float) -> dict:
    import numpy as np
    live = db[db >= thr]
    p10, p90 = np.percentile(live, [10, 90])
    return {"sd_db": round(float(live.std()), 2), "p10_p90_range_db": round(float(p90 - p10), 2), "mean_db": round(float(live.mean()), 1)}


def wer_report(path: str | Path, script: str, work: Path, prompt: str = "") -> dict:
    from hookyard_engine.media import align, whisper
    heard = whisper.transcribe(path, work, prompt=prompt)
    hyp = align.norm_tokens(" ".join(w.text for w in heard))
    ref = align.norm_tokens(script)
    strict = align.wer(ref, hyp)

    def canon(toks):    # brand and address ("lumavale"/"luma vale", "dot example"), UK/US spelling, "any time"/"anytime": one word each
        out = []
        for t in toks:
            if t in BRAND_FORMS:
                if out and out[-1] == "brand":
                    continue
                t = "brand"
            if t == "dot":
                continue
            t = re.sub(r"(?<=[a-z])is(ation|ations|ed|e|es|ing)\b", r"iz\1", t) if t.endswith(("isation", "isations")) else t
            if out and out[-1] == "any" and t == "time":
                out[-1] = "anytime"
                continue
            out.append(t)
        return out
    adj = align.wer(canon(ref), canon(hyp))
    sm = __import__("difflib").SequenceMatcher(a=ref, b=hyp, autojunk=False)
    errors = [{"op": tag, "script": " ".join(ref[i1:i2]), "heard": " ".join(hyp[j1:j2])}
              for tag, i1, i2, j1, j2 in sm.get_opcodes() if tag != "equal"]
    return {"wer_strict": round(strict, 3), "wer_adjusted": round(adj, 3), "wer_adjusted_note": "same, but brand name and address spellings (lumavale / luma vale, dot), UK/US spelling (visualisations) and any time/anytime count as equal", "script_words": len(ref), "heard_words": len(hyp),
            "heard_text": " ".join(w.text for w in heard).strip(), "heard_tail": " ".join(hyp[-6:]),
            "differences": errors[:20]}


def join_stats(x, db, inner, thr: float, rate: int = SR, ctx: float = 0.5) -> dict:
    """Discontinuity at every pause of 0.15 s or more (sentence and beat joins): across each pause, how far the median pitch and the
    mean speech level jump between the up-to-0.5 s of speech before it and the up-to-0.5 s after it (each side stops at the next
    pause). A new sentence normally starts a little higher, so compare files with each other, not against zero. Pauses made
    by a cross-fade (no gap) cannot be seen here. A file that is one take has few jumps; a read stitched from separately
    synthesised sentences can have larger ones. Returns {"count": 0} when the file has no pause."""
    import numpy as np
    import parselmouth
    if not inner:
        return {"count": 0}
    pitch = parselmouth.Sound(x, sampling_frequency=rate).to_pitch(time_step=HOP, pitch_floor=PITCH_FLOOR, pitch_ceiling=PITCH_CEIL)
    f0, t = pitch.selected_array["frequency"], pitch.xs()
    ends = [s0 + l for s0, l in inner]

    def side_f0(a, b):
        m = (t >= a) & (t < b) & (f0 > 0)
        return float(np.median(f0[m])) if m.sum() >= 6 else None

    def side_db(a, b):
        seg = db[max(int(a / HOP), 0):max(int(b / HOP), 0)]
        seg = seg[seg >= thr]
        return float(np.mean(seg)) if len(seg) >= 6 else None

    rows = []
    for k, (start, length) in enumerate(inner):
        end = start + length
        lo = max(start - ctx, ends[k - 1] if k else 0.0)
        hi = min(end + ctx, inner[k + 1][0] if k + 1 < len(inner) else end + ctx)
        pa, pb, la, lb = side_f0(lo, start), side_f0(end, hi), side_db(lo, start), side_db(end, hi)
        rows.append({"at_s": round(start, 2), "pause_s": round(length, 2),
                     "pitch_jump_st": None if not (pa and pb) else round(abs(12 * np.log2(pb / pa)), 2),
                     "loudness_jump_db": None if la is None or lb is None else round(abs(lb - la), 1)})
    pj = [r["pitch_jump_st"] for r in rows if r["pitch_jump_st"] is not None]
    lj = [r["loudness_jump_db"] for r in rows if r["loudness_jump_db"] is not None]
    return {"count": len(rows), "pitch_jump_st_median": round(float(np.median(pj)), 2) if pj else None, "pitch_jump_st_max": max(pj, default=None),
            "loudness_jump_db_median": round(float(np.median(lj)), 1) if lj else None, "loudness_jump_db_max": max(lj, default=None), "joins": rows}


def mos_proxy(path: str | Path) -> dict:
    """Rough automatic naturalness score (predicted mean opinion score, 1 bad .. 5 excellent) from the open UTMOS22 'strong
    learner' through the `SpeechMOS` torch.hub entry point, when it can be loaded on this machine (CPU, 16 kHz input). It predicts
    how people rated clean read speech in a listening test; it can be fooled, it is not our owner's ear, and it is a proxy only.
    Returns {"error": ...} when the package or its weights are not available."""
    try:
        import numpy as np
        import torch
        global _MOS
        if "_MOS" not in globals():
            _MOS = torch.hub.load("tarepan/SpeechMOS:v1.2.0", "utmos22_strong", trust_repo=True)
        wav = torch.from_numpy(load_mono(path, 16000).astype("float32"))[None]
        with torch.no_grad():
            return {"utmos22": round(float(_MOS(wav, 16000).mean()), 2), "model": "UTMOS22 strong learner via tarepan/SpeechMOS v1.2.0"}
    except Exception as exc:  # noqa: BLE001
        return {"error": f"{type(exc).__name__}: {str(exc)[:100]}"}


def measure(path: str | Path, script: str, work: Path, *, with_wer: bool = True, with_mos: bool = False) -> dict:
    import numpy as np
    x = load_mono(path)
    dur = len(x) / SR
    db = frame_db(x, SR)
    inner, lead, trail, thr = pauses_from(db)
    spans = phrase_spans(db, thr)
    speaking = max(dur - lead - trail - sum(l for _, l in inner), 0.1)
    words = len(script.split())
    out = {"file": Path(path).name, "duration_s": round(dur, 2),
           "speaking_rate": {"words": words, "wpm_overall": round(words / dur * 60, 1), "wpm_while_speaking": round(words / speaking * 60, 1)},
           "pitch": pitch_stats(x, SR, spans),
           "energy": energy_stats(db, thr),
           "pauses": {"count_over_0_15s": len(inner), "count_over_0_4s": sum(1 for _, l in inner if l >= 0.4),
                      "lengths_s": [l for _, l in inner], "total_s": round(sum(l for _, l in inner), 2),
                      "mean_s": round(float(np.mean([l for _, l in inner])), 2) if inner else 0.0,
                      "max_s": max([l for _, l in inner], default=0.0), "leading_s": round(lead, 2), "trailing_s": round(trail, 2)}}
    if with_wer:
        try:
            out["whisper"] = wer_report(path, script, work)
        except Exception as exc:     # whisper.cpp not installed here
            out["whisper"] = {"error": f"{type(exc).__name__}: {str(exc)[:120]}"}
    out["joins"] = join_stats(x, db, inner, thr)
    if with_mos:
        out["mos_proxy"] = mos_proxy(path)
    out["peak_dbfs"] = round(20 * math.log10(max(float(np.max(np.abs(x))), 1e-9)), 1)
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", required=True)
    ap.add_argument("--no-wer", action="store_true")
    ap.add_argument("files", nargs="+")
    a = ap.parse_args(argv)
    script = re.sub(r"\s+", " ", Path(a.script).read_text()).strip()
    work = Path("/tmp/hk-metrics")
    print(json.dumps([measure(f, script, work, with_wer=not a.no_wer) for f in a.files], indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
