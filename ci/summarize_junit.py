"""Turn a pytest junit.xml into the small JSON we publish: booleans, counts and the names of failed tests (max 20).

Usage: python ci/summarize_junit.py junit.xml <branch> <sha> <out.json>
"""
import json
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

MAX_FAILED_NAMES = 20      # names of failed tests in the published JSON, so a red run can be diagnosed from ci-status


def summarize(junit_path: str) -> dict:
    root = ET.parse(junit_path).getroot()
    suites = [root] if root.tag == "testsuite" else list(root.iter("testsuite"))
    total = sum(int(s.get("tests", 0)) for s in suites)
    failed = sum(int(s.get("failures", 0)) + int(s.get("errors", 0)) for s in suites)
    skipped = sum(int(s.get("skipped", 0)) for s in suites)
    names = []
    for case in root.iter("testcase"):
        if case.find("failure") is not None or case.find("error") is not None:
            cls = case.get("classname") or ""
            names.append(f"{cls}::{case.get('name')}" if cls else str(case.get("name")))
    return {"passed": total - failed - skipped, "failed": failed, "skipped": skipped, "total": total,
            "ok": total > 0 and failed == 0, "failed_tests": names[:MAX_FAILED_NAMES],
            "failed_tests_more": max(0, len(names) - MAX_FAILED_NAMES)}


def main(argv: list[str]) -> None:
    junit, branch, sha, out = argv[1:5]
    try:
        result = summarize(junit)
    except (OSError, ET.ParseError):  # pytest never produced a report (e.g. crashed on import)
        result = {"passed": 0, "failed": 0, "skipped": 0, "total": 0, "ok": False, "error": "no_junit_report"}
    result.update({"branch": branch, "commit": sha, "ts": datetime.now(timezone.utc).isoformat()})
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2, sort_keys=True)


if __name__ == "__main__":
    main(sys.argv)
