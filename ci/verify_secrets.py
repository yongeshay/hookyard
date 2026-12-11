"""Check the three GitHub Actions secrets without ever printing or writing their values.

Writes a JSON file of booleans plus error class names. Usage: python ci/verify_secrets.py <out.json>
Env in: GEMINI_API_KEY, MODAL_TOKEN_ID, MODAL_TOKEN_SECRET (and optional HOOKYARD_GEMINI_MODEL).
"""
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

GEMINI_MODELS_URL = "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1000"
DEFAULT_MODEL = "gemini-3.5-flash-lite"  # keep in step with engine/hookyard_engine/config.py


def local_checks(env) -> dict:
    gid, gsec, gem = env.get("MODAL_TOKEN_ID", ""), env.get("MODAL_TOKEN_SECRET", ""), env.get("GEMINI_API_KEY", "")
    return {
        "gemini_key_present": bool(gem.strip()),
        "modal_token_id_present": bool(gid.strip()),
        "modal_token_secret_present": bool(gsec.strip()),
        "modal_token_id_prefix_ok": gid.startswith("ak-"),
        "modal_token_secret_prefix_ok": gsec.startswith("as-"),
    }


def check_modal(env) -> tuple[bool, str | None]:
    """Lightest authenticated call: `modal app list --json` (the client reads MODAL_TOKEN_* from env).
    Output is discarded; only the exit status is used."""
    try:
        cmd = [shutil.which("modal") or sys.executable] + ([] if shutil.which("modal") else ["-m", "modal"])
        proc = subprocess.run(cmd + ["app", "list", "--json"], env=dict(env),
                              capture_output=True, timeout=120)
    except Exception as exc:  # noqa: BLE001
        return False, type(exc).__name__
    if proc.returncode == 0:
        return True, None
    return False, f"ModalCliExit{proc.returncode}"


def check_gemini(env) -> tuple[bool, str | None, bool, int]:
    """List models. Returns (auth_ok, error_class, configured_model_listed, model_count)."""
    req = urllib.request.Request(GEMINI_MODELS_URL, headers={"x-goog-api-key": env.get("GEMINI_API_KEY", "")})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            names = [m.get("name", "") for m in json.loads(resp.read()).get("models", [])]
    except urllib.error.HTTPError as exc:
        return False, f"HTTPError{exc.code}", False, 0
    except Exception as exc:  # noqa: BLE001
        return False, type(exc).__name__, False, 0
    wanted = "models/" + (env.get("HOOKYARD_GEMINI_MODEL") or DEFAULT_MODEL)
    return True, None, wanted in names, len(names)


def run(env) -> dict:
    checks = local_checks(env)
    errors: dict[str, str] = {}
    counts: dict[str, int] = {}
    if checks["modal_token_id_present"] and checks["modal_token_secret_present"]:
        ok, err = check_modal(env)
    else:
        ok, err = False, "MissingSecret"
    checks["modal_auth_ok"] = ok
    if err:
        errors["modal_auth_ok"] = err
    if checks["gemini_key_present"]:
        ok, err, listed, n = check_gemini(env)
    else:
        ok, err, listed, n = False, "MissingSecret", False, 0
    checks["gemini_auth_ok"] = ok
    checks["gemini_default_model_listed"] = listed
    counts["gemini_models_visible"] = n
    if err:
        errors["gemini_auth_ok"] = err
    required = [k for k in checks if k != "gemini_default_model_listed"]
    return {"checks": checks, "errors": errors, "counts": counts, "ok": all(checks[k] for k in required),
            "commit": env.get("GITHUB_SHA", ""), "ts": datetime.now(timezone.utc).isoformat()}


if __name__ == "__main__":
    result = run(os.environ)
    with open(sys.argv[1], "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2, sort_keys=True)
    # Booleans and error class names only: safe to show in the log.
    print(json.dumps({"checks": result["checks"], "errors": result["errors"], "ok": result["ok"]}, sort_keys=True))
