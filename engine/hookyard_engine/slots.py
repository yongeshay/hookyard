"""One abstract interface per plug-in slot, plus the shared Plugin base class.

Safety is built into the base classes so a plug-in cannot forget it:
- Paid plug-ins call `self.paid_call(estimate_usd, fn)`; with a $0 cap it always refuses.
- Publish and Ads expose template methods that check sandbox mode first. Only the
  underscore methods (`_publish_live`, ...) touch the outside world, and they are
  unreachable while HOOKYARD_SANDBOX is on.
"""
from __future__ import annotations

import hashlib
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable

from .config import Settings, load_settings
from .safety import CostCapExceeded, CostTracker, SandboxRecorder, SandboxRefused


@dataclass
class Media:
    data: bytes
    duration_s: float
    mime: str = "application/octet-stream"
    # Extra facts about the media, e.g. {"words": [...]} for voice, {"ai_generated_presenter": True} for footage
    meta: dict = field(default_factory=dict)


class Plugin(ABC):
    slot: str = ""
    name: str = ""
    paid: bool = False  # True for anything that costs money per call

    def __init__(self, settings: Settings | None = None, tracker: CostTracker | None = None,
                 recorder: SandboxRecorder | None = None):
        self.settings = settings or load_settings()
        self.tracker = tracker or CostTracker()
        self.recorder = recorder or SandboxRecorder()

    # --- cost cap -------------------------------------------------------
    def check_cost(self, estimate_usd: float) -> None:
        cap = self.settings.cost_cap_usd
        if self.paid and cap <= 0:
            raise CostCapExceeded(f"{self.slot}/{self.name} is paid and HOOKYARD_COST_CAP_USD is 0")
        if estimate_usd > 0 and (cap <= 0 or self.tracker.spent_usd + estimate_usd > cap):
            raise CostCapExceeded(f"{self.slot}/{self.name}: ${estimate_usd:.2f} would exceed the cap of ${cap:.2f}")

    def paid_call(self, estimate_usd: float, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Check the cap, run the call, then record the spend."""
        self.check_cost(estimate_usd)
        result = fn(*args, **kwargs)
        if estimate_usd > 0:
            self.tracker.record(self.slot, self.name, estimate_usd)
        return result

    def require_modal_budget(self, estimate_usd: float, what: str = "") -> None:
        """Modal credit plug-ins call this before every remote call (see budgets.check_modal)."""
        from . import budgets
        budgets.check_modal(self.tracker.conn, self.settings.cost_cap_usd, estimate_usd,
                            what or f"{self.slot}/{self.name}")

    # --- sandbox --------------------------------------------------------
    def require_live(self, action: str, payload: dict) -> None:
        """Call before any real-world side effect. In sandbox: record it and refuse."""
        if self.settings.sandbox:
            self.recorder.record(self.slot, self.name, action, payload)
            raise SandboxRefused(f"{self.slot}/{self.name}.{action} refused: sandbox is on")


class Brain(Plugin):
    """The writing brain. `brief` is the brand kit: product, description, audience, brand_voice, reviews.

    Batch methods exist so a whole run needs only a handful of LLM calls (50 hooks in one or two calls).
    Only generate_hooks, write_script and complete are required; the rest default to "not supported" so
    that a brain without a reviewer fails closed (nothing gets approved by an absent reviewer).
    """
    slot = "brain"

    @abstractmethod
    def complete(self, prompt: str, system: str | None = None) -> str: ...

    @abstractmethod
    def generate_hooks(self, brief: dict, n: int, allowed_claims: list[str], angles: list[str] | None = None,
                       avoid: list[str] | None = None, trend_hints: list[str] | None = None) -> list[dict]:
        """Return up to n dicts: {"text", "angle", "claims": [str]}. `avoid` = hooks already written."""

    @abstractmethod
    def write_script(self, hook: str, brief: dict, allowed_claims: list[str]) -> dict:
        """Return {"body": str, "claims": [str]} in presenter voice."""

    def write_scripts(self, items: list[dict], brief: dict, allowed_claims: list[str]) -> dict[int, dict]:
        """items: [{"id", "angle", "hook"}] -> {id: {"body", "cta", "claims"}} (body and cta follow the hook)."""
        out = {}
        for it in items:
            s = self.write_script(it["hook"], brief, allowed_claims)
            out[it["id"]] = {"body": s["body"], "cta": s.get("cta", ""), "claims": s.get("claims", [])}
        return out

    def review_claims(self, items: list[dict], brief: dict, allowed_claims: list[str]) -> dict[int, dict]:
        """Second-stage claims review. items: [{"id", "kind", "text", "verified_review_quote": bool}]
        -> {id: {"ok": bool, "reasons": [str]}}. An id missing from the answer counts as not reviewed."""
        raise NotImplementedError(f"brain {self.name!r} has no claims reviewer")

    def rewrite_hooks(self, items: list[dict], brief: dict, allowed_claims: list[str]) -> dict[int, dict]:
        """items: [{"id", "angle", "text", "reasons"}] -> {id: {"text", "claims"}}. One attempt, no loop."""
        raise NotImplementedError(f"brain {self.name!r} cannot rewrite hooks")

    def rewrite_scripts(self, items: list[dict], brief: dict, allowed_claims: list[str]) -> dict[int, dict]:
        """items: [{"id", "angle", "hook", "body", "cta", "reasons"}] -> {id: {"body", "cta", "claims"}}."""
        raise NotImplementedError(f"brain {self.name!r} cannot rewrite scripts")


class Voice(Plugin):
    slot = "voice"

    @abstractmethod
    def synthesize(self, text: str, voice_id: str | None = None) -> Media:
        """WAV (or stub bytes). `meta["words"]` = [{"word", "start", "end"}] when the engine gives timings."""

    @abstractmethod
    def list_voices(self) -> list[dict]:
        """[{"id", "name", "group": "woman"|"man"|None}]"""

    def cast_voice(self, presenter_id: str, voice_group: str | None = None) -> dict:
        """Voice caster: the same presenter always gets the same voice."""
        from .casting import cast_voice
        return cast_voice(str(presenter_id), self.list_voices(), voice_group)


class Avatar(Plugin):
    slot = "avatar"

    @abstractmethod
    def list_avatars(self) -> list[dict]:
        """[{"id", "name", "voice_group"?}] synthetic faces only."""

    @abstractmethod
    def render(self, avatar_id: str, audio: Media, script: str) -> Media: ...

    # True when render() returns a real mp4 that the edit stage can cut (the stub returns placeholder bytes).
    renders_mp4: bool = False

    def render_many(self, avatar_id: str, jobs: list[tuple[str, Media, str]], on_done=None) -> dict[str, Media]:
        """Several clips of one presenter: [(key, audio, text)] -> {key: footage}. Remote plug-ins override this to
        keep one warm container busy; `on_done(key, media)` is called as each clip arrives (store it, heartbeat)."""
        out = {}
        for key, audio, text in jobs:
            out[key] = self.render(avatar_id, audio, text)
            if on_done:
                on_done(key, out[key])
        return out

    def estimate_usd(self, footage_s: list[float]) -> float:
        """Estimated cost of rendering clips of these lengths. Free plug-ins: 0."""
        return 0.0

    def usage(self) -> list[dict]:
        """Remote container time used so far by this plug-in instance: [{"seconds", "usd", "what"}]."""
        return []

    def sync_score(self, mp4: bytes) -> dict | None:
        """Optional lip-sync score of a rendered clip (None when the plug-in has no scorer)."""
        return None


class Render(Plugin):
    slot = "render"

    @abstractmethod
    def compose(self, footage: Media, audio: Media, captions: str, music: str | None = None) -> Media:
        """Finished 9:16 video."""

    @abstractmethod
    def swap_hook(self, base: Media, hook_text: str, label: str) -> Media:
        """New version of `base` with a different first 3 seconds."""


class Storage(Plugin):
    slot = "storage"

    @abstractmethod
    def put(self, key: str, data: bytes) -> str:
        """Store bytes, return a URI."""

    @abstractmethod
    def get(self, key: str) -> bytes: ...

    @abstractmethod
    def exists(self, key: str) -> bool: ...

    def key_from_uri(self, uri: str) -> str:
        """The storage key behind a URI that put() returned. Default: the part after `scheme://` (stub://<key>)."""
        return uri.split("://", 1)[-1]

    def read_uri(self, uri: str) -> bytes:
        """Bytes of a URI that put() returned (or of a plain key). Departments pass URIs between stages."""
        return self.get(self.key_from_uri(uri))

    def media_key(self, key: str) -> str:
        """What a video or variant row stores as `meta.media_key`: where the finished file can be found. Default: the
        storage key itself; `repo_samples` points at the file's path on the samples branch."""
        return key


class Trends(Plugin):
    slot = "trends"

    @abstractmethod
    def fetch(self, profile: dict, limit: int = 40, brief: dict | None = None) -> list[dict]:
        """Rows: {"kind": format|hook|sound|ad, "title", "source", "evidence" (a link, or "seed"),
        "evidence_url", "observed" (numbers from a real source, else None), "score", "data"}."""

    def available(self) -> bool:
        """False when the source needs a key or approval that is not configured."""
        return True

    def status(self) -> dict[str, str]:
        """{source_name: "ok: 12 rows" | "inactive: no key" | "error: HTTPError"} from the last fetch."""
        return {}


class Publish(Plugin):
    slot = "publish"
    PLATFORMS = ("tiktok", "reels", "shorts")

    def publish(self, video_uri: str, platform: str, caption: str, ai_label: bool = True) -> dict:
        payload = {"video_uri": video_uri, "platform": platform, "caption": caption, "ai_label": ai_label}
        if self.settings.sandbox:
            self.recorder.record(self.slot, self.name, "publish", payload)
            return {"state": "sandboxed", "external_id": None}
        return self._publish_live(**payload)

    @abstractmethod
    def _publish_live(self, video_uri: str, platform: str, caption: str, ai_label: bool) -> dict: ...


class Ads(Plugin):
    slot = "ads"

    def upload_ad(self, video_uri: str, platform: str, budget_usd: float) -> dict:
        payload = {"video_uri": video_uri, "platform": platform, "budget_usd": budget_usd}
        if self.settings.sandbox:
            self.recorder.record(self.slot, self.name, "upload_ad", payload)
            return {"state": "sandboxed", "external_id": "sandbox-" + hashlib.sha256(f"{video_uri}|{platform}".encode()).hexdigest()[:12]}
        return self._upload_ad_live(**payload)

    def move_budget(self, external_id: str, new_budget_usd: float) -> dict:
        payload = {"external_id": external_id, "new_budget_usd": new_budget_usd}
        if self.settings.sandbox:
            self.recorder.record(self.slot, self.name, "move_budget", payload)
            return {"state": "sandboxed"}
        return self._move_budget_live(**payload)

    def fetch_stats(self, external_id: str) -> dict:
        """{"hold_3s": float, "ctr": float}. In sandbox this reads recorded stats, never the live API."""
        if self.settings.sandbox:
            return self._recorded_stats(external_id)
        return self._fetch_stats_live(external_id)

    @abstractmethod
    def _recorded_stats(self, external_id: str) -> dict: ...

    @abstractmethod
    def _upload_ad_live(self, video_uri: str, platform: str, budget_usd: float) -> dict: ...

    @abstractmethod
    def _move_budget_live(self, external_id: str, new_budget_usd: float) -> dict: ...

    @abstractmethod
    def _fetch_stats_live(self, external_id: str) -> dict: ...


SLOT_INTERFACES: dict[str, type[Plugin]] = {
    "brain": Brain, "voice": Voice, "avatar": Avatar, "render": Render,
    "storage": Storage, "publish": Publish, "ads": Ads, "trends": Trends,
}
