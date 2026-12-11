"""Brain plug-in backed by the Gemini REST API (Generative Language API, v1beta generateContent).

Needs GEMINI_API_KEY in the environment (a GitHub Actions secret; never in the repo). Model comes from
HOOKYARD_GEMINI_MODEL. Free tier: no money is spent, so `paid` is False.

Safety and politeness:
- A hard cap on requests per process (HOOKYARD_LLM_MAX_CALLS, default 60; failed and retried requests count) and a minimum gap between
  requests (HOOKYARD_LLM_MIN_INTERVAL_S, default 4).
- When a model keeps answering 503 or has no quota left, the next model in HOOKYARD_GEMINI_FALLBACK_MODELS is used.
- 429 and 5xx are retried with backoff (honouring the server's retry delay when it gives one).
- Errors carry the HTTP code and Google's short error status only, never the key or a response body.

JSON output has had more than one REST shape. `HOOKYARD_GEMINI_JSON_STYLE` picks one of
`response_format`, `legacy`, `prompt`, or `auto` (try them in that order on HTTP 400 and keep the one
that works; see docs/PROGRESS.md for what the live call showed).
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
from typing import Any

from plugins.brain._llm import LLMBrain

API_ROOT = "https://generativelanguage.googleapis.com/v1beta"
STYLES = ("response_format", "legacy", "prompt")  # order tried in auto mode; see PROGRESS.md
RETRYABLE = {429, 500, 502, 503, 504}
DEFAULT_FALLBACKS = "gemini-3.7-flash,gemini-3.1-flash-lite"  # tried in order when the main model keeps failing


class GeminiError(Exception):
    def __init__(self, message: str, http: int | None = None, api_status: str | None = None,
                 retry_after: float | None = None):
        super().__init__(message)
        self.http, self.api_status, self.retry_after = http, api_status, retry_after


class LlmCallCapExceeded(GeminiError):
    pass


def _extract_json(text: str):
    text = text.strip()
    fenced = re.match(r"^```(?:json)?\s*(.*?)\s*```$", text, re.S)
    return json.loads(fenced.group(1) if fenced else text)


def _scrub(text: str, key: str) -> str:
    return text.replace(key, "[key]") if key else text


class Plugin(LLMBrain):
    name = "gemini"
    paid = False

    def __init__(self, *a, **kw):
        super().__init__(*a, **kw)
        env = os.environ
        self.max_calls = int(env.get("HOOKYARD_LLM_MAX_CALLS") or 60)
        self.max_retries = int(env.get("HOOKYARD_LLM_MAX_RETRIES") or 5)
        raw = env.get("HOOKYARD_GEMINI_FALLBACK_MODELS") or DEFAULT_FALLBACKS   # "none" turns fallbacks off
        fallbacks = [] if raw.strip().lower() == "none" else [m.strip() for m in raw.split(",")]
        self.models = [self.settings.gemini_model] + [m for m in fallbacks if m and m != self.settings.gemini_model]
        self._model_i = 0
        self.models_used: set[str] = set()
        self.min_interval = float(env.get("HOOKYARD_LLM_MIN_INTERVAL_S") or 4)
        self.style = (env.get("HOOKYARD_GEMINI_JSON_STYLE") or "auto").strip().lower()
        self._style_i = 0 if self.style == "auto" else STYLES.index(self.style)
        self.calls = 0                       # requests sent, including failed ones
        self.retries = 0
        self.errors: dict[str, int] = {}     # error class name (or HTTP code) -> count
        self.working_style: str | None = None
        self._last_call = 0.0
        self._sleep = time.sleep             # replaced in tests

    # --- transport ------------------------------------------------------
    def _post(self, url: str, body: dict, key: str) -> dict:
        req = urllib.request.Request(
            url, data=json.dumps(body).encode(), method="POST",
            headers={"Content-Type": "application/json", "x-goog-api-key": key},
        )
        try:
            with urllib.request.urlopen(req, timeout=120) as resp:
                return json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            api_status, retry_after, detail = None, None, ""
            try:
                err = json.loads(exc.read()).get("error", {})
                api_status = err.get("status")
                detail = str(err.get("message", ""))[:160]
                for d in err.get("details", []):
                    m = re.fullmatch(r"(\d+(?:\.\d+)?)s", str(d.get("retryDelay", "")))
                    if m:
                        retry_after = float(m.group(1))
            except Exception:  # noqa: BLE001
                pass
            raise GeminiError(_scrub(f"HTTP {exc.code} {api_status or ''} {detail}".strip(), key), exc.code,
                              api_status, retry_after) from None
        except Exception as exc:  # network errors etc: class name only
            raise GeminiError(type(exc).__name__) from None

    def _send(self, body: dict, key: str) -> dict:
        """One request with retries on 429/5xx. When a model keeps failing (or its quota is used up) move on to the
        next model in the fallback list and stay there for the rest of the run."""
        while True:
            model = self.models[self._model_i]
            self.models_used.add(model)
            url = f"{API_ROOT}/models/{model}:generateContent"
            for attempt in range(self.max_retries + 1):
                if self.calls >= self.max_calls:
                    raise LlmCallCapExceeded(f"call cap of {self.max_calls} reached")
                wait = self.min_interval - (time.monotonic() - self._last_call)
                if wait > 0 and self.calls:
                    self._sleep(wait)
                self.calls += 1
                self._last_call = time.monotonic()
                try:
                    return self._post(url, body, key)
                except GeminiError as exc:
                    tag = f"HTTP{exc.http}" if exc.http else str(exc)
                    self.errors[tag] = self.errors.get(tag, 0) + 1
                    if exc.http not in RETRYABLE:
                        raise
                    # A retry delay of minutes or hours means a quota is used up: waiting here would not help.
                    exhausted = (exc.retry_after or 0) > 120
                    if exhausted or attempt >= self.max_retries:
                        if self._model_i < len(self.models) - 1:
                            self._model_i += 1
                            break
                        raise
                    self.retries += 1
                    self._sleep(min(exc.retry_after + 1 if exc.retry_after else 8 * 2 ** attempt, 90))

    # --- completions ----------------------------------------------------
    def _body(self, prompt: str, system: str | None, json_mode: bool, schema: dict | None, style: str,
              temperature: float | None = None) -> dict:
        body: dict[str, Any] = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                                "generationConfig": {"temperature": 0.9 if temperature is None else temperature,
                                                     "maxOutputTokens": 16384}}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        if json_mode:
            if style == "response_format":
                text_cfg: dict[str, Any] = {"mimeType": "APPLICATION_JSON"}
                if schema:
                    text_cfg["schema"] = schema
                body["generationConfig"]["responseFormat"] = {"text": text_cfg}
            elif style == "legacy":
                body["generationConfig"]["responseMimeType"] = "application/json"
            else:
                body["contents"][0]["parts"][0]["text"] = prompt + "\n\nReply with JSON only, no other text."
        return body

    def _text(self, data: dict) -> str:
        try:
            parts = data["candidates"][0]["content"]["parts"]
            return "".join(p.get("text", "") for p in parts if not p.get("thought"))
        except (KeyError, IndexError, TypeError):
            reason = ""
            try:
                reason = str(data["candidates"][0].get("finishReason", ""))
            except Exception:  # noqa: BLE001
                reason = str(data.get("promptFeedback", {}).get("blockReason", ""))
            raise GeminiError(f"unexpected response shape {reason}".strip()) from None

    def complete(self, prompt: str, system: str | None = None, json_mode: bool = False,
                 schema: dict | None = None, temperature: float | None = None) -> str:
        key = os.environ.get("GEMINI_API_KEY", "")
        if not key:
            raise GeminiError("GEMINI_API_KEY is not set")
        while True:
            style = STYLES[self._style_i]
            try:
                data = self._send(self._body(prompt, system, json_mode, schema, style, temperature), key)
            except GeminiError as exc:
                # A 400 on a JSON request in auto mode means this REST shape is not accepted: try the next one.
                if (json_mode and self.style == "auto" and exc.http == 400 and self.working_style is None
                        and self._style_i < len(STYLES) - 1):
                    self._style_i += 1
                    continue
                raise
            if json_mode:
                self.working_style = style
            return self._text(data)

    def complete_json(self, prompt: str, system: str | None = None, schema: dict | None = None,
                      temperature: float | None = None) -> Any:
        text = self.complete(prompt, system, json_mode=True, schema=schema, temperature=temperature)
        try:
            return _extract_json(text)
        except ValueError:
            # One repair attempt: the model sometimes truncates or adds prose.
            text = self.complete(prompt + "\n\nYour last reply was not valid JSON. Reply with the JSON only.",
                                 system, json_mode=True, schema=schema, temperature=temperature)
            try:
                return _extract_json(text)
            except ValueError:
                raise GeminiError("model reply was not valid JSON") from None
