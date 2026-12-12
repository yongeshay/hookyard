"""Gemini text-to-speech on the free tier of the Gemini API (Google; proprietary hosted model, synthetic prebuilt voices).
Select with HOOKYARD_VOICE=gemini_tts. Needs GEMINI_API_KEY (the repo's Actions secret; never in the repo or the logs).

The free tier allows only about 10 TTS requests a day (reported for gemini-3.8-flash-tts: 3 requests a minute, 10 a day), so
this plug-in is built around that:
  * the WHOLE script goes out in ONE request (the director's spoken text; a style note and a voice name), never per sentence;
  * the alternative hook lines ride in the SAME request (`read_bundle`: the base script, then each hook line as a paragraph of its
    own; the audio is cut afterwards at the gaps whisper.cpp finds): ONE request per video however many variants it has;
  * the answer is cached on disk by (voice, style, text); a repeat costs no request;
  * 429 with a long retry delay (quota used up) moves on to the next model at once; 503 and short 429 are retried twice with
    backoff, then the next model; every attempt counts, is logged, and is capped (HOOKYARD_GEMINI_TTS_MAX_REQUESTS, default 3
    per read; a per-day ledger (HOOKYARD_GEMINI_LEDGER, default a file in the cache folder; the workflows keep it on the ci-status branch so
    it survives between runs; the day is the Pacific-time day, when Google's daily quota resets) refuses more than
    HOOKYARD_GEMINI_TTS_DAILY, default 8);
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
from datetime import datetime, timedelta, timezone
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
DEFAULT_VOICE = "Sulafat"          # the owner's pick after two rounds of A/B clips (voice "A")


def quota_day(now: datetime | None = None) -> str:
    """The day the free-tier quota counts in: Pacific time (the daily quota resets at midnight there)."""
    now = now or datetime.now(timezone.utc)
    try:
        from zoneinfo import ZoneInfo
        return now.astimezone(ZoneInfo("America/Los_Angeles")).strftime("%Y-%m-%d")
    except Exception:  # noqa: BLE001 - no tz database: a fixed UTC-8 is the safe (earlier) reading
        return (now - timedelta(hours=8)).strftime("%Y-%m-%d")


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

    def default_voice(self) -> str:
        return os.environ.get("HOOKYARD_GEMINI_VOICE") or DEFAULT_VOICE

    def cast_voice(self, presenter_id: str, voice_group: str | None = None) -> dict:
        """One voice for every presenter: the owner's pick (Sulafat; HOOKYARD_GEMINI_VOICE changes it), not a hash of the
        presenter id. A name that is not in the list of prebuilt women's voices is passed through as is."""
        want = self.default_voice()
        return next((dict(v) for v in VOICES if v["id"] == want), {"id": want, "name": f"Gemini {want}", "group": None})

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
        return Path(os.environ.get("HOOKYARD_GEMINI_LEDGER") or (self.cache_dir / "requests.json"))

    def _read_ledger(self) -> dict:
        try:
            data = json.loads(self._ledger().read_text())
        except (OSError, ValueError):
            return {"days": {}, "log": []}
        if not isinstance(data, dict):
            return {"days": {}, "log": []}
        if "days" not in data:                       # the first format: {"YYYY-MM-DD": n}
            data = {"days": {k: v for k, v in data.items() if re.fullmatch(r"\d{4}-\d\d-\d\d", str(k))}, "log": []}
        data.setdefault("log", [])
        return data

    def _write_ledger(self, data: dict) -> None:
        path = self._ledger()
        path.parent.mkdir(parents=True, exist_ok=True)
        days = dict(sorted(data["days"].items())[-14:])
        path.write_text(json.dumps({"days": days, "log": data["log"][-60:]}, indent=1, sort_keys=True))

    def _used_today(self) -> int:
        return int(self._read_ledger()["days"].get(quota_day(), 0))

    def _count(self, model: str = "", shape: str = "") -> None:
        data = self._read_ledger()
        day = quota_day()
        data["days"][day] = int(data["days"].get(day, 0)) + 1
        data["log"].append({"t": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "day": day, "model": model, "shape": shape,
                            "run": os.environ.get("GITHUB_RUN_ID", ""), "http": None})
        self._write_ledger(data)

    def _count_result(self, http) -> None:
        data = self._read_ledger()
        if data["log"]:
            data["log"][-1]["http"] = http
            self._write_ledger(data)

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
                self._count(model, shape)
                t0 = time.monotonic()
                try:
                    data = self._post(url, body, api_key)
                    wav = self._audio_bytes(data)
                except GeminiTTSError as exc:
                    last = exc
                    self._count_result(exc.http or str(exc)[:30])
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
                self._count_result(200)
                usage = data.get("usageMetadata") or data.get("usage") or {}
                self.requests.append({"model": model, "shape": shape, "http": 200, "s": round(time.monotonic() - t0, 1), "usage": usage})
                info = {"model": model, "shape": shape, "voice": voice, "usage": usage}
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                hit.write_bytes(wav)
                hit.with_suffix(".json").write_text(json.dumps(info))
                return wav, {**info, "cache": False, "requests": used}
        raise last or GeminiTTSError("no model configured")

    # -- reading --------------------------------------------------------------------------------------------------
    @staticmethod
    def _paragraphs(reading: direction.Reading) -> str:
        """The beats of a reading as paragraphs (the sentences of a beat run on, a blank line between beats)."""
        paragraphs, last = [], None
        for u in reading.units:
            if paragraphs and u.beat == last:
                paragraphs[-1] += " " + u.text
            else:
                paragraphs.append(u.text)
            last = u.beat
        return "\n\n".join(paragraphs)

    def _meta(self, voice: str, info: dict, **extra) -> dict:
        return {"voice_id": voice, "engine": self.engine_label(), "model": info["model"], "api_shape": info["shape"],
                "cache_hit": info["cache"], "requests_used": info["requests"], "request_log": list(self.requests),
                "usage": info.get("usage"), "directed": True, "voice_pauses": dict(d.VOICE_PAUSES),
                "style_note": self.style_note, "fallback": None, "daily_used": self._used_today(), "daily_limit": self.daily_limit, **extra}

    def read(self, reading: direction.Reading, voice_id: str | None = None, *, style: str | None = None, seed: int | None = None,
             window: tuple[float, float] | None = d.READ_WINDOW_S) -> Media:
        voice = voice_id or self.default_voice()
        text = self._paragraphs(reading)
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
                     meta=self._meta(voice, info, words=words, timing_source=source, tempo=round(tempo, 3),
                                     pauses_s=[round(p, 2) for p in pauses], synth_s=round(time.monotonic() - t0, 1), read_text=text))

    # -- the base script and its alternative hook lines in ONE request ---------------------------------------------------
    def read_bundle(self, script: dict, hooks: list[tuple[str, str]], voice_id: str | None = None, *, pronunciations: dict | None = None,
                    product_name: str = "", window: tuple[float, float] | None = d.READ_WINDOW_S) -> tuple[Media, dict[str, Media]]:
        """(base read, {key: read of that hook line}) from ONE request: the script's paragraphs, then every hook line as a paragraph of
        its own. The take is cut where whisper.cpp hears the last word of one part and the first of the next (the middle of the gap
        between them); without whisper.cpp the longest silences after the script's share of the take are used (`split` in the meta
        says which). When the model, the cap or the cut fails, every part is read by the local fallback voice instead."""
        voice = voice_id or self.default_voice()
        reading = direction.direct(script, pronunciations=pronunciations, product_name=product_name)
        hreads = [(k, direction.direct_text(t, beat="hook", pronunciations=pronunciations, product_name=product_name)) for k, t in hooks]
        text = "\n\n".join([self._paragraphs(reading)] + [self._paragraphs(r) for _, r in hreads])
        t0 = time.monotonic()
        try:
            wav, info = self.fetch(text, voice)
            parts = self._split(wav, [reading] + [r for _, r in hreads])
        except GeminiTTSError as exc:
            return self._fallback_bundle(reading, hreads, window, str(exc))
        base_pcm, base_words, base_pause = parts[0]
        tempo = 1.0
        if window and len(base_pcm) / RATE > window[1]:
            tempo = min(MAX_TEMPO, len(base_pcm) / RATE / window[1])
            base_pcm = d.stretch(base_pcm, RATE, tempo)
            base_words = [{**w, "start": round(w["start"] / tempo, 3), "end": round(w["end"] / tempo, 3)} for w in base_words]
        common = dict(split=parts.method, split_info=parts.info, timing_source=parts.timing, bundle_parts=len(parts), synth_s=round(time.monotonic() - t0, 1))
        base = Media(d.wav_bytes(base_pcm, RATE), duration_s=round(len(base_pcm) / RATE, 3), mime="audio/wav",
                     meta=self._meta(voice, info, words=base_words, tempo=round(tempo, 3), pauses_s=[round(p, 2) for p in base_pause],
                                     read_text=text, **common))
        out = {}
        for (key, r), (pcm, words, _) in zip(hreads, parts[1:]):
            out[key] = Media(d.wav_bytes(pcm, RATE), duration_s=round(len(pcm) / RATE, 3), mime="audio/wav",
                             meta=self._meta(voice, {**info, "requests": 0}, words=words, tempo=1.0, pauses_s=[], read_text=r.text,
                                             shared_request=True, **common))
        return base, out

    class _Parts(list):
        method = "whisper.cpp"
        timing = "whisper.cpp"
        info: dict = {}

    def _split(self, wav: bytes, readings: list[direction.Reading]) -> "Plugin._Parts":
        """Cut one take into one piece per reading: [(pcm float32 with fades, words timed from the piece's start, pauses)].
        Where to cut: whisper.cpp's alignment of the whole take gives a guess for every boundary, the nearest real silence (within 2 s)
        is the cut; with no usable guess the longest silences after the script's share of the take are used. Every piece is then
        timed again on its own (whisper.cpp), so one bad stretch of the alignment cannot spoil another piece's captions."""
        import numpy as np
        raw = pcm_from_wav(wav)
        x = d.level(d.trim_edges(raw, RATE), 0.55)
        x, _ = tighten_pauses(x, RATE)
        total = len(x) / RATE
        spoken = [re.findall(r"[A-Za-z0-9']+", r.text) for r in readings]
        flat = [w for part in spoken for w in part]
        n = len(readings) - 1
        hop = int(0.010 * RATE)
        m = len(x) // hop
        rms = np.sqrt(np.mean(np.square(x[: m * hop].reshape(m, hop)), axis=1)) + 1e-9
        quiet = rms < float(np.max(rms)) * 10 ** (-35.0 / 20)
        runs, i = [], 0
        while i < m:
            if quiet[i]:
                j = i
                while j < m and quiet[j]:
                    j += 1
                if i > 0 and j < m and (j - i) * 0.010 >= 0.2:
                    runs.append((i * 0.010, j * 0.010))
                i = j
            else:
                i += 1
        info: dict = {"total_s": round(total, 2), "silences": [[round(a, 2), round(b, 2)] for a, b in runs][:40]}
        guide, words = None, d.whisper_words(d.wav_bytes(x, RATE), flat)
        if words and len(words) == len(flat):
            edges, k0 = [], 0
            for part in spoken:
                edges.append((words[k0]["start"], words[k0 + len(part) - 1]["end"]))
                k0 += len(part)
            guide = [(edges[k][1] + edges[k + 1][0]) / 2 for k in range(n)]
            info["guide_s"] = [round(g, 2) for g in guide]
            if any(edges[k][1] > edges[k + 1][0] + 0.05 for k in range(n)) or guide != sorted(guide):
                info["guide_unusable"] = "alignment put a part before the end of the one in front of it"
                guide = None
        method = "whisper.cpp guide + nearest silence"
        cuts: list[float] = []
        if guide:
            free = list(runs)
            for g in guide:
                near = sorted((r for r in free if abs((r[0] + r[1]) / 2 - g) <= 2.0), key=lambda r: abs((r[0] + r[1]) / 2 - g))
                if near:
                    r = near[0]
                    free = [q for q in free if q[0] > r[1]]
                    cuts.append((r[0] + r[1]) / 2)
                else:
                    cuts.append(g)
            if cuts != sorted(cuts):
                cuts = list(guide)
        else:
            method = "longest silences"
            share = len(spoken[0]) / max(len(flat), 1)
            later = [r for r in runs if r[0] > total * share * 0.6]
            if len(later) < n:
                raise GeminiTTSError(f"the take could not be cut: {len(later)} silences for {n} cuts ({json.dumps(info)[:300]})")
            cuts = [(a + b) / 2 for a, b in sorted(sorted(later, key=lambda r: r[0] - r[1])[:n])]
        info["cuts_s"] = [round(c, 2) for c in cuts]
        bounds = [0.0] + cuts + [total]
        parts = self._Parts()
        parts.method, parts.info = method, info
        timings = []
        for k, r in enumerate(readings):
            seg = d.trim_edges(x[int(bounds[k] * RATE):int(bounds[k + 1] * RATE)], RATE)
            seg = d.fade(seg, RATE)
            w = d.whisper_words(d.wav_bytes(seg, RATE), spoken[k])
            timings.append("whisper.cpp" if w else "spread over each part")
            parts.append((seg, w or d.spread_words(r.text, 0.0, len(seg) / RATE), []))
        parts.timing = "whisper.cpp" if set(timings) == {"whisper.cpp"} else "spread over each part"
        return parts

    # -- the fallback ---------------------------------------------------------------------------------------------
    def _local(self):
        name = os.environ.get("HOOKYARD_GEMINI_TTS_FALLBACK") or "kokoro_directed"
        if name == "none":
            return None
        from hookyard_engine.config import load_settings
        from hookyard_engine.registry import get_plugin
        return name, get_plugin("voice", name, settings=load_settings({}))

    def _fallback(self, reading: direction.Reading, window, reason: str) -> Media:
        got = self._local()
        if got is None:
            raise GeminiTTSError(reason)
        name, local = got
        media = local.read(reading, getattr(local, "NATURAL_VOICE", None) or None, style="natural", window=window)
        media.meta["fallback"] = {"plugin": name, "voice": media.meta.get("voice_id"), "style": "natural", "reason": reason[:200],
                                  "request_log": list(self.requests), "requested": "gemini_tts"}
        media.meta["requests_used"] = len(self.requests)
        return media

    def _fallback_bundle(self, reading, hreads, window, reason: str) -> tuple[Media, dict[str, Media]]:
        base = self._fallback(reading, window, reason)
        name, local = self._local()
        voice = getattr(local, "NATURAL_VOICE", None) or None
        out = {}
        for key, r in hreads:
            m = local.read(r, voice, style="natural", window=None)
            m.meta["fallback"] = dict(base.meta["fallback"])
            m.meta["requests_used"] = 0
            out[key] = m
        return base, out
