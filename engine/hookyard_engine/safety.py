"""Sandbox recorder and cost tracker shared by plug-ins."""
from __future__ import annotations

import json
import os
import threading

from . import clock


class SandboxRefused(Exception):
    """A live call was attempted while HOOKYARD_SANDBOX is on."""


class CostCapExceeded(Exception):
    """A paid call would break HOOKYARD_COST_CAP_USD (or the cap is 0)."""


class SandboxRecorder:
    """Keeps a list of what live calls would have done. Optionally mirrors to a JSONL file."""

    def __init__(self, path: str | None = None):
        self.entries: list[dict] = []
        self.path = path or os.environ.get("HOOKYARD_SANDBOX_LOG") or None
        self._lock = threading.Lock()

    def record(self, slot: str, plugin: str, action: str, payload: dict) -> dict:
        entry = {
            "ts": clock.now().isoformat(),
            "slot": slot,
            "plugin": plugin,
            "action": action,
            "payload": payload,
            "executed": False,
        }
        with self._lock:
            self.entries.append(entry)
            if self.path:
                with open(self.path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps(entry, default=str) + "\n")
        return entry


class CostTracker:
    """In-process running total of paid spend. The DB cost_ledger is written by the caller."""

    def __init__(self):
        self.spent_usd = 0.0
        self.entries: list[dict] = []
        self.conn = None    # database connection for ledger-based limits (set by the worker; None = cannot check)

    def record(self, slot: str, plugin: str, amount_usd: float, note: str = "") -> None:
        self.spent_usd += amount_usd
        self.entries.append({"slot": slot, "plugin": plugin, "amount_usd": amount_usd, "note": note})
