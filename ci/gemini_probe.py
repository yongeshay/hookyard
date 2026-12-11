"""Probe the live Gemini REST API with a few tiny calls and report what worked (no key, no response text).

Usage: python ci/gemini_probe.py <out.json>   (needs GEMINI_API_KEY, optional HOOKYARD_GEMINI_MODEL)
Step 1: one plain call per candidate model (2 retries on 503/429) until one answers. Step 2: each JSON output style once on that
model. Also lists model ids that support generateContent. Errors are reported as HTTP code + Google's error status +
the first 160 characters of Google's error message (which never contains the key).
"""
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timezone

sys.path[:0] = ["engine", "."]
from hookyard_engine.config import load_settings  # noqa: E402
from hookyard_engine.registry import get_plugin  # noqa: E402
from plugins.brain.gemini import STYLES, GeminiError  # noqa: E402

PROMPT = 'Reply with a JSON object with exactly two keys: "ok" set to true and "n" set to 3.'
FALLBACK_MODELS = ["gemini-3.5-flash-lite", "gemini-3.7-flash", "gemini-3.6-flash", "gemini-flash-latest",
                   "gemini-3.1-flash-lite", "gemini-3.5-flash"]
KEY = os.environ.get("GEMINI_API_KEY", "")


def list_models() -> list[str]:
    req = urllib.request.Request("https://generativelanguage.googleapis.com/v1beta/models?pageSize=1000",
                                 headers={"x-goog-api-key": KEY})
    with urllib.request.urlopen(req, timeout=30) as resp:
        models = json.loads(resp.read()).get("models", [])
    return sorted(m["name"].removeprefix("models/") for m in models
                  if "generateContent" in m.get("supportedGenerationMethods", []) and "flash" in m["name"])


def attempt(model: str, style: str, json_mode: bool) -> dict:
    os.environ["HOOKYARD_GEMINI_JSON_STYLE"] = style
    os.environ["HOOKYARD_GEMINI_MODEL"] = model
    os.environ["HOOKYARD_LLM_MAX_RETRIES"] = "2"
    os.environ["HOOKYARD_GEMINI_FALLBACK_MODELS"] = "none"  # the probe tests one model at a time
    brain = get_plugin("brain", "gemini", settings=load_settings())
    entry = {"model": model, "style": style, "json": json_mode}
    t = time.time()
    try:
        if json_mode:
            data = brain.complete_json(PROMPT, None, {"type": "object", "properties": {
                "ok": {"type": "boolean"}, "n": {"type": "integer"}}, "required": ["ok", "n"]})
            entry.update(ok=data == {"ok": True, "n": 3}, parsed=isinstance(data, dict))
        else:
            entry.update(ok=bool(brain.complete("Say hello in three words.").strip()))
    except GeminiError as exc:
        entry.update(ok=False, error_class=type(exc).__name__, http=exc.http, api_status=exc.api_status,
                     retry_after_s=exc.retry_after, detail=str(exc)[:200].replace(KEY, "[key]"))
    except Exception as exc:  # noqa: BLE001
        entry.update(ok=False, error_class=type(exc).__name__)
    entry.update(seconds=round(time.time() - t, 1), requests=brain.calls, retries=brain.retries, errors=brain.errors)
    return entry


def main(out: str) -> None:
    configured = load_settings().gemini_model
    result = {"configured_model": configured, "plain_calls": [], "json_calls": [],
              "ts": datetime.now(timezone.utc).isoformat()}
    working = None
    for model in [configured] + [m for m in FALLBACK_MODELS if m != configured]:
        e = attempt(model, STYLES[0], False)
        result["plain_calls"].append(e)
        if e["ok"]:
            working = model
            break
        time.sleep(5)
    result["working_model"] = working
    if working:
        for style in STYLES:
            e = attempt(working, style, True)
            result["json_calls"].append(e)
            time.sleep(5)
    result["ok"] = bool(working) and any(e["ok"] for e in result["json_calls"])
    try:
        result["flash_models_with_generateContent"] = list_models()
    except Exception as exc:  # noqa: BLE001
        result["list_models_error"] = type(exc).__name__
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2, sort_keys=True)
    with open(out + ".model", "w", encoding="utf-8") as fh:  # picked up by the workflow
        fh.write(working or "")
    print(json.dumps({"ok": result["ok"], "working_model": working,
                      "plain": [(e["model"], e["ok"], e.get("http")) for e in result["plain_calls"]],
                      "json": [(e["style"], e["ok"], e.get("http")) for e in result["json_calls"]]}))


if __name__ == "__main__":
    main(sys.argv[1])
