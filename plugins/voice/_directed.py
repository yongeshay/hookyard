"""Shared machinery of the directed voice plug-ins (Kokoro with the read director, Chatterbox, Qwen3-TTS).

A directed plug-in speaks a `direction.Reading` one sentence at a time. This module does what is the same for every model:
  * runs the model once per sentence with that sentence's own controls (`unit_params`), with a deterministic seed;
  * trims each sentence's stray edge silence, levels it gently (no pitch or time shifting), gives it a 10 ms fade;
  * joins the sentences with the director's pauses (an equal-power crossfade instead of a gap when a pause is under 60 ms);
  * fits the pauses (not the speech) into the edit stage's read window, without re-synthesising;
  * gets word timings from the existing whisper.cpp alignment (media/whisper.py + media/align.py) because these models give
    none, falling back to exact sentence spans with words spread over them when whisper.cpp is not installed.
Needs numpy only (imported lazily); the model code lives in each plug-in's own module.
"""
from __future__ import annotations

import dataclasses
import io
import os
import re
import subprocess
import tempfile
import wave
from pathlib import Path

from hookyard_engine import direction
from hookyard_engine.slots import Media, Voice

READ_WINDOW_S = (23.0, 29.0)       # a directed read keeps its beat pauses (see VOICE_PAUSES), so it may run longer than a plain read; the edit gate is 20-32 s
EDGE_FADE_S = 0.010
KEEP_EDGE_S = 0.035                # speech edge kept when trimming a sentence's silence
TRIM_DB = -42.0                    # relative to the sentence's peak
LEVEL_TARGET_DBFS = -23.0          # per-sentence RMS before the edit stage's loudnorm; energy moves it by up to +-1.5 dB
# What the edit stage should leave alone: beat pauses are shorter than this, so its silence shrink (>0.35 s -> 0.2 s) would
# otherwise flatten them to a quarter of a second.
VOICE_PAUSES = {"max_gap": 0.85, "keep_gap": 0.5}


def style_name(settings_env: dict | None = None, default: str = "expressive") -> str:
    v = ((settings_env or os.environ).get("HOOKYARD_VOICE_STYLE") or default).strip().lower()
    return v if v in ("neutral", "expressive", "natural", "calm", "lively") else default


def seed_base() -> int:
    try:
        return int(os.environ.get("HOOKYARD_VOICE_SEED", "7"))
    except ValueError:
        return 7


def wav_bytes(pcm, rate: int) -> bytes:
    import numpy as np
    x = np.clip(np.asarray(pcm, dtype="float64"), -1.0, 1.0)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes((x * 32767.0).astype("<i2").tobytes())
    return buf.getvalue()


def trim_edges(x, rate: int):
    """Cut leading and trailing silence (below TRIM_DB of the peak), keep KEEP_EDGE_S of margin."""
    import numpy as np
    if len(x) == 0:
        return x
    peak = float(np.max(np.abs(x))) or 1e-9
    live = np.nonzero(np.abs(x) > peak * 10 ** (TRIM_DB / 20))[0]
    if len(live) == 0:
        return x
    a = max(0, int(live[0]) - int(KEEP_EDGE_S * rate))
    b = min(len(x), int(live[-1]) + int(KEEP_EDGE_S * rate))
    return x[a:b]


def level(x, energy: float):
    """Gentle RMS levelling so no sentence is far louder than another; brighter sentences sit up to 1.5 dB higher."""
    import numpy as np
    rms = float(np.sqrt(np.mean(np.square(x)))) or 1e-9
    gain_db = LEVEL_TARGET_DBFS - 20 * np.log10(rms) + (energy - 0.55) * 3.0
    gain_db = float(np.clip(gain_db, -20.0, 20.0))
    return (x * 10 ** (gain_db / 20)).astype("float32")


