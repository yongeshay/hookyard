"""Pick the presenter route per job: Modal when it is configured and this month's Modal budget allows it, otherwise the
free CPU route on the runner (local_musetalk). HOOKYARD_AVATAR=auto.

Before this route existed, a presenter job with no Modal budget parked in `waiting_for_gpu_budget`. With `auto` it is
filmed on the runner instead (slower, $0, runner minutes booked on cost_ledger with a zero amount).

Rules (checked by Creators through `choose_route(conn, cost_cap_usd, presenter)` before casting and before filming):
- Modal only if MODAL_TOKEN_ID and MODAL_TOKEN_SECRET exist, HOOKYARD_MODAL_PAUSED_UNTIL / the `modal_budget` setting do not
  pause it, at least $0.05 of this month's Modal budget is left (hookyard_engine/budgets.py), and the presenter has a
  portrait in the Modal gallery (plugins/avatar/presenters.json).
- HOOKYARD_AVATAR_AUTO=local forces the CPU route; =modal forces Modal (the budget check still applies in Creators).
Without a database connection the route is local (fail closed: never spend Modal credit on a guess).
"""
from __future__ import annotations

import os

from hookyard_engine.slots import Avatar, Media

MIN_MODAL_LEFT_USD = 0.05


class Plugin(Avatar):
    name = "auto"
    renders_mp4 = True

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self._routes: dict[str, Avatar] = {}
        self.route_name = "local_musetalk"
        self.route_reason = "not chosen yet: local by default"

    def _get(self, name: str) -> Avatar:
        if name not in self._routes:
            from hookyard_engine.registry import get_plugin
            self._routes[name] = get_plugin("avatar", name, settings=self.settings, tracker=self.tracker,
                                            recorder=self.recorder)
        return self._routes[name]

    def modal_ok(self, conn, cost_cap_usd: float, presenter: str | None = None) -> tuple[bool, str]:
        force = (os.environ.get("HOOKYARD_AVATAR_AUTO") or "").strip().lower()
        if force == "local":
            return False, "HOOKYARD_AVATAR_AUTO=local"
        if not (os.environ.get("MODAL_TOKEN_ID") and os.environ.get("MODAL_TOKEN_SECRET")):
            return False, "Modal is not configured (no tokens)"
        if conn is None:
            return False, "no database ledger to check the Modal budget"
        from hookyard_engine import budgets
        st = budgets.modal_status(conn, cost_cap_usd)
        if st["exhausted_until"]:
            return False, f"Modal paused until {st['exhausted_until'][:10]}"
        if st["left_ledger_usd"] < MIN_MODAL_LEFT_USD and force != "modal":
            return False, f"Modal budget left ${st['left_ledger_usd']:.2f}"
        if presenter is not None:
            from plugins.avatar.modal_presenter import load_gallery
            if presenter not in {p["id"] for p in load_gallery()["presenters"]}:
                return False, f"presenter {presenter} has no portrait in the Modal gallery"
        return True, "Modal configured and within budget"

    def choose_route(self, conn, cost_cap_usd: float = 0.0, presenter: str | None = None) -> Avatar:
        ok, why = self.modal_ok(conn, cost_cap_usd, presenter)
        self.route_name, self.route_reason = ("modal_presenter" if ok else "local_musetalk"), why
        return self._get(self.route_name)

    # ------------------------------------------------------------------ delegation (route chosen by Creators first)
    @property
    def route(self) -> Avatar:
        return self._get(self.route_name)

    @property
    def paid(self) -> bool:            # type: ignore[override]
        return self.route_name == "modal_presenter"

    def list_avatars(self) -> list[dict]:
        return self.route.list_avatars()

    def engine(self) -> str:
        r = self.route
        return r.engine() if hasattr(r, "engine") else r.name

    def render(self, avatar_id: str, audio: Media, script: str) -> Media:
        return self.route.render(avatar_id, audio, script)

    def render_many(self, avatar_id, jobs, on_done=None):
        return self.route.render_many(avatar_id, jobs, on_done=on_done)

    def estimate_usd(self, footage_s):
        return self.route.estimate_usd(footage_s)

    def usage(self):
        return self.route.usage()

    def sync_score(self, mp4: bytes):
        return self.route.sync_score(mp4)
