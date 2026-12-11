#!/usr/bin/env python3
"""Reads ci/triggers/voice-ab (or the workflow_dispatch input) for voice-ab.yml and writes the job outputs.
Lines: arms=1,2,3,4,5,6,7,8   publish=yes|no   (lines starting with # are comments)."""
import os
import re
import sys


def parse(text: str, dispatch_arms: str | None = None) -> dict:
    kv = {}
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            kv[k.strip()] = v.strip()
    if dispatch_arms:
        kv["arms"] = dispatch_arms
    arms = sorted({int(x) for x in re.findall(r"[1-8]", kv.get("arms", "1,2,3,4,5,6,7,8"))}) if kv.get("arms") != "none" else []
    join = lambda group: ",".join(str(a) for a in arms if a in group)   # noqa: E731
    return {"arms": ",".join(map(str, arms)), "cb": join({1, 2, 3, 4, 7, 8}), "qwen": join({5, 6}),
            "publish": "yes" if kv.get("publish", "yes") == "yes" else "no",
            "holdback": ",".join(re.findall(r"[1-8]", kv.get("holdback", ""))),      # arms whose MP3 stays off `samples` (its 40 MB limit)
            "raw_run": re.sub(r"[^0-9]", "", kv.get("raw_run", ""))[:15]}              # take the raw reads of this earlier run too


if __name__ == "__main__":
    out = parse(open("ci/triggers/voice-ab").read(), sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] else None)
    with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
        for k, v in out.items():
            fh.write(f"{k}={v}\n")
    print(out)
