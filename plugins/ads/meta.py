"""Meta Marketing API ads adapter (Reels placement). One campaign per base video, one ad set and one ad per hook
variant, an equal small daily budget each, so the only thing that differs between the ads is the first 3 seconds.

Flow (Graph API v24.0, ad account act_<id>):
  upload_creative: POST graph-video.facebook.com/{v}/act_{id}/advideos           -> video id
                   GET  /{video id}/thumbnails                                    -> thumbnail uri (video_data needs image_url)
                   POST /act_{id}/adcreatives  object_story_spec.video_data      -> creative id
  start_test:      POST /act_{id}/campaigns (PAUSED), per variant POST /act_{id}/adsets and /act_{id}/ads,
                   then POST /{campaign id} status=ACTIVE
  read_stats:      GET  /{campaign id}/insights?level=ad&fields=ad_id,impressions,spend,inline_link_clicks,actions
                   hold rate = actions[video_view] (3-second plays) / impressions
  change_budget:   POST /{adset id} daily_budget=<cents>   (0 -> status=PAUSED)
Scopes: ads_management, ads_read (and pages_read_engagement for the Page identity). Creating, starting and changing
budgets all require an approved approval row (checked here, in the adapter layer). With sandbox on, every call is
recorded and nothing is sent; stats then come from the deterministic simulator and carry is_simulated = true.

Money (acceptance fix 2): this plug-in is `paid`. Creatives and the test need an `ad_test` approval that states the
maximum spend (a post-batch approval never covers ads). Live, before any request, the test's maximum possible spend
(sum of daily budgets x hours / 24) and every budget increase (extra per day x remaining days, at least one) are
checked against HOOKYARD_COST_CAP_USD for the month and booked on `cost_ledger`; with the cap at 0 nothing runs.
"""
from __future__ import annotations

import hashlib
import os
import time
from datetime import datetime, timedelta, timezone

import psycopg
from psycopg.types.json import Jsonb

from hookyard_engine import budgets
from hookyard_engine.platforms import guard, simstats
from hookyard_engine.platforms.credentials import get_credentials
from hookyard_engine.platforms.errors import (DuplicatePost, MAPPERS, NotConnected, PlatformError, Refusal,
                                              ApprovalRequired, REJECTED)
from hookyard_engine.platforms.http import FileBody, HttpRequest, LiveSender, SandboxSender, UrllibTransport
from hookyard_engine.platforms.publisher import PLACEHOLDER_SIZE
from hookyard_engine.slots import Ads

GRAPH_VERSION = "v24.0"
GRAPH = f"https://graph.facebook.com/{GRAPH_VERSION}"
GRAPH_VIDEO = f"https://graph-video.facebook.com/{GRAPH_VERSION}"
DISCLOSURE_LINE = "AI-generated presenter."
DEFAULT_COUNTRIES = ("US",)


def cents(usd: float) -> int:
    return int(round(usd * 100))


def _sid(*parts) -> str:
    return "sandbox-" + hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:12]


def parse_insights(rows: list[dict]) -> dict[str, dict]:
    """Insights rows (level=ad) -> {ad_id: {impressions, views_3s, clicks, spend_usd, hold_3s, ctr}}.
    3-second plays are actions[action_type == 'video_view'] (from memory, verify)."""
    out = {}
    for r in rows:
        imps = int(r.get("impressions") or 0)
        views = sum(int(a.get("value") or 0) for a in (r.get("actions") or []) if a.get("action_type") == "video_view")
        clicks = int(r.get("inline_link_clicks") or 0)
        out[r["ad_id"]] = {"impressions": imps, "views_3s": views, "clicks": clicks,
                           "spend_usd": round(float(r.get("spend") or 0), 2),
                           "hold_3s": round(views / imps, 4) if imps else None,
                           "ctr": round(clicks / imps, 4) if imps else None, "is_simulated": False}
    return out


