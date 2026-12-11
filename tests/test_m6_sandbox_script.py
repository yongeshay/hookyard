"""The CI sandbox run itself (ci/m6_sandbox.py) must stay green: it exercises the whole M6 loop in sandbox."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def test_m6_sandbox_script_passes(tmp_path):
    if not os.environ.get("DATABASE_URL"):
        pytest.skip("DATABASE_URL not set")
    out = tmp_path / "status.json"
    r = subprocess.run([sys.executable, "-I", str(ROOT / "ci" / "m6_sandbox.py"), str(out)], cwd=ROOT, capture_output=True,
                       text=True, timeout=180, env={**os.environ, "HOOKYARD_SANDBOX": "0"})   # the script forces sandbox on
    status = json.loads(out.read_text())
    assert r.returncode == 0 and status["ok"], status.get("checks_failed")
    assert status["sandbox"] is True and status["network_attempts"] == 0
    assert {"ApprovalRequired", "DisclosureRequired", "DuplicatePost", "OrganicRuleViolation"} <= set(status["error_classes"])
