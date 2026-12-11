"""Gemini text-to-speech on the free tier of the Gemini API (Google; proprietary hosted model, synthetic prebuilt voices).
Select with HOOKYARD_VOICE=gemini_tts. Needs GEMINI_API_KEY (the repo's Actions secret; never in the repo or the logs).

The free tier allows only about 10 TTS requests a day (reported for gemini-3.8-flash-tts: 3 requests a minute, 10 a day), so
this plug-in is built around that:
  * the WHOLE script goes out in ONE request (the director's spoken text; a style note and a voice name), never per sentence;
  * the answer is cached on disk by (voice, style, text); a repeat costs no request;
  * 429 with a long retry delay (quota used up) moves on to the next model at once; 503 and short 429 are retried twice with
    backoff, then the next model; every attempt counts, is logged, and is capped (HOOKYARD_GEMINI_TTS_MAX_REQUESTS, default 3
    per read; a per-day counter in the cache folder refuses more than HOOKYARD_GEMINI_TTS_DAILY, default 8);
  * when nothing works the read falls back to a local voice (HOOKYARD_GEMINI_TTS_FALLBACK, default `kokoro_directed`, style
    natural, af_heart) and says so in `meta["fallback"]`.
Two request shapes exist in Google's docs: `interactions` (the 3.8 models; the style travels as a `speech_metadata` annotation,
the text stays a verbatim transcript) and `generateContent` with `responseModalities: ["AUDIO"]` (older models; the style is a
sentence in front of the text). `HOOKYARD_GEMINI_TTS_API=auto|interactions|generatecontent`: auto uses interactions for
`gemini-3.8-*` and generateContent for the rest, and tries the other shape once when a model answers 400 or 404.
After the model: long silences are cut back (pauses over 0.6 s), the pauses are fitted to the edit stage's read window, a read
a little too long is sped up by at most 8 % with a pitch-preserving tempo change; word timings come from the existing
whisper.cpp alignment; loudness is normalised later by the edit stage as for every voice.
Terms and price: docs/MODELS.md "Voice".
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

from hookyard_engine import direction
from hookyard_engine.slots import Media

from plugins.voice import _directed as d

API_ROOT = "https://generativelanguage.googleapis.com/v1beta"
RETRYABLE = {429, 500, 502, 503, 504}
DEFAULT_MODELS = "gemini-3.8-flash-tts,gemini-3.1-flash-tts-preview,gemini-3.8-flash-lite-tts"
RATE = 24000
STYLE_NOTE = ("a warm, upbeat American woman in her late twenties talking to camera like a friend: conversational and relaxed, "
              "natural pace of about 165 words a minute, smiling, not an announcer, no dramatic reading")
# Prebuilt voices that Google describes as women's (docs: speech-generation); the first ones are the warm / friendly ones.
VOICES = [{"id": v, "name": f"Gemini {v} ({desc}, woman)", "group": "woman"} for v, desc in
          [("Sulafat", "warm"), ("Aoede", "breezy"), ("Achird", "friendly"), ("Leda", "youthful"), ("Zephyr", "bright"),
           ("Kore", "firm"), ("Callirrhoe", "easy-going"), ("Laomedeia", "upbeat"), ("Vindemiatrix", "gentle")]]
MAX_PAUSE_S = 0.6
MAX_TEMPO = 1.08


class GeminiTTSError(Exception):
    def __init__(self, message: str, http: int | None = None, status: str | None = None, retry_after: float | None = None):
        super().__init__(message)
        self.http, self.status, self.retry_after = http, status, retry_after


def pcm_from_wav(blob: bytes):
    """float32 mono at RATE from a RIFF WAV (16-bit PCM) or raw L16 24 kHz bytes."""
    import io
    import wave
    import numpy as np
    if blob[:4] == b"RIFF":
        with wave.open(io.BytesIO(blob)) as w:
            if w.getsampwidth() != 2:
                raise GeminiTTSError("unexpected audio format")
            rate, ch, raw = w.getframerate(), w.getnchannels(), w.readframes(w.getnframes())
        x = np.frombuffer(raw, dtype="<i2").astype("float32") / 32768.0
        if ch > 1:
            x = x.reshape(-1, ch).mean(axis=1)
        if rate != RATE:
            x = np.interp(np.arange(int(len(x) * RATE / rate)) * rate / RATE, np.arange(len(x)), x).astype("float32")
        return x
    return np.frombuffer(blob[: len(blob) // 2 * 2], dtype="<i2").astype("float32") / 32768.0


def tighten_pauses(x, rate: int, max_pause: float = MAX_PAUSE_S, min_run: float = 0.2):
    """Cut every silent run longer than `max_pause` back to `max_pause` (taken from the middle of the silence, with 8 ms fades,
    so no speech is touched). Returns (pcm, pause_lengths_after)."""
    import numpy as np
    hop = int(0.010 * rate)
    n = len(x) // hop
    if n < 5:
        return x, []
    rms = np.sqrt(np.mean(np.square(x[: n * hop].reshape(n, hop)), axis=1)) + 1e-9
    quiet = rms < float(np.max(rms)) * 10 ** (-35.0 / 20)       # 35 dB below the loudest frame
    runs, i = [], 0
    while i < n:
        if quiet[i]:
            j = i
            while j < n and quiet[j]:
                j += 1
            if i > 0 and j < n and (j - i) * 0.010 >= min_run:
                runs.append((i * hop, j * hop))
            i = j
        else:
            i += 1
    out, pos, lengths = [], 0, []
    fade = int(0.008 * rate)
    for a, b in runs:
        keep = int(max_pause * rate)
        if b - a > keep:
            cut = (b - a) - keep
            c0 = a + (b - a - cut) // 2
            left, right = x[pos:c0].copy(), None
            out.append(left)
            pos = c0 + cut
            lengths.append(max_pause)
        else:
            lengths.append((b - a) / rate)
    out.append(x[pos:])
    y = np.concatenate(out) if out else x
    return y.astype("float32"), lengths


class Plugin(d.DirectedVoice):
    name = "gemini_tts"
    rate = RATE
    STYLES: dict = {}
    timing_source = "whisper.cpp"
    max_tempo = MAX_TEMPO

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        env = os.environ
        self.models = [m.strip() for m in (env.get("HOOKYARD_GEMINI_TTS_MODELS") or DEFAULT_MODELS).split(",") if m.strip()]
        self.max_requests = int(env.get("HOOKYARD_GEMINI_TTS_MAX_REQUESTS") or 3)
        self.daily_limit = int(env.get("HOOKYARD_GEMINI_TTS_DAILY") or 8)
        self.api = (env.get("HOOKYARD_GEMINI_TTS_API") or "auto").strip().lower()
        self.max_retries = int(env.get("HOOKYARD_GEMINI_TTS_RETRIES") or 2)
        self.cache_dir = Path(env.get("HOOKYARD_TTS_CACHE_DIR") or Path.home() / ".cache" / "hookyard" / "gemini-tts")
        self.style_note = env.get("HOOKYARD_GEMINI_TTS_STYLE") or STYLE_NOTE
        self.requests: list[dict] = []          # every attempt of this plug-in instance: model, shape, http, seconds
        self._sleep = time.sleep                # replaced in tests

    def list_voices(self) -> list[dict]:
        return [dict(v) for v in VOICES]

    def engine_label(self) -> str:
        return "gemini-tts"

    # -- transport ------------------------------------------------------------------------------------------------
    def _post(self, url: str, body: dict, key: str) -> dict:
        req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "x-goog-api-key": key})
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            status, retry_after, detail = None, None, ""
            try:
                err = json.loads(exc.read()).get("error", {})
                status, detail = err.get("status"), str(err.get("message", ""))[:160]
                for det in err.get("details", []):
                    m = re.fullmatch(r"(\d+(?:\.\d+)?)s", str(det.get("retryDelay", "")))
                    if m:
                        retry_after = float(m.group(1))
            except Exception:  # noqa: BLE001
                pass
            raise GeminiTTSError(f"HTTP {exc.code} {status or ''} {detail}".replace(key, "[key]").strip(), exc.code, status, retry_after) from None
        except Exception as exc:  # noqa: BLE001  network errors: class name only
            raise GeminiTTSError(type(exc).__name__) from None

    def _shape(self, model: str, flip: bool) -> str:
        if self.api in ("interactions", "generatecontent"):
            return self.api
        shape = "interactions" if model.startswith("gemini-3.8") else "generatecontent"
        return ("generatecontent" if shape == "interactions" else "interactions") if flip else shape

    def _request(self, model: str, shape: str, text: str, voice: str) -> tuple[str, dict]:
        if shape == "interactions":
            body = {"model": model,
                    "input": [{"type": "user_input", "content": [{"type": "text", "text": text,
                                                                   "annotations": [{"type": "speech_metadata", "style": self.style_note}]}]}],
                    "response_format": {"type": "audio"},
                    "generation_config": {"speech_config": [{"voice": voice}]}}
            return f"{API_ROOT}/interactions", body
        body = {"contents": [{"parts": [{"text": f"Say this in the voice of {self.style_note}. Do not read these instructions aloud:\n\n{text}"}]}],
                "generationConfig": {"responseModalities": ["AUDIO"],
                                     "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}}}}
        return f"{API_ROOT}/models/{model}:generateContent", body

    @staticmethod
    def _audio_bytes(data: dict) -> bytes:
        """Audio from either response shape (steps[].content[] type audio .data, or candidates[0].content.parts[].inlineData.data)."""
        found = None
        for step in data.get("steps") or []:
            if step.get("type") == "model_output":
                for c in step.get("content") or []:
                    if c.get("type") == "audio" and c.get("data"):
                        found = c["data"]
        if found is None:
            try:
                for p in data["candidates"][0]["content"]["parts"]:
                    if (p.get("inlineData") or {}).get("data"):
                        found = p["inlineData"]["data"]
            except (KeyError, IndexError, TypeError):
                pass
        if found is None:
            raise GeminiTTSError("no audio in the response")
        return base64.b64decode(found)

    # -- the day's request counter (so a rerun never burns the 10-a-day quota blindly) ------------------------------
    def _ledger(self) -> Path:
        return self.cache_dir / "requests.json"

    def _used_today(self) -> int:
        try:
            data = json.loads(self._ledger().read_text())
        except (OSError, ValueError):
            return 0
        return int(data.get(time.strftime("%Y-%m-%d", time.gmtime()), 0))

    def _count(self) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        try:
            data = json.loads(self._ledger().read_text())
        except (OSError, ValueError):
            data = {}
        day = time.strftime("%Y-%m-%d", time.gmtime())
        data = {day: int(data.get(day, 0)) + 1}
        self._ledger().write_text(json.dumps(data))

    def fetch(self, text: str, voice: str) -> tuple[bytes, dict]:
        """WAV bytes (24 kHz) for the whole text, from the cache or ONE request (plus retries and fallbacks)."""
        key = hashlib.sha256(json.dumps([voice, self.style_note, text, RATE]).encode()).hexdigest()[:24]
        hit = self.cache_dir / f"{key}.wav"
        if hit.exists() and hit.with_suffix(".json").exists():
            info = json.loads(hit.with_suffix(".json").read_text())
            return hit.read_bytes(), {**info, "cache": True, "requests": 0}
        api_key = os.environ.get("GEMINI_API_KEY", "")
        if not api_key:
            raise GeminiTTSError("GEMINI_API_KEY is not set")
        used = 0
        last: GeminiTTSError | None = None
        for model in self.models:
            flip = False
            for attempt in range(self.max_retries + 1):
                if used >= self.max_requests:
                    raise GeminiTTSError(f"request cap of {self.max_requests} reached ({last})" if last else "request cap reached")
                if self._used_today() >= self.daily_limit:
                    raise GeminiTTSError(f"daily cap of {self.daily_limit} requests reached")
                shape = self._shape(model, flip)
                url, body = self._request(model, shape, text, voice)
                used += 1
                self._count()
                t0 = time.monotonic()
                try:
                    data = self._post(url, body, api_key)
                    wav = self._audio_bytes(data)
                except GeminiTTSError as exc:
                    last = exc
                    self.requests.append({"model": model, "shape": shape, "http": exc.http, "status": exc.status, "error": str(exc)[:120],
                                          "s": round(time.monotonic() - t0, 1)})
                    if exc.http in (400, 404) and self.api == "auto" and not flip:
                        flip = True                         # the other request shape, once
                        continue
                    if exc.http not in RETRYABLE:
                        break                               # this model does not work for us: next one
                    if (exc.retry_after or 0) > 120 or attempt >= self.max_retries:
                        break                               # quota used up (or still down): next model
                    self._sleep(min(exc.retry_after + 1 if exc.retry_after else 8 * 2 ** attempt, 90))
                    continue
                usage = data.get("usageMetadata") or data.get("usage") or {}
                self.requests.append({"model": model, "shape": shape, "http": 200, "s": round(time.monotonic() - t0, 1), "usage": usage})
                info = {"model": model, "shape": shape, "voice": voice, "usage": usage}
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                hit.write_bytes(wav)
                hit.with_suffix(".json").write_text(json.dumps(info))
                return wav, {**info, "cache": False, "requests": used}
        raise last or GeminiTTSError("no model configured")

    # -- reading --------------------------------------------------------------------------------------------------
    def read(self, reading: direction.Reading, voice_id: str | None = None, *, style: str | None = None, seed: int | None = None,
             window: tuple[float, float] | None = d.READ_WINDOW_S) -> Media:
        voice = voice_id or self.default_voice()
        paragraphs, last = [], None
        for u in reading.units:
            if paragraphs and u.beat == last:
                paragraphs[-1] += " " + u.text
            else:
                paragraphs.append(u.text)
            last = u.beat
        text = "\n\n".join(paragraphs)
        t0 = time.monotonic()
        try:
            wav, info = self.fetch(text, voice)
        except GeminiTTSError as exc:
            return self._fallback(reading, window, str(exc))
        raw = pcm_from_wav(wav)
        x = d.fade(d.level(d.trim_edges(raw, RATE), 0.55), RATE)
        x, pauses = tighten_pauses(x, RATE)
        tempo = 1.0
        if window and len(x) / RATE > window[1]:
            tempo = min(MAX_TEMPO, len(x) / RATE / window[1])
            x = d.stretch(x, RATE, tempo)
        out_wav = d.wav_bytes(x, RATE)
        spoken = re.findall(r"[A-Za-z0-9']+", reading.text)
        words = d.whisper_words(out_wav, spoken)
        source = "whisper.cpp"
        if not words:
            words, source = d.spread_words(reading.text, 0.0, len(x) / RATE), "spread over the whole read"
        return Media(out_wav, duration_s=round(len(x) / RATE, 3), mime="audio/wav",
                     meta={"words": words, "voice_id": voice, "engine": self.engine_label(), "model": info["model"], "api_shape": info["shape"],
                           "cache_hit": info["cache"], "requests_used": info["requests"], "request_log": list(self.requests),
                           "usage": info.get("usage"), "timing_source": source, "tempo": round(tempo, 3), "pauses_s": [round(p, 2) for p in pauses],
                           "synth_s": round(time.monotonic() - t0, 1), "directed": True, "voice_pauses": dict(d.VOICE_PAUSES),
                           "style_note": self.style_note, "read_text": text, "fallback": None})

    def _fallback(self, reading: direction.Reading, window, reason: str) -> Media:
        name = os.environ.get("HOOKYARD_GEMINI_TTS_FALLBACK") or "kokoro_directed"
        if name == "none":
            raise GeminiTTSError(reason)
        from hookyard_engine.config import load_settings
        from hookyard_engine.registry import get_plugin
        local = get_plugin("voice", name, settings=load_settings({}))
        media = local.read(reading, getattr(local, "NATURAL_VOICE", None) or None, style="natural", window=window)
        media.meta["fallback"] = {"plugin": name, "reason": reason[:200], "request_log": list(self.requests)}
        media.meta["requests_used"] = len(self.requests)
        return media