def fade(x, rate: int, seconds: float = EDGE_FADE_S):
    import numpy as np
    n = min(int(seconds * rate), len(x) // 2)
    if n > 1:
        ramp = np.linspace(0.0, 1.0, n, dtype="float32")
        x = x.copy()
        x[:n] *= ramp
        x[-n:] *= ramp[::-1]
    return x


def assemble(clips: list, pauses_ms: list[int], rate: int, pause_scale: float = 1.0):
    """clips: float32 arrays (already trimmed, levelled, faded). pauses_ms[i] = silence before clip i (0 for the first).
    Returns (pcm, spans) with spans[i] = (start_s, end_s) of clip i in the output."""
    import numpy as np
    buf = np.zeros(0, dtype="float32")
    spans: list[tuple[float, float]] = []
    for i, clip in enumerate(clips):
        gap = int(round(pauses_ms[i] * pause_scale / 1000.0 * rate)) if i else 0
        n = min(int(0.04 * rate), len(clip) // 3, len(buf) // 3)
        if i and gap < int(0.06 * rate) and n > 1:       # (almost) no gap: equal-power crossfade of the two edges
            t = np.linspace(0.0, np.pi / 2, n, dtype="float32")
            buf[-n:] = buf[-n:] * np.cos(t) + clip[:n] * np.sin(t)
            start = len(buf) - n
            buf = np.concatenate([buf, clip[n:]])
        else:
            if gap:
                buf = np.concatenate([buf, np.zeros(gap, dtype="float32")])
            start = len(buf)
            buf = np.concatenate([buf, clip])
        spans.append((start / rate, (start + len(clip)) / rate))
    return buf, spans


def stretch(pcm, rate: int, factor: float):
    """Pitch-preserving speed-up by `factor` (ffmpeg atempo, a few percent at most), for a read that is a little long."""
    import numpy as np
    done = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-f", "f32le", "-ar", str(rate), "-ac", "1", "-i", "-", "-af",
                           f"atempo={factor:.4f}", "-f", "f32le", "-ar", str(rate), "-ac", "1", "-"],
                          input=np.asarray(pcm, dtype="<f4").tobytes(), capture_output=True, check=True)
    return np.frombuffer(done.stdout, dtype="<f4").astype("float32")


def spread_words(text: str, start: float, end: float) -> list[dict]:
    """Words of one sentence with times spread over its span in proportion to their letters (the fallback)."""
    words = re.findall(r"[A-Za-z0-9']+", text)
    total = sum(len(w) + 1 for w in words) or 1
    t, out = start, []
    for w in words:
        d = (end - start) * (len(w) + 1) / total
        out.append({"word": w, "start": round(t, 3), "end": round(t + d, 3)})
        t += d
    return out


def whisper_words(wav: bytes, spoken_words: list[str]) -> list[dict] | None:
    """Word times from whisper.cpp forced to the spoken words (the engine's own aligner). None when whisper.cpp is absent
    or hears nothing like the script."""
    try:
        from hookyard_engine.media import align, whisper
        from hookyard_engine.media.ffmpeg import MediaError, ToolMissing
        whisper.find_whisper()
    except Exception:
        return None
    with tempfile.TemporaryDirectory(prefix="hk-align-") as tmp:
        p = Path(tmp) / "read.wav"
        p.write_bytes(wav)
        try:
            heard = whisper.transcribe(p, Path(tmp) / "w")
            timed = align.align_to_script(spoken_words, heard)
        except (MediaError, ToolMissing, ValueError, OSError):
            return None
    return [{"word": w.text, "start": round(w.start, 3), "end": round(w.end, 3)} for w in timed]