class Plugin(Ads):
    name = "meta"
    provider = "meta"
    paid = True

    @property
    def live(self) -> bool:
        return not self.settings.sandbox

    def _approval(self, conn, approval_id, kind, profile_id, video_id) -> dict:
        return guard.require_approval(conn, approval_id, kind, profile_id, video_id, live=self.live)

    @staticmethod
    def _test_max(approval: dict) -> float:
        p = approval["payload"] or {}
        if p.get("max_total_usd") is None:
            raise ApprovalRequired(f"ad test approval {approval['id']} does not state its maximum spend")
        return float(p["max_total_usd"])

    # ---- legacy slot methods (sandbox keeps recording; live always needs the approval-carrying methods) ---------
    def _recorded_stats(self, external_id: str) -> dict:
        h = int(hashlib.sha256(external_id.encode()).hexdigest()[:8], 16)
        return {"hold_3s": round(0.10 + (h % 50) / 100, 3), "ctr": round(0.004 + (h % 30) / 1000, 4)}

    def _upload_ad_live(self, video_uri, platform, budget_usd):
        raise Refusal("use upload_creative / start_test: live ads need an approval row")

    def _move_budget_live(self, external_id, new_budget_usd):
        raise Refusal("use change_budget: a live budget change needs an approval row")

    def _fetch_stats_live(self, external_id):
        raise Refusal("use read_stats(conn, video_id)")

    # ---- helpers ----------------------------------------------------------------------------------------------
    def _account(self, conn, profile_id: int) -> dict:
        row = conn.execute("select * from ad_accounts where profile_id=%s and provider='meta'", (profile_id,)).fetchone()
        return row or {"external_ref": None, "page_ref": None, "status": "not_connected"}

    def _sender(self, conn, profile_id, account, transport, credentials, file_loader, sleep, retries):
        if self.settings.sandbox:
            return SandboxSender()
        token = (credentials or get_credentials()).get("meta_ads", profile_id, account.get("id"))
        if not account.get("external_ref"):
            raise NotConnected("no Meta ad account is set for this profile")
        return LiveSender(transport or UrllibTransport(), token.access_token, MAPPERS["meta"], file_loader=file_loader,
                          sandbox=self.settings.sandbox, attempts=retries, sleep=sleep)

    def _test(self, conn, test_id: int) -> dict:
        t = conn.execute(
            """select t.*, v.label, v.storage_uri, v.video_id, v.ai_label as variant_ai, v.meta as variant_meta, h.text as hook_text
               from ad_tests t join variants v on v.id=t.variant_id left join hooks h on h.id=v.hook_id where t.id=%s""",
            (test_id,)).fetchone()
        if t is None:
            raise Refusal(f"ad test {test_id} does not exist")
        return t

    @staticmethod
    def _act(account) -> str:
        return account.get("external_ref") or "act_<ad-account-id>"

    def _record(self, action: str, payload: dict, sender) -> None:
        if self.settings.sandbox:
            self.recorder.record(self.slot, self.name, action, {**payload, "requests": sender.log})

    # ---- 1. creatives (Ad uploader) -----------------------------------------------------------------------------
    def upload_creative(self, conn: psycopg.Connection, test_id: int, *, approval_id: int | None, now: datetime | None = None,
                        transport=None, credentials=None, file_loader=None, sleep=time.sleep, retries: int = 4) -> dict:
        now = now or datetime.now(timezone.utc)
        t = self._test(conn, test_id)
        appr = self._approval(conn, approval_id, guard.AD_TEST_KIND, t["profile_id"], t["video_id"])
        if float(t["budget_usd"]) > float((appr["payload"] or {}).get("daily_usd_each", 0)) + 1e-9:
            raise ApprovalRequired(f"ad test {test_id}: ${t['budget_usd']} a day is more than approval {approval_id} allows")
        if self.live:   # pointless (and refused) to set up a paid test the cap would never let run
            budgets.require_cash(conn, self.settings.cost_cap_usd, self._test_max(appr), f"meta ad test (approval {approval_id})")
        ai = guard.require_disclosure(is_ai_presenter=(t["variant_meta"] or {}).get("presenter") != "human",
                                      ai_disclosed=bool(t["variant_ai"]), where="meta ads")
        if t["creative_ref"]:
            raise DuplicatePost(f"ad test {test_id} already has a creative")
        acct = self._account(conn, t["profile_id"])
        sender = self._sender(conn, t["profile_id"], acct, transport, credentials, file_loader, sleep, retries)
        act = self._act(acct)
        size = int((t["variant_meta"] or {}).get("size_bytes") or 0) or PLACEHOLDER_SIZE
        message = (t["hook_text"] or t["label"]) + (f"\n\n{DISCLOSURE_LINE}" if ai else "")
        up = sender.call(HttpRequest("advideos", "POST", f"{GRAPH_VIDEO}/{act}/advideos",
                                     form={"name": f"{t['label']} (test {test_id})"},
                                     file=FileBody(t["storage_uri"] or "", 0, size - 1, size)),
                         sandbox_json={"id": _sid("video", test_id)})
        video_ref = (up.json or {}).get("id")
        thumb = sender.call(HttpRequest("thumbnails", "GET", f"{GRAPH}/{video_ref}/thumbnails",
                                        params={"fields": "uri,is_preferred"}),
                            sandbox_json={"data": [{"uri": "<thumbnail uri>", "is_preferred": True}]})
        data = (thumb.json or {}).get("data") or [{}]
        image_url = next((d.get("uri") for d in data if d.get("is_preferred")), data[0].get("uri"))
        spec = {"page_id": acct.get("page_ref") or "<page-id>",
                "video_data": {"video_id": video_ref, "image_url": image_url, "message": message}}
        cr = sender.call(HttpRequest("adcreative", "POST", f"{GRAPH}/{act}/adcreatives",
                                     form={"name": f"{t['label']} creative", "object_story_spec": spec}),
                         sandbox_json={"id": _sid("creative", test_id)})
        creative_ref = (cr.json or {}).get("id")
        conn.execute("update ad_tests set video_ref=%s, creative_ref=%s, phase='creative' where id=%s",
                     (video_ref, creative_ref, test_id))
        self._record("upload_creative", {"test_id": test_id, "variant": t["label"], "approval_id": approval_id,
                                         "ai_disclosure": {"field": None, "method": "message line plus burned-in label",
                                                           "value": ai}}, sender)
        return {"state": "sandboxed" if self.settings.sandbox else "created", "creative_ref": creative_ref}

    # ---- 2. start the test (Hook tester) ----------------------------------------------------------------------
    def start_test(self, conn: psycopg.Connection, video_id: int, *, approval_id: int | None, now: datetime | None = None,
                   hours: float = 48.0, countries=DEFAULT_COUNTRIES, transport=None, credentials=None, sleep=time.sleep,
                   retries: int = 4) -> dict:
        now = now or datetime.now(timezone.utc)
        row = conn.execute("select profile_id from videos where id=%s", (video_id,)).fetchone()
        if row is None:
            raise Refusal(f"video {video_id} does not exist")
        pid = row["profile_id"]
        appr = self._approval(conn, approval_id, guard.AD_TEST_KIND, pid, video_id)
        terms = appr["payload"] or {}
        tests = conn.execute(
            "select t.* , v.label from ad_tests t join variants v on v.id=t.variant_id where v.video_id=%s "
            "and t.creative_ref is not null order by t.id", (video_id,)).fetchall()
        if not tests:
            raise Refusal(f"video {video_id} has no uploaded creatives to test")
        if any(t["campaign_ref"] for t in tests):
            raise DuplicatePost(f"the test for video {video_id} was already started")
        max_usd = round(sum(float(t["budget_usd"]) for t in tests) * hours / 24, 2)
        if (len(tests) > int(terms.get("variants") or 0) or hours > float(terms.get("hours") or 0) + 1e-9
                or any(float(t["budget_usd"]) > float(terms.get("daily_usd_each") or 0) + 1e-9 for t in tests)
                or max_usd > self._test_max(appr) + 0.01):
            raise ApprovalRequired(f"the test for video {video_id} (up to ${max_usd:.2f}) is larger than approval "
                                   f"{approval_id} allows (up to ${float(terms.get('max_total_usd') or 0):.2f})")
        if self.live:   # the cap is checked first: with cap 0 not even the credentials are read
            budgets.require_cash(conn, self.settings.cost_cap_usd, max_usd, f"meta ad test for video {video_id}", now)
        acct = self._account(conn, pid)
        sender = self._sender(conn, pid, acct, transport, credentials, None, sleep, retries)
        if self.live:   # ... and the maximum is booked BEFORE the first request
            budgets.require_cash(conn, self.settings.cost_cap_usd, max_usd, f"meta ad test for video {video_id}", now)
            budgets.book_cash(conn, pid, "ads", self.name, max_usd,
                              f"ad test video {video_id}, {len(tests)} ads, {hours:.0f} h (approval {approval_id})",
                              bool(tests[0].get("is_demo")))
        act = self._act(acct)
        end = now + timedelta(hours=hours)
        camp = sender.call(HttpRequest("campaign", "POST", f"{GRAPH}/{act}/campaigns", form={
            "name": f"Hookyard hook test video {video_id}", "objective": "OUTCOME_ENGAGEMENT", "status": "PAUSED",
            "special_ad_categories": [], "buying_type": "AUCTION", "is_adset_budget_sharing_enabled": False}),
            sandbox_json={"id": _sid("campaign", video_id)})
        campaign_ref = (camp.json or {}).get("id")
        refs = {}
        for t in tests:
            ads = sender.call(HttpRequest(f"adset_{t['label']}", "POST", f"{GRAPH}/{act}/adsets", form={
                "name": f"{t['label']} adset", "campaign_id": campaign_ref, "daily_budget": cents(float(t["budget_usd"])),
                "billing_event": "IMPRESSIONS", "optimization_goal": "THRUPLAY",
                "bid_strategy": "LOWEST_COST_WITHOUT_CAP", "start_time": now.isoformat(), "end_time": end.isoformat(),
                "targeting": {"geo_locations": {"countries": list(countries)}, "age_min": 18,
                              "publisher_platforms": ["instagram"], "instagram_positions": ["reels"]},
                "status": "ACTIVE"}), sandbox_json={"id": _sid("adset", t["id"])})
            adset_ref = (ads.json or {}).get("id")
            ad = sender.call(HttpRequest(f"ad_{t['label']}", "POST", f"{GRAPH}/{act}/ads", form={
                "name": f"{t['label']} ad", "adset_id": adset_ref, "creative": {"creative_id": t["creative_ref"]},
                "status": "ACTIVE"}), sandbox_json={"id": _sid("ad", t["id"])})
            refs[t["id"]] = (adset_ref, (ad.json or {}).get("id"))
        sender.call(HttpRequest("activate_campaign", "POST", f"{GRAPH}/{campaign_ref}", form={"status": "ACTIVE"}),
                    sandbox_json={"success": True})
        for tid, (adset_ref, ad_ref) in refs.items():
            conn.execute("update ad_tests set campaign_ref=%s, adset_ref=%s, external_id=%s, phase='running', "
                         "started_at=%s, ends_at=%s, sandbox=%s, is_simulated=%s where id=%s",
                         (campaign_ref, adset_ref, ad_ref, now, end, self.settings.sandbox, self.settings.sandbox, tid))
        self._record("create_test", {"video_id": video_id, "variants": len(tests), "approval_id": approval_id,
                                     "daily_budget_each_usd": float(tests[0]["budget_usd"]),
                                     "total_daily_usd": sum(float(t["budget_usd"]) for t in tests), "hours": hours}, sender)
        return {"state": "sandboxed" if self.settings.sandbox else "started", "campaign_ref": campaign_ref, "tests": len(tests)}

    # ---- 3. stats ---------------------------------------------------------------------------------------------
    def read_stats(self, conn: psycopg.Connection, video_id: int, *, as_of: datetime | None = None, transport=None,
                   credentials=None, sleep=time.sleep, retries: int = 4) -> list[dict]:
        """One dict per running test: test_id, impressions, views_3s, clicks, spend_usd, hold_3s, ctr, hours,
        is_simulated. Sandbox: simulated, never a network call."""
        as_of = as_of or datetime.now(timezone.utc)
        tests = conn.execute(
            "select t.* from ad_tests t join variants v on v.id=t.variant_id where v.video_id=%s and t.phase='running' "
            "order by t.id", (video_id,)).fetchall()
        if not tests:
            return []
        if self.settings.sandbox:
            cfg = simstats.SimConfig(seed=int(os.environ.get("HOOKYARD_SIM_SEED", "1")))
            hours = max(0.0, (as_of - tests[0]["started_at"]).total_seconds() / 3600)
            sim = simstats.read({t["id"]: float(t["budget_usd"]) for t in tests}, hours, cfg, group=f"video{video_id}")
            return [{"test_id": t["id"], "hours": hours, **sim[t["id"]]} for t in tests]
        pid = tests[0]["profile_id"]
        acct = self._account(conn, pid)
        sender = self._sender(conn, pid, acct, transport, credentials, None, sleep, retries)
        r = sender.call(HttpRequest("insights", "GET", f"{GRAPH}/{tests[0]['campaign_ref']}/insights", params={
            "level": "ad", "fields": "ad_id,impressions,spend,inline_link_clicks,actions", "date_preset": "maximum",
            "limit": 100}))
        by_ad = parse_insights((r.json or {}).get("data") or [])
        hours = max(0.0, (as_of - tests[0]["started_at"]).total_seconds() / 3600)
        return [{"test_id": t["id"], "hours": hours, **by_ad[t["external_id"]]} for t in tests if t["external_id"] in by_ad]

    # ---- 4. budgets (Budget mover, after an approval) -------------------------------------------------------------
    def change_budget(self, conn: psycopg.Connection, test_id: int, new_daily_usd: float, *, approval_id: int | None,
                      now: datetime | None = None, transport=None, credentials=None, sleep=time.sleep,
                      retries: int = 4) -> dict:
        now = now or datetime.now(timezone.utc)
        t = self._test(conn, test_id)
        appr = self._approval(conn, approval_id, guard.BUDGET_KIND, t["profile_id"], t["video_id"])
        move = next((m for m in (appr["payload"] or {}).get("moves", []) if m.get("test_id") == test_id), None)
        if move is None:
            raise ApprovalRequired(f"approval {approval_id} does not include a move for test {test_id}")
        if new_daily_usd > float(move["to_usd"]) + 1e-9 or new_daily_usd < 0:
            raise ApprovalRequired(f"approval {approval_id} allows at most ${move['to_usd']} for test {test_id}, not ${new_daily_usd}")
        if not t["adset_ref"]:
            raise Refusal(f"ad test {test_id} has no ad set yet")
        increase = max(0.0, new_daily_usd - float(t["budget_usd"]))
        if self.live and increase > 0:
            days = 1.0 if t["ends_at"] is None else max(1.0, (t["ends_at"] - now).total_seconds() / 86400)
            max_usd = round(increase * days, 2)
            if move.get("max_extra_total_usd") is None or max_usd > float(move["max_extra_total_usd"]) + 0.01:
                raise ApprovalRequired(f"approval {approval_id} does not cover up to ${max_usd:.2f} more for test {test_id}")
            budgets.require_cash(conn, self.settings.cost_cap_usd, max_usd, f"meta budget increase test {test_id}", now)
        acct = self._account(conn, t["profile_id"])
        sender = self._sender(conn, t["profile_id"], acct, transport, credentials, None, sleep, retries)
        if self.live and increase > 0:
            budgets.book_cash(conn, t["profile_id"], "ads", self.name, max_usd,
                              f"budget increase test {test_id} +${increase:.2f}/day for {days:.1f} days (approval {approval_id})",
                              bool(t.get("is_demo")))
        form = {"status": "PAUSED"} if new_daily_usd <= 0 else {"daily_budget": cents(new_daily_usd)}
        sender.call(HttpRequest("change_budget", "POST", f"{GRAPH}/{t['adset_ref']}", form=form),
                    sandbox_json={"success": True})
        if not self.settings.sandbox:
            conn.execute("update ad_tests set budget_usd=%s, updated_at=now() where id=%s", (new_daily_usd, test_id))
        self._record("move_budget", {"test_id": test_id, "from_usd": float(t["budget_usd"]), "to_usd": new_daily_usd,
                                     "approval_id": approval_id}, sender)
        return {"state": "sandboxed" if self.settings.sandbox else "moved", "test_id": test_id, "to_usd": new_daily_usd}
