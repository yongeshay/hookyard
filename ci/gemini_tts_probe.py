#!/usr/bin/env python3
"""Lists the speech-generation models the Gemini API offers this key, WITHOUT spending a generation request.
models.list and models.get are metadata calls, not generations. Writes JSON (no key, no response bodies of errors).
Usage: python ci/gemini_tts_probe.py out.json"""
import json
import os
import sys
import urllib.error
import urllib.request

ROOT = "https://generativelanguage.googleapis.com/v1beta"
KEY = os.environ.get("GEMINI_API_KEY", "")


def get(path: str):
    req = urllib.request.Request(f"{ROOT}/{path}", headers={"x-goog-api-key": KEY})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read()).get("error", {})
        except Exception:  # noqa: BLE001
            err = {}
        return e.code, {"status": err.get("status"), "message": str(err.get("message", ""))[:200].replace(KEY, "[key]") if KEY else ""}
    except Exception as e:  # noqa: BLE001
        return 0, {"error": type(e).__name__}


def main() -> int:
    out = {"key_present": bool(KEY), "models": [], "voices": None}
    if not KEY:
        json.dump(out, open(sys.argv[1], "w"), indent=1)
        return 0
    token, allm = "", []
    for _ in range(10):
        code, data = get("models?pageSize=200" + (f"&pageToken={token}" if token else ""))
        out["models_http"] = code
        if code != 200:
            out["models_error"] = data
            break
        allm += data.get("models", [])
        token = data.get("nextPageToken", "")
        if not token:
            break
    out["model_count"] = len(allm)
    for m in allm:
        n = m["name"]
        if any(k in n.lower() for k in ("tts", "speech", "audio", "native")):
            out["models"].append({k: m.get(k) for k in ("name", "displayName", "version", "description", "supportedGenerationMethods",
                                                         "inputTokenLimit", "outputTokenLimit")})
    code, data = get("voices?pageSize=5")
    out["voices"] = {"http": code, "sample": (data if code != 200 else {"keys": list(data)[:5], "first": (data.get("voices") or [None])[0]})}
    json.dump(out, open(sys.argv[1], "w"), indent=1)
    print(json.dumps({k: out[k] for k in ("model_count",)}), [m["name"] for m in out["models"]])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