class DirectedVoice(Voice):
    """Base of the directed plug-ins. Subclasses give `rate`, `STYLES`, `unit_params`, `synth_unit`, `list_voices`."""
    directed = True
    supports_speed = False
    rate = 24000
    STYLES: dict = {}
    timing_source = "whisper.cpp"
    group_by_beat = False  # True: the sentences of one beat go to the model as one text (smoother joins, the model's own flow inside a beat)
    max_tempo = 1.0        # >1: a model that cannot be sped up may be time-stretched by at most this when the read overruns the window

    # -- to implement ---------------------------------------------------------------------------------------------
    def unit_params(self, unit: direction.Unit, style: str) -> dict:
        raise NotImplementedError

    def synth_unit(self, unit: direction.Unit, voice_id: str, params: dict, seed: int):
        """float32 mono numpy array at self.rate."""
        raise NotImplementedError

    def release(self) -> None:
        """Free the model's memory (HOOKYARD_TTS_RELEASE=1 asks for it after every read, so whisper.cpp and ffmpeg have room
        on a 7 GB runner; the next read loads the weights again from the cache)."""

    def groups(self, reading: direction.Reading, style: str) -> list[direction.Unit]:
        """The synthesis units. One per sentence by default; a plug-in with `group_by_beat` joins the sentences of a beat
        into one text so the model carries its own rhythm across them (no join of ours inside a beat)."""
        if not self.group_by_beat:
            return list(reading.units)
        out: list[direction.Unit] = []
        for u in reading.units:
            if out and not u.first_in_beat and out[-1].beat == u.beat:
                g = out[-1]
                g.text, g.raw, g.last_in_beat = g.text + " " + u.text, g.raw + " " + u.raw, u.last_in_beat
            else:
                out.append(dataclasses.replace(u, index=len(out)))
        return out

    def default_voice(self) -> str:
        return self.list_voices()[0]["id"]

    def engine_label(self) -> str:
        return self.name

    def plausible(self, unit: direction.Unit, raw) -> bool:
        """Speech runs about 12 to 17 characters a second; outside 5 to 30 the model dropped or looped words."""
        chars = max(len(unit.text), 1)
        cps = chars / max(len(raw) / self.rate, 0.05)
        return 5.0 <= cps <= 30.0

    # -- reading --------------------------------------------------------------------------------------------------
    def read_script(self, script: dict, voice_id: str | None = None, *, pronunciations: dict | None = None,
                    product_name: str = "", style: str | None = None, seed: int | None = None,
                    window: tuple[float, float] | None = READ_WINDOW_S, emphasis: str | None = None) -> Media:
        reading = direction.direct(script, pronunciations=pronunciations, product_name=product_name, emphasis=emphasis)
        return self.read(reading, voice_id, style=style, seed=seed, window=window)

    def read(self, reading: direction.Reading, voice_id: str | None = None, *, style: str | None = None,
             seed: int | None = None, window: tuple[float, float] | None = READ_WINDOW_S) -> Media:
        import time
        voice_id = voice_id or self.default_voice()
        style = style or style_name()
        if self.STYLES and style not in self.STYLES:        # a style this model has no table for ("natural") reads as neutral
            style = "neutral" if "neutral" in self.STYLES else next(iter(self.STYLES))
        base = seed_base() if seed is None else seed
        clips, per_unit, t0 = [], [], time.monotonic()
        reading = direction.Reading(self.groups(reading, style), reading.brand_notes)
        for u in reading.units:
            params = self.unit_params(u, style)
            t1 = time.monotonic()
            raw = self.synth_unit(u, voice_id, params, base * 1000 + u.index)
            for retry in (1, 2):                      # a sentence that came out far too short or long was a bad draw: new seed
                if self.plausible(u, raw):
                    break
                raw = self.synth_unit(u, voice_id, params, base * 1000 + u.index + 7919 * retry)
            clips.append(fade(level(trim_edges(raw, self.rate), u.energy), self.rate))
            per_unit.append({"index": u.index, "beat": u.beat, "params": params, "synth_s": round(time.monotonic() - t1, 2)})
        synth_s = time.monotonic() - t0
        if os.environ.get("HOOKYARD_TTS_RELEASE") == "1":
            self.release()
        pauses = [u.pause_before_ms for u in reading.units]
        scale = 1.0
        if window:
            speech_s = sum(len(c) for c in clips) / self.rate
            scale = direction.fit_pauses(reading, speech_s, window)
        pcm, spans = assemble(clips, pauses, self.rate, scale)
        tempo = 1.0
        if window and self.max_tempo > 1.0 and len(pcm) / self.rate > window[1]:
            tempo = min(self.max_tempo, len(pcm) / self.rate / window[1])
            pcm = stretch(pcm, self.rate, tempo)
            spans = [(a / tempo, b / tempo) for a, b in spans]
        wav = wav_bytes(pcm, self.rate)
        spoken = re.findall(r"[A-Za-z0-9']+", reading.text)
        words = whisper_words(wav, spoken)
        source = "whisper.cpp"
        if not words:
            words = [w for u, (a, b) in zip(reading.units, spans) for w in spread_words(u.text, a, b)]
            source = "sentence spans"
        for rec, (a, b) in zip(per_unit, spans):
            rec["start"], rec["end"] = round(a, 3), round(b, 3)
        return Media(wav, duration_s=round(len(pcm) / self.rate, 3), mime="audio/wav",
                     meta={"words": words, "voice_id": voice_id, "engine": self.engine_label(), "style": style, "seed": base,
                           "timing_source": source, "pause_scale": round(scale, 3), "tempo": round(tempo, 3), "synth_s": round(synth_s, 1),
                           "units": per_unit, "directed": True, "voice_pauses": dict(VOICE_PAUSES),
                           "read_text": reading.text})

    # -- the plain Voice interface (an alternative hook read, or any line) ----------------------------------------------
    def read_line(self, text: str, voice_id: str | None = None, *, pronunciations: dict | None = None,
                  product_name: str = "", beat: str = "hook") -> Media:
        reading = direction.direct_text(text, beat=beat, pronunciations=pronunciations, product_name=product_name)
        return self.read(reading, voice_id, window=None)

    def synthesize(self, text: str, voice_id: str | None = None, speed: float = 1.0) -> Media:
        return self.read_line(text, voice_id)
