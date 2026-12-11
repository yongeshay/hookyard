"""Picks a plug-in implementation per slot from config, e.g. HOOKYARD_BRAIN=gemini.

Convention: `plugins/<slot>/<name>.py` defines a class called `Plugin` that implements the slot interface.
"""
from __future__ import annotations

import importlib

from .config import Settings, load_settings
from .safety import CostTracker, SandboxRecorder
from .slots import SLOT_INTERFACES, Plugin


class PluginError(Exception):
    pass


def get_plugin(slot: str, name: str | None = None, settings: Settings | None = None,
               tracker: CostTracker | None = None, recorder: SandboxRecorder | None = None) -> Plugin:
    if slot not in SLOT_INTERFACES:
        raise PluginError(f"unknown slot {slot!r}")
    settings = settings or load_settings()
    name = (name or settings.plugin_name(slot)).lower()
    if not name.isidentifier():
        raise PluginError(f"bad plug-in name {name!r}")
    try:
        module = importlib.import_module(f"plugins.{slot}.{name}")
    except ModuleNotFoundError as exc:
        if exc.name and exc.name.startswith(f"plugins.{slot}"):
            raise PluginError(f"no plug-in {name!r} for slot {slot!r}") from exc
        raise
    cls = getattr(module, "Plugin", None)
    if cls is None or not (isinstance(cls, type) and issubclass(cls, SLOT_INTERFACES[slot])):
        raise PluginError(f"plugins.{slot}.{name} must define Plugin({SLOT_INTERFACES[slot].__name__})")
    return cls(settings=settings, tracker=tracker, recorder=recorder)


class PluginSet:
    """Lazily loads one plug-in per slot, all sharing one cost tracker and sandbox recorder."""

    def __init__(self, settings: Settings | None = None):
        self.settings = settings or load_settings()
        self.tracker = CostTracker()
        self.recorder = SandboxRecorder()
        self._cache: dict[str, Plugin] = {}

    def get(self, slot: str) -> Plugin:
        if slot not in self._cache:
            self._cache[slot] = get_plugin(slot, settings=self.settings, tracker=self.tracker, recorder=self.recorder)
        return self._cache[slot]

    def __getattr__(self, slot: str) -> Plugin:
        if slot in SLOT_INTERFACES:
            return self.get(slot)
        raise AttributeError(slot)
