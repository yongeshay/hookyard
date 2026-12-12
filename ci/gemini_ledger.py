#!/usr/bin/env python3
"""The Gemini speech request ledger, kept between workflow runs on the ci-status branch (status/gemini-ledger.json).

  python ci/gemini_ledger.py restore LEDGER_FILE [--seed YYYY-MM-DD:N]   put the stored ledger at LEDGER_FILE (an empty one when none)
  python ci/gemini_ledger.py push LEDGER_FILE                            store LEDGER_FILE back (ci/push_status.sh)
  python ci/gemini_ledger.py show LEDGER_FILE

The plug-in (plugins/voice/gemini_tts.py, HOOKYARD_GEMINI_LEDGER=LEDGER_FILE) counts every request it sends against the
Pacific-time day and refuses past HOOKYARD_GEMINI_TTS_DAILY (default 8; the free tier is reported to allow about 10).
`--seed 2026-12-12:2` says "2 requests were already used that day by something that did not write to this ledger": it raises
that day's count to 2 if it is lower (and does nothing on any other day). Needs GITHUB_TOKEN and GITHUB_REPOSITORY for
restore and push; the token is never printed.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

PATH = "status/gemini-ledger.json"


def load(p: Path) -> dict:
    try:
        data = json.loads(p.read_text())
    except (OSError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    days = data.get("days")
    if days is None:                    # the first format: {"YYYY-MM-DD": n}
        days = {k: v for k, v in data.items() if re.fullmatch(r"\d{4}-\d\d-\d\d", str(k))}
    return {"days": dict(days), "log": list(data.get("log") or [])}


def restore(dest: Path, seed: str = "") -> dict:
    token, repo = os.environ.get("GITHUB_TOKEN", ""), os.environ.get("GITHUB_REPOSITORY", "")
    data = {"days": {}, "log": []}
    if token and repo:
        with tempfile.TemporaryDirectory() as tmp:
            url = f"https://x-access-token:{token}@github.com/{repo}.git"
            r = subprocess.run(["git", "clone", "--quiet", "--depth", "1", "--branch", "ci-status", url, tmp + "/r"],
                               capture_output=True, text=True)
            if r.returncode == 0 and (Path(tmp) / "r" / PATH).exists():
                data = load(Path(tmp) / "r" / PATH)
            else:
                print("ledger: none stored yet (starting empty)" if r.returncode == 0 else "ledger: ci-status not readable (starting empty)")
    if seed:
        m = re.fullmatch(r"(\d{4}-\d\d-\d\d):(\d{1,2})", seed.strip())
        if not m:
            raise SystemExit("bad --seed (want YYYY-MM-DD:N)")
        day, n = m.group(1), int(m.group(2))
        if int(data["days"].get(day, 0)) < n:
            data["days"][day] = n
            data["log"].append({"day": day, "note": f"seeded to {n}: requests made earlier that day by a run that did not write this ledger"})
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(data, indent=1, sort_keys=True))
    return data


def main(argv: list[str]) -> int:
    if len(argv) < 3 or argv[1] not in ("restore", "push", "show"):
        print(__doc__)
        return 2
    cmd, path = argv[1], Path(argv[2])
    if cmd == "restore":
        seed = argv[argv.index("--seed") + 1] if "--seed" in argv else ""
        data = restore(path, seed)
    elif cmd == "push":
        if not path.exists():
            print("ledger: nothing to push")
            return 0
        here = Path(__file__).resolve().parent
        return subprocess.run([str(here / "push_status.sh"), PATH, str(path)]).returncode
    else:
        data = load(path)
    print("ledger days:", json.dumps(data["days"]), "log entries:", len(data["log"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
