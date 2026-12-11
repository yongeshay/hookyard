#!/usr/bin/env python3
"""Reads ci/triggers/voice-ab2 for voice-ab2.yml. Lines: probe=yes|no gemini=none|A|A,B cb=yes|no mos=yes|no publish=yes|no raw_run=<id>."""
import os
import re
import sys


def parse(text: str) -> dict:
    kv = {}
    for line in text.splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            kv[k.strip()] = v.strip()
    gem = kv.get("gemini", "none")
    arms = ",".join(a for a in "AB" if a in gem.upper()) if gem.lower() != "none" else ""
    return {"probe": "yes" if kv.get("probe", "no") == "yes" else "", "gemini": arms, "cb": "yes" if kv.get("cb", "no") == "yes" else "",
            "mos": "yes" if kv.get("mos", "no") == "yes" else "", "publish": "yes" if kv.get("publish", "no") == "yes" else "",
            "finish": "yes" if kv.get("finish", "no") == "yes" else "", "max_requests": re.sub(r"\D", "", kv.get("max_requests", "2")) or "2",
            "raw_run": re.sub(r"[^0-9]", "", kv.get("raw_run", ""))[:15]}


if __name__ == "__main__":
    out = parse(open("ci/triggers/voice-ab2").read())
    with open(os.environ["GITHUB_OUTPUT"], "a") as fh:
        for k, v in out.items():
            fh.write(f"{k}={v}\n")
    print(out)
