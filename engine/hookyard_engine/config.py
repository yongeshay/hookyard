"""Settings read from environment variables. Safe defaults: stub plug-ins, sandbox on, $0 cap."""
from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass, field
from typing import Mapping

SLOTS = ("brain", "voice", "avatar", "render", "storage", "publish", "ads", "trends")
DEFAULT_PLUGIN = "stub"
# Verified by a real generateContent call in GitHub Actions on 2026-12-10 (see docs/PROGRESS.md).
# gemini-3.8-flash answered 503 (demand) and then 429 (quota) there. Override with HOOKYARD_GEMINI_MODEL.
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"


def _flag(value: str | None, default: bool) -> bool:
    if value is None or value.strip() == "":
        return default
    return value.strip().lower() not in {"0", "false", "no", "off"}


def _money(value: str | None) -> float:
    """Parse a cost cap. Anything unparseable or negative becomes 0 (fail closed)."""
    try:
        cap = float(value) if value not in (None, "") else 0.0
    except ValueError:
        return 0.0
    return cap if cap > 0 else 0.0


@dataclass(frozen=True)
class Settings:
    sandbox: bool = True
    cost_cap_usd: float = 0.0
    plugins: Mapping[str, str] = field(default_factory=lambda: {s: DEFAULT_PLUGIN for s in SLOTS})
    gemini_model: str = DEFAULT_GEMINI_MODEL
    storage_dir: str = ""

    def plugin_name(self, slot: str) -> str:
        return self.plugins.get(slot, DEFAULT_PLUGIN)


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    env = os.environ if env is None else env
    plugins = {s: (env.get(f"HOOKYARD_{s.upper()}") or DEFAULT_PLUGIN).strip().lower() for s in SLOTS}
    return Settings(
        sandbox=_flag(env.get("HOOKYARD_SANDBOX"), True),
        cost_cap_usd=_money(env.get("HOOKYARD_COST_CAP_USD")),
        plugins=plugins,
        gemini_model=(env.get("HOOKYARD_GEMINI_MODEL") or DEFAULT_GEMINI_MODEL).strip(),
        storage_dir=env.get("HOOKYARD_STORAGE_DIR") or os.path.join(tempfile.gettempdir(), "hookyard-storage"),
    )
