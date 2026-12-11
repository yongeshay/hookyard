"""M6 tests on Postgres with fakes: approval and disclosure preconditions, idempotency, rate limiter, organic rules,
sandbox recording, live paths with a fake transport, the testing loop and the budget mover."""
from datetime import datetime, timedelta, timezone

import pytest
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb

from hookyard_engine import approvals, departments, queue, sandbox_state  # noqa: F401
from hookyard_engine.config import load_settings
from hookyard_engine.db import create_profile
from hookyard_engine.platforms import scheduler
from hookyard_engine.platforms.credentials import NoneCredentials, Token
from hookyard_engine.platforms.errors import (ApprovalRequired, DisclosureRequired, DuplicatePost, OrganicRuleViolation,
                                              RateLimited, Refusal)
from hookyard_engine.platforms.http import HttpResponse
from hookyard_engine.platforms.ratelimit import DAY, RateLimiter, Rule
from hookyard_engine.registry import PluginSet, get_plugin
from hookyard_engine.safety import SandboxRecorder
from hookyard_engine.worker import run_until_idle

NOW = datetime(2026, 12, 14, 6, 0, tzinfo=timezone.utc)   # a Monday, before the posting window opens
LIVE = {"HOOKYARD_SANDBOX": "0"}


def seed(conn, *, variants=20, videos=1, accounts=None, audited=False, size=3_000_000, slug="m6"):
    pid = create_profile(conn, slug, "M6 demo", [], is_demo=True)
    vids, vars_ = [], {}
    for _ in range(videos):
        v = conn.execute("insert into videos(profile_id, state, duration_s, is_demo) values (%s,'made',25,true) returning id", (pid,)).fetchone()["id"]
        vids.append(v)
        vars_[v] = [conn.execute(
            "insert into variants(profile_id, video_id, label, storage_uri, meta, is_demo) values (%s,%s,%s,%s,%s,true) returning id",
            (pid, v, f"Hook {chr(65 + i)}", f"stub://v{v}/{i}.mp4", Jsonb({"size_bytes": size}))).fetchone()["id"] for i in range(variants)]
    accts = {}
    for platform, n in (accounts or {"tiktok": 1, "reels": 1, "shorts": 1}).items():
        for i in range(n):
            accts[(platform, i)] = conn.execute(
                "insert into platform_accounts(profile_id, platform, handle, external_ref, status, audited, is_demo) "
                "values (%s,%s,%s,%s,'connected',%s,true) returning id",
                (pid, platform, f"demo_{platform}_{i}", f"ref{i}", audited)).fetchone()["id"]
    return {"pid": pid, "videos": vids, "variants": vars_, "accounts": accts}


AD_TERMS = {"variants": 20, "daily_usd_each": 5.0, "total_daily_usd": 100.0, "hours": 48.0, "max_total_usd": 200.0}


def go_live(conn):
    """Turn the database sandbox switch off (approvals decided after this may authorise live actions)."""
    if sandbox_state.get(conn).on:
        sandbox_state.set_sandbox(conn, False, by="test")


def approve(conn, pid, video_id, kind="post_batch", state="approved", payload=None, live=False):
    if live:
        go_live(conn)
    if kind == "ad_test":
        payload = {**AD_TERMS, **(payload or {})}
    return conn.execute("insert into approvals(profile_id, kind, payload, state, is_demo) values (%s,%s,%s,%s,true) returning id",
                        (pid, kind, Jsonb({"video_id": video_id, **(payload or {})}), state)).fetchone()["id"]


def queued_posts(conn, s, video=0, now=NOW):
    made = scheduler.schedule_video(conn, s["pid"], s["videos"][video], now, True)
    conn.execute("update posts set state='queued' where video_id=%s", (s["videos"][video],))
    return made


def plugin(slot, name, env=None, **kw):
    return get_plugin(slot, name, settings=load_settings(env or {}), recorder=SandboxRecorder(), **kw)


class FakeTransport:
    def __init__(self, fn):
        self.fn, self.calls = fn, []

    def request(self, method, url, headers, params, json_body, form, body, timeout):
        self.calls.append({"method": method, "url": url, "headers": headers, "json": json_body, "form": form,
                           "params": params, "body_len": len(body) if body is not None else None})
        r = self.fn(method, url, json_body, form, len(self.calls))
        if isinstance(r, Exception):
            raise r
        return r


class FakeCreds(NoneCredentials):
    def get(self, provider, profile_id, account):
        return Token("fake-token-123")


def loader(fb):
    return b"x" * fb.length


def ok(js=None, headers=None, status=200):
    return HttpResponse(status, js or {}, headers or {})


def tiktok_ok(method, url, js, form, n):
    if "creator_info" in url:
        return ok({"data": {"privacy_level_options": ["SELF_ONLY", "PUBLIC_TO_EVERYONE"]}, "error": {"code": "ok"}})
    if "video/init" in url:
        return ok({"data": {"publish_id": "pub1", "upload_url": "https://open-upload.tiktokapis.com/u"}, "error": {"code": "ok"}})
    if method == "PUT":
        return ok()
    return ok({"data": {"status": "PUBLISH_COMPLETE"}, "error": {"code": "ok"}})


# ---- approval precondition (adapter layer) -------------------------------------------------------------------
@pytest.mark.parametrize("name", ["tiktok", "instagram", "youtube", "stub"])
def test_publish_refused_without_an_approved_row(conn, name):
    s = seed(conn)
    posts = queued_posts(conn, s)
    pub = plugin("publish", name)
    post = next(p for p in posts if p["platform"] == pub.platform or name == "stub")
    other = approve(conn, s["pid"], s["videos"][0] + 999)                      # wrong video
    pending = approve(conn, s["pid"], s["videos"][0], state="pending")
    wrong_kind = approve(conn, s["pid"], s["videos"][0], kind="budget_move")
    for aid in (None, 99999, other, pending, wrong_kind):
        with pytest.raises(ApprovalRequired):
            pub.publish_post(conn, post["id"], approval_id=aid, now=NOW)
    assert pub.recorder.entries == []
    assert conn.execute("select state from posts where id=%s", (post["id"],)).fetchone()["state"] == "queued"


def test_approval_required_even_with_sandbox_off_and_nothing_is_sent(conn):
    s = seed(conn)
    go_live(conn)
    posts = queued_posts(conn, s)
    t = FakeTransport(tiktok_ok)
    pub = plugin("publish", "tiktok", LIVE)
    post = next(p for p in posts if p["platform"] == "tiktok")
    with pytest.raises(ApprovalRequired):
        pub.publish_post(conn, post["id"], approval_id=None, now=NOW, transport=t, credentials=FakeCreds(), file_loader=loader)
    assert t.calls == []


def test_approval_of_another_profile_is_refused(conn):
    s = seed(conn)
    s2 = seed(conn, slug="other")
    posts = queued_posts(conn, s)
    foreign = approve(conn, s2["pid"], s["videos"][0])
    with pytest.raises(ApprovalRequired):
        plugin("publish", "tiktok").publish_post(conn, next(p for p in posts if p["platform"] == "tiktok")["id"], approval_id=foreign, now=NOW)


# ---- AI disclosure ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name,platform", [("tiktok", "tiktok"), ("instagram", "reels"), ("youtube", "shorts")])
def test_missing_disclosure_is_refused_and_payload_sets_the_field(conn, name, platform):
    s = seed(conn)
    posts = queued_posts(conn, s)
    post = next(p for p in posts if p["platform"] == platform)
    appr = approve(conn, s["pid"], s["videos"][0])
    pub = plugin("publish", name)
    conn.execute("update posts set ai_label=false where id=%s", (post["id"],))
    with pytest.raises(DisclosureRequired):
        pub.publish_post(conn, post["id"], approval_id=appr, now=NOW)
    assert pub.recorder.entries == [] and conn.execute("select state from posts where id=%s", (post["id"],)).fetchone()["state"] == "queued"
    conn.execute("update posts set ai_label=true where id=%s", (post["id"],))
    out = pub.publish_post(conn, post["id"], approval_id=appr, now=NOW)
    sent = str(out.recorded)
    field = {"tiktok": "'is_aigc': True", "instagram": "AI-generated presenter.", "youtube": "'containsSyntheticMedia': True"}[name]
    assert field in sent


def test_payload_builders_refuse_directly():
    from plugins.publish import instagram, tiktok, youtube
    from hookyard_engine.platforms.publisher import PostRequest
    req = PostRequest(1, 1, "tiktok", {}, 1, 1, "Hook A", "stub://v", 10, False, 25.0, "cap", True, False, "private", 1)
    for mod in (tiktok, instagram, youtube):
        with pytest.raises(DisclosureRequired):
            mod.Plugin(settings=load_settings({})).build_payload(req)
    req.ai_label = True
    assert tiktok.Plugin(settings=load_settings({})).build_payload(req)["post_info"]["is_aigc"] is True


# ---- idempotency -----------------------------------------------------------------------------------------------
def test_a_post_can_never_be_published_twice(conn):
    s = seed(conn)
    posts = queued_posts(conn, s)
    post = next(p for p in posts if p["platform"] == "tiktok")
    appr = approve(conn, s["pid"], s["videos"][0])
    pub = plugin("publish", "tiktok")
    assert pub.publish_post(conn, post["id"], approval_id=appr, now=NOW).state == "sandboxed"
    with pytest.raises(DuplicatePost):
        pub.publish_post(conn, post["id"], approval_id=appr, now=NOW)
    assert len(pub.recorder.entries) == 1


def test_duplicate_live_send_is_prevented_and_stale_claims_are_reconciled_not_resent(conn):
    s = seed(conn)
    posts = queued_posts(conn, s)
    post = next(p for p in posts if p["platform"] == "tiktok")
    appr = approve(conn, s["pid"], s["videos"][0], live=True)
    t = FakeTransport(tiktok_ok)
    pub = plugin("publish", "tiktok", LIVE)
    kw = dict(approval_id=appr, transport=t, credentials=FakeCreds(), file_loader=loader)
    assert pub.publish_post(conn, post["id"], now=NOW, **kw).state == "posted"
    n = len(t.calls)
    with pytest.raises(DuplicatePost):
        pub.publish_post(conn, post["id"], now=NOW, **kw)
    assert len(t.calls) == n
    # a fresh 'publishing' claim (heartbeat inside the visibility timeout) blocks a second worker
    p2 = next(p for p in posts if p["platform"] == "reels")
    conn.execute("update posts set state='publishing', publishing_since=%s, heartbeat_at=clock_timestamp() where id=%s",
                 (NOW, p2["id"]))
    with pytest.raises(DuplicatePost):
        plugin("publish", "instagram", LIVE).publish_post(conn, p2["id"], now=NOW + timedelta(seconds=30), **kw)
    # a stale one whose worker never sent anything that can create the post is simply queued again (nothing sent)
    conn.execute("update posts set heartbeat_at = clock_timestamp() - interval '1 hour' where id=%s", (p2["id"],))
    n = len(t.calls)
    out = plugin("publish", "instagram", LIVE).publish_post(conn, p2["id"], now=NOW + timedelta(hours=1), **kw)
    assert out.state == "queued" and len(t.calls) == n


def test_unique_indexes_hold_below_the_adapter(conn):
    s = seed(conn)
    queued_posts(conn, s)
    row = conn.execute("select * from posts where platform='tiktok'").fetchone()
    other = [v for v in s["variants"][s["videos"][0]] if v != row["variant_id"]][0]
    with pytest.raises(UniqueViolation):   # a second variant of the same base video on the same account
        conn.execute("insert into posts(profile_id, variant_id, video_id, platform, account_id) values (%s,%s,%s,'tiktok',%s)",
                     (s["pid"], other, s["videos"][0], row["account_id"]))


# ---- rate limiter ----------------------------------------------------------------------------------------------
def test_rolling_window(conn):
    rl = RateLimiter(conn, sandbox=True)
    rules = [Rule("n", 3600, 2)]
    rl.reserve("b:1", rules, now=NOW)
    rl.reserve("b:1", rules, now=NOW + timedelta(minutes=10))
    with pytest.raises(RateLimited) as e:
        rl.reserve("b:1", rules, now=NOW + timedelta(minutes=20))
    assert e.value.retry_at == NOW + timedelta(hours=1)                # when the oldest event leaves the window
    rl.reserve("b:1", rules, now=NOW + timedelta(minutes=61))          # the first event has aged out
    with pytest.raises(RateLimited):
        rl.reserve("b:1", rules, now=NOW + timedelta(minutes=62))
    assert rl.usage("b:1", rules, NOW + timedelta(minutes=62))["n"]["used"] == 2
    rl.reserve("b:2", rules, now=NOW)                                   # other buckets are independent


def test_limiter_rules_are_all_checked_and_a_refusal_records_nothing(conn):
    rl = RateLimiter(conn)
    rules = [Rule("minute", 60, 5), Rule("day", DAY, 2)]
    rl.reserve("x", rules, now=NOW)
    rl.reserve("x", rules, now=NOW + timedelta(minutes=5))
    with pytest.raises(RateLimited):
        rl.reserve("x", rules, now=NOW + timedelta(minutes=10))
    assert conn.execute("select count(*) as n from rate_events where bucket='x'").fetchone()["n"] == 2
    rl.release("x", 0)   # no-op for unknown post ids


def test_sandbox_events_do_not_eat_live_quota(conn):
    rules = [Rule("n", DAY, 1)]
    RateLimiter(conn, sandbox=True).reserve("q", rules, now=NOW)
    RateLimiter(conn, sandbox=False).reserve("q", rules, now=NOW)       # live limiter sees none of the sandbox events
    with pytest.raises(RateLimited):
        RateLimiter(conn, sandbox=False).reserve("q", rules, now=NOW)


def test_adapter_honours_the_per_account_cap_and_marks_rate_limited(conn):
    s = seed(conn, videos=3)
    conn.execute("update platform_accounts set organic_daily_cap=1")
    appr = [approve(conn, s["pid"], v) for v in s["videos"]]
    pub = plugin("publish", "tiktok")
    ids = []
    for i in range(3):
        queued_posts(conn, s, i)
        ids.append(conn.execute("select id from posts where video_id=%s and platform='tiktok'", (s["videos"][i],)).fetchone()["id"])
    assert pub.publish_post(conn, ids[0], approval_id=appr[0], now=NOW).state == "sandboxed"
    out = pub.publish_post(conn, ids[1], approval_id=appr[1], now=NOW + timedelta(hours=1))
    assert out.state == "rate_limited" and out.retry_at == NOW + timedelta(days=1)
    row = conn.execute("select state, issue, next_attempt_at from posts where id=%s", (ids[1],)).fetchone()
    assert row["state"] == "rate_limited" and row["issue"] == "rate_limited" and row["next_attempt_at"] == NOW + timedelta(days=1)
    assert pub.publish_post(conn, ids[1], approval_id=appr[1], now=NOW + timedelta(days=1, minutes=1)).state == "sandboxed"


# ---- organic rules -----------------------------------------------------------------------------------------------
def test_one_variant_per_account_per_video_and_rerun_adds_nothing(conn):
    s = seed(conn, accounts={"tiktok": 2, "reels": 1, "shorts": 1})
    first = scheduler.schedule_video(conn, s["pid"], s["videos"][0], NOW, True)
    assert len(first) == 4 and len({p["account_id"] for p in first}) == 4
    assert scheduler.schedule_video(conn, s["pid"], s["videos"][0], NOW, True) == []
    tk = [p for p in first if p["platform"] == "tiktok"]
    assert tk[0]["variant_id"] != tk[1]["variant_id"]                    # two accounts show different hooks
    acct = conn.execute("select * from platform_accounts where id=%s", (first[0]["account_id"],)).fetchone()
    other = [v for v in s["variants"][s["videos"][0]] if v != first[0]["variant_id"]][0]
    with pytest.raises(OrganicRuleViolation):
        scheduler.add_post(conn, acct, {"id": other}, s["videos"][0], NOW + timedelta(days=3), "c", True)


def test_daily_cap_spreads_posts_over_days_inside_the_window(conn):
    s = seed(conn, videos=7, accounts={"tiktok": 1})
    conn.execute("update platform_accounts set organic_daily_cap=3")
    for i in range(7):
        scheduler.schedule_video(conn, s["pid"], s["videos"][i], NOW, True)
    rows = conn.execute("select scheduled_for from posts order by scheduled_for").fetchall()
    per_day = {}
    for r in rows:
        t = r["scheduled_for"].astimezone(timezone.utc)
        per_day.setdefault(t.date(), []).append(t)
    assert [len(v) for v in per_day.values()] == [3, 3, 1]
    for times in per_day.values():
        assert all(9 <= t.hour < 21 for t in times)
        gaps = [(b - a).total_seconds() / 3600 for a, b in zip(times, times[1:])]
        assert all(g >= 3 for g in gaps)                                   # spread, not a burst
    assert len({r["scheduled_for"] for r in rows}) == 7                     # no two posts on the same minute


def test_cap_never_exceeds_the_platform_limit_and_zero_cap_posts_nothing(conn):
    assert scheduler.effective_cap({"organic_daily_cap": 99}, "tiktok") == 15
    assert scheduler.effective_cap({"organic_daily_cap": 0}, "tiktok") == 0
    s = seed(conn, accounts={"tiktok": 1})
    conn.execute("update platform_accounts set organic_daily_cap=0")
    assert scheduler.schedule_video(conn, s["pid"], s["videos"][0], NOW, True) == []


def test_default_cap_is_conservative(conn, monkeypatch):
    monkeypatch.delenv("HOOKYARD_ORGANIC_DAILY_CAP", raising=False)
    assert scheduler.effective_cap({"organic_daily_cap": None}, "reels") == 3
    monkeypatch.setenv("HOOKYARD_ORGANIC_DAILY_CAP", "2")
    assert scheduler.effective_cap({"organic_daily_cap": None}, "reels") == 2


# ---- sandbox recording -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name,platform,steps", [
    ("tiktok", "tiktok", ["creator_info", "init", "upload_chunk_1_of_1", "status"]),
    ("instagram", "reels", ["quota_check", "create_container", "upload", "container_status", "media_publish"]),
    ("youtube", "shorts", ["start_session", "upload"])])
def test_sandbox_records_the_exact_requests_and_sends_nothing(conn, name, platform, steps):
    s = seed(conn)
    posts = queued_posts(conn, s)
    post = next(p for p in posts if p["platform"] == platform)
    appr = approve(conn, s["pid"], s["videos"][0])
    t = FakeTransport(lambda *a: pytest.fail("network call in sandbox"))
    pub = plugin("publish", name)
    out = pub.publish_post(conn, post["id"], approval_id=appr, now=NOW, transport=t, credentials=FakeCreds())
    assert out.state == "sandboxed" and t.calls == []
    entry = pub.recorder.entries[0]
    assert entry["executed"] is False and entry["action"] == "publish"
    assert [r["step"] for r in entry["payload"]["requests"]] == steps
    assert "fake-token" not in str(entry) and "<token redacted>" in str(entry)
    assert entry["payload"]["ai_disclosure"]["value"] is True
    row = conn.execute("select state, external_id, last_request_log from posts where id=%s", (post["id"],)).fetchone()
    assert row["state"] == "sandboxed" and row["external_id"] is None and len(row["last_request_log"]) == len(steps)


def test_unaudited_account_is_forced_private_in_the_plan(conn):
    s = seed(conn, audited=False)
    posts = queued_posts(conn, s)
    conn.execute("update platform_accounts set privacy_level='public'")
    appr = approve(conn, s["pid"], s["videos"][0])
    out = {}
    for name, platform in (("tiktok", "tiktok"), ("youtube", "shorts")):
        post = next(p for p in posts if p["platform"] == platform)
        out[name] = plugin("publish", name).publish_post(conn, post["id"], approval_id=appr, now=NOW)
    assert "'privacy_level': 'SELF_ONLY'" in str(out["tiktok"].recorded)
    assert "'privacyStatus': 'private'" in str(out["youtube"].recorded)


# ---- live paths on a fake transport --------------------------------------------------------------------------------
def live_post(conn, platform, *, audited=True, privacy="public"):
    s = seed(conn, audited=audited)
    posts = queued_posts(conn, s)
    conn.execute("update platform_accounts set privacy_level=%s", (privacy,))
    conn.execute("update posts set privacy=%s", (privacy,))
    return s, next(p for p in posts if p["platform"] == platform), approve(conn, s["pid"], s["videos"][0], live=True)


def run_live(conn, name, post, appr, fn, **kw):
    t = FakeTransport(fn)
    pub = plugin("publish", name, LIVE)
    out = pub.publish_post(conn, post["id"], approval_id=appr, now=NOW, transport=t, credentials=kw.pop("credentials", FakeCreds()),
                           file_loader=loader, sleep=lambda s: None, **kw)
    return out, t


def test_tiktok_live_sequence_headers_and_flags(conn):
    s, post, appr = live_post(conn, "tiktok")
    out, t = run_live(conn, "tiktok", post, appr, tiktok_ok)
    assert out.state == "posted" and out.external_id == "pub1"
    assert [c["url"].split("/v2/")[-1] if "/v2/" in c["url"] else "PUT" for c in t.calls] == [
        "post/publish/creator_info/query/", "post/publish/video/init/", "PUT", "post/publish/status/fetch/"]
    init = t.calls[1]
    assert init["headers"]["Authorization"] == "Bearer fake-token-123"
    assert init["json"]["post_info"]["is_aigc"] is True and init["json"]["post_info"]["privacy_level"] == "PUBLIC_TO_EVERYONE"
    assert init["json"]["source_info"] == {"source": "FILE_UPLOAD", "video_size": 3_000_000, "chunk_size": 3_000_000, "total_chunk_count": 1}
    put = t.calls[2]
    assert put["headers"]["Content-Range"] == "bytes 0-2999999/3000000" and put["body_len"] == 3_000_000
    assert "Authorization" not in put["headers"]
    assert "fake-token" not in str(out.recorded)
    assert conn.execute("select state, external_id, posted_at from posts where id=%s", (post["id"],)).fetchone()["state"] == "posted"


def test_tiktok_unaudited_client_error_maps_to_needs_audit(conn):
    s, post, appr = live_post(conn, "tiktok", audited=True)   # we think it is audited; TikTok disagrees

    def fn(method, url, js, form, n):
        if "video/init" in url:
            return ok({"error": {"code": "unaudited_client_can_only_post_to_private_accounts", "message": "private only"}}, status=403)
        return tiktok_ok(method, url, js, form, n)

    out, _ = run_live(conn, "tiktok", post, appr, fn)
    row = conn.execute("select state, issue, error_code from posts where id=%s", (post["id"],)).fetchone()
    assert out.state == "needs_audit" and row == {"state": "needs_audit", "issue": "needs_audit",
                                                  "error_code": "unaudited_client_can_only_post_to_private_accounts"}


def test_tiktok_unaudited_account_posts_private_and_flags_the_audit(conn):
    s, post, appr = live_post(conn, "tiktok", audited=False)
    out, t = run_live(conn, "tiktok", post, appr, tiktok_ok)
    assert t.calls[1]["json"]["post_info"]["privacy_level"] == "SELF_ONLY"
    assert out.state == "posted" and out.issue == "needs_audit"


@pytest.mark.parametrize("fn_err,state", [
    (lambda: ok({"error": {"code": "access_token_invalid", "message": "x"}}, status=401), "auth_expired"),
    (lambda: ok({"error": {"code": "rate_limit_exceeded", "message": "x"}}, {"Retry-After": "30"}, 429), "rate_limited"),
    (lambda: ok({"error": {"code": "invalid_param", "message": "x"}}, status=400), "rejected")])
def test_tiktok_error_states_are_stored(conn, fn_err, state):
    s, post, appr = live_post(conn, "tiktok")
    out, _ = run_live(conn, "tiktok", post, appr, lambda m, u, j, f, n: fn_err() if "video/init" in u else tiktok_ok(m, u, j, f, n))
    assert out.state == state
    row = conn.execute("select state, issue, next_attempt_at from posts where id=%s", (post["id"],)).fetchone()
    assert row["state"] == state == row["issue"] and (row["next_attempt_at"] is not None) == (state == "rate_limited")


def test_transient_errors_are_retried_per_step_without_repeating_earlier_steps(conn):
    s, post, appr = live_post(conn, "tiktok")
    seen = {"init": 0}

    def fn(m, u, j, f, n):
        if "video/init" in u:
            seen["init"] += 1
            if seen["init"] < 3:
                return ok({"error": {"code": "internal_error"}}, status=503)
        return tiktok_ok(m, u, j, f, n)

    out, t = run_live(conn, "tiktok", post, appr, fn)
    urls = [c["url"] for c in t.calls]
    assert out.state == "posted" and seen["init"] == 3 and sum("creator_info" in u for u in urls) == 1


def test_transient_exhaustion_requeues_then_fails_after_five_attempts(conn):
    s, post, appr = live_post(conn, "tiktok")
    fn = lambda m, u, j, f, n: ok({"error": {"code": "internal_error"}}, status=503) if "video/init" in u else tiktok_ok(m, u, j, f, n)
    out, _ = run_live(conn, "tiktok", post, appr, fn)
    assert out.state == "queued" and out.issue == "retrying" and out.retry_at is not None
    conn.execute("update posts set attempts=4 where id=%s", (post["id"],))
    out, _ = run_live(conn, "tiktok", post, appr, fn)
    assert out.state == "failed"


def test_not_connected_is_auth_expired_and_sends_nothing(conn):
    s, post, appr = live_post(conn, "tiktok")
    out, t = run_live(conn, "tiktok", post, appr, tiktok_ok, credentials=NoneCredentials())
    assert out.state == "auth_expired" and out.error_code == "not_connected" and t.calls == []


def test_tiktok_still_processing_keeps_the_publish_id_and_resumes_without_a_second_upload(conn):
    s, post, appr = live_post(conn, "tiktok")
    processing = lambda m, u, j, f, n: (ok({"data": {"status": "PROCESSING_UPLOAD"}, "error": {"code": "ok"}})
                                        if "status/fetch" in u else tiktok_ok(m, u, j, f, n))
    out, t1 = run_live(conn, "tiktok", post, appr, processing)
    assert out.state == "publishing" and out.issue == "reconciling" and conn.execute("select external_id from posts where id=%s", (post["id"],)).fetchone()["external_id"] == "pub1"
    t2 = FakeTransport(tiktok_ok)
    pub = plugin("publish", "tiktok", LIVE)
    out = pub.publish_post(conn, post["id"], approval_id=appr, now=NOW + timedelta(hours=1), transport=t2,
                           credentials=FakeCreds(), file_loader=loader, sleep=lambda s: None)
    assert out.state == "posted" and ["status/fetch" in c["url"] for c in t2.calls] == [True]


def test_instagram_live_sequence(conn):
    s, post, appr = live_post(conn, "reels")

    def fn(m, u, j, f, n):
        if "content_publishing_limit" in u:
            return ok({"data": [{"quota_usage": 1}]})
        if u.endswith("/media") and m == "POST":
            return ok({"id": "cont1"})
        if "rupload" in u:
            return ok({"success": True})
        if "cont1" in u and m == "GET":
            return ok({"status_code": "FINISHED"})
        if "media_publish" in u:
            return ok({"id": "media9"})
        return ok()

    out, t = run_live(conn, "instagram", post, appr, fn)
    assert out.state == "posted" and out.external_id == "media9"
    create = next(c for c in t.calls if c["url"].endswith("/ref0/media"))
    assert create["form"]["media_type"] == "REELS" and create["form"]["upload_type"] == "resumable"
    assert "AI-generated presenter." in create["form"]["caption"]
    up = next(c for c in t.calls if "rupload" in c["url"])
    assert up["headers"]["Authorization"] == "OAuth fake-token-123" and up["headers"]["file_size"] == "3000000" and up["body_len"] == 3_000_000
    assert next(c for c in t.calls if "media_publish" in c["url"])["form"] == {"creation_id": "cont1"}


def test_instagram_limit_and_processing_errors(conn):
    s, post, appr = live_post(conn, "reels")
    lim = lambda m, u, j, f, n: (ok({"error": {"code": 9, "error_subcode": 2207042, "message": "limit"}}, status=400)
                                 if u.endswith("/media") and m == "POST" else ok({"data": []}))
    assert run_live(conn, "instagram", post, appr, lim)[0].state == "rate_limited"
    conn.execute("update posts set state='queued' where id=%s", (post["id"],))
    bad = lambda m, u, j, f, n: (ok({"id": "c2"}) if u.endswith("/media") and m == "POST" else
                                 ok({"status_code": "ERROR"}) if "c2" in u and m == "GET" else ok({}))
    assert run_live(conn, "instagram", post, appr, bad)[0].state == "rejected"


def test_youtube_live_sequence_and_private_lock_detection(conn):
    s, post, appr = live_post(conn, "shorts")

    def fn(m, u, j, f, n):
        if m == "POST" and "uploadType=resumable" in u or (m == "POST" and "/upload/youtube" in u):
            return ok({}, {"Location": "https://youtube.googleapis.com/upload/youtube/v3/videos?upload_id=abc"})
        return ok({"id": "yt123", "status": {"uploadStatus": "uploaded", "privacyStatus": "private"}})   # locked private

    out, t = run_live(conn, "youtube", post, appr, fn)
    start, put = t.calls
    assert start["json"]["status"] == {"privacyStatus": "public", "selfDeclaredMadeForKids": False, "containsSyntheticMedia": True}
    assert start["headers"]["X-Upload-Content-Length"] == "3000000" and start["params"]["uploadType"] == "resumable"
    assert put["url"].endswith("upload_id=abc") and put["body_len"] == 3_000_000
    assert out.state == "posted" and out.external_id == "yt123" and out.issue == "needs_audit"
    assert conn.execute("select privacy from posts where id=%s", (post["id"],)).fetchone()["privacy"] == "private"


def test_youtube_quota_error(conn):
    s, post, appr = live_post(conn, "shorts")
    err = ok({"error": {"code": 403, "message": "q", "errors": [{"reason": "quotaExceeded"}]}}, status=403)
    assert run_live(conn, "youtube", post, appr, lambda *a: err)[0].state == "rate_limited"


def test_live_requests_to_unknown_hosts_are_refused(conn):
    s, post, appr = live_post(conn, "tiktok")
    bad = lambda m, u, j, f, n: (ok({"data": {"publish_id": "p", "upload_url": "https://evil.example/u"}, "error": {"code": "ok"}})
                                 if "video/init" in u else tiktok_ok(m, u, j, f, n))
    t = FakeTransport(bad)
    pub = plugin("publish", "tiktok", LIVE)
    with pytest.raises(Refusal):
        pub.publish_post(conn, post["id"], approval_id=appr, now=NOW, transport=t, credentials=FakeCreds(), file_loader=loader)
    assert not any("evil" in c["url"] for c in t.calls)


# ---- ads: preconditions, sandbox plan, testing loop, budget mover ---------------------------------------------------
def ads_world(conn, videos=1):
    s = seed(conn, videos=videos)
    plugins = PluginSet(load_settings({}))
    return s, plugins


def start_ads(conn, s, plugins, v=0, now=NOW):
    vid = s["videos"][v]
    appr = approve(conn, s["pid"], vid, kind="ad_test")
    ads = plugins.ads
    for var in s["variants"][vid]:
        t = conn.execute("insert into ad_tests(profile_id, variant_id, platform, phase, budget_usd, is_demo) "
                         "values (%s,%s,'reels','creative',5,true) returning id", (s["pid"], var)).fetchone()["id"]
        ads.upload_creative(conn, t, approval_id=appr, now=now)
    ads.start_test(conn, vid, approval_id=appr, now=now)
    return appr


def test_ads_refuse_without_approval_and_without_disclosure(conn):
    s, plugins = ads_world(conn)
    vid = s["videos"][0]
    var = s["variants"][vid][0]
    t = conn.execute("insert into ad_tests(profile_id, variant_id, platform, phase, budget_usd, is_demo) "
                     "values (%s,%s,'reels','creative',5,true) returning id", (s["pid"], var)).fetchone()["id"]
    with pytest.raises(ApprovalRequired):
        plugins.ads.upload_creative(conn, t, approval_id=None, now=NOW)
    with pytest.raises(ApprovalRequired):
        plugins.ads.start_test(conn, vid, approval_id=approval_pending(conn, s), now=NOW)
    conn.execute("update variants set ai_label=false where id=%s", (var,))
    with pytest.raises(ApprovalRequired):     # a post-batch approval never covers ads
        plugins.ads.upload_creative(conn, t, approval_id=approve(conn, s["pid"], vid), now=NOW)
    with pytest.raises(DisclosureRequired):
        plugins.ads.upload_creative(conn, t, approval_id=approve(conn, s["pid"], vid, kind="ad_test"), now=NOW)
    assert plugins.recorder.entries == []


def approval_pending(conn, s):
    return approve(conn, s["pid"], s["videos"][0], kind="ad_test", state="pending")


def test_ad_test_sandbox_plan_has_equal_budgets_and_is_recorded_once(conn):
    s, plugins = ads_world(conn)
    appr = start_ads(conn, s, plugins)
    plan = next(e for e in plugins.recorder.entries if e["action"] == "create_test")["payload"]
    reqs = plan["requests"]
    adsets = [r for r in reqs if r["step"].startswith("adset_")]
    assert len(adsets) == 20 and {r["form"]["daily_budget"] for r in adsets} == {500}          # $5 each, in cents
    assert reqs[0]["step"] == "campaign" and reqs[0]["form"]["status"] == "PAUSED" and reqs[-1]["step"] == "activate_campaign"
    assert plan["total_daily_usd"] == 100.0 and "<token redacted>" in str(reqs)
    with pytest.raises(DuplicatePost):
        plugins.ads.start_test(conn, s["videos"][0], approval_id=appr, now=NOW)
    creatives = [e for e in plugins.recorder.entries if e["action"] == "upload_creative"]
    assert len(creatives) == 20 and "image_url" in str(creatives[0]["payload"]["requests"])


def test_stats_in_sandbox_are_simulated_and_flagged(conn):
    s, plugins = ads_world(conn)
    start_ads(conn, s, plugins)
    rows = plugins.ads.read_stats(conn, s["videos"][0], as_of=NOW + timedelta(hours=48))
    assert len(rows) == 20 and all(r["is_simulated"] is True for r in rows)
    assert rows == plugins.ads.read_stats(conn, s["videos"][0], as_of=NOW + timedelta(hours=48))   # deterministic


def drain(conn, plugins):
    return run_until_idle(conn, plugins)


def run_loop(conn, s, plugins, hours=(12, 24, 48)):
    vid = s["videos"][0]
    start_ads(conn, s, plugins)
    for h in hours:
        queue.enqueue(conn, "testing.evaluate", {"video_id": vid, "as_of": (NOW + timedelta(hours=h)).isoformat()},
                      profile_id=s["pid"], is_demo=True, idempotency_key=f"eval:{vid}:{h}")
        drain(conn, plugins)
    return vid


def test_loop_picks_the_true_winners_only_after_enough_evidence(conn):
    s, plugins = ads_world(conn)
    vid = run_loop(conn, s, plugins, hours=(12, 24))
    assert conn.execute("select count(*) as n from ad_tests where state<>'testing'").fetchone()["n"] == 0   # too early: nothing decided
    assert conn.execute("select count(*) as n from approvals where kind='budget_move'").fetchone()["n"] == 0
    queue.enqueue(conn, "testing.evaluate", {"video_id": vid, "as_of": (NOW + timedelta(hours=48)).isoformat()},
                  profile_id=s["pid"], is_demo=True, idempotency_key="eval48")
    drain(conn, plugins)
    rows = conn.execute("select state, is_simulated, evidence from ad_tests").fetchall()
    assert sorted(r["state"] for r in rows).count("winner") == 3 and [r["state"] for r in rows].count("paused") == 3
    assert all(r["is_simulated"] for r in rows)
    assert conn.execute("select count(*) as n from ad_stats where is_simulated").fetchone()["n"] == 60


def test_budget_mover_only_proposes_until_approved_then_applies_once(conn):
    s, plugins = ads_world(conn)
    vid = run_loop(conn, s, plugins)
    prop = conn.execute("select * from approvals where kind='budget_move'").fetchall()
    assert len(prop) == 1 and prop[0]["state"] == "pending"
    p = prop[0]["payload"]
    assert p["winners"] == 3 and p["extra_usd"] == 30.0 and p["simulated"] is True and p["pauses"] == 3
    assert not [e for e in plugins.recorder.entries if e["action"] == "move_budget"]            # nothing asked of the adapter
    # a direct adapter call without an approved row is refused
    t = conn.execute("select id from ad_tests where state='winner' limit 1").fetchone()["id"]
    with pytest.raises(ApprovalRequired):
        plugins.ads.change_budget(conn, t, 15.0, approval_id=prop[0]["id"], now=NOW)
    with pytest.raises(ApprovalRequired):
        plugins.ads.change_budget(conn, t, 15.0, approval_id=None, now=NOW)
    # approve, re-run: applied once, recorded not sent
    approvals.decide(conn, prop[0]["id"], "approved")
    for key in ("again1", "again2"):
        queue.enqueue(conn, "testing.evaluate", {"video_id": vid, "as_of": (NOW + timedelta(hours=48)).isoformat()},
                      profile_id=s["pid"], is_demo=True, idempotency_key=key)
        # same as_of: stats row exists already; evaluate must be idempotent
        drain(conn, plugins)
    moves = [e for e in plugins.recorder.entries if e["action"] == "move_budget"]
    assert len(moves) == 6 and not any(e["executed"] for e in moves)
    assert sorted(e["payload"]["to_usd"] for e in moves) == [0.0] * 3 + [15.0] * 3
    done = conn.execute("select executed_at, executed_result from approvals where id=%s", (prop[0]["id"],)).fetchone()
    assert done["executed_at"] is not None and done["executed_result"]["sandbox"] is True
    assert conn.execute("select count(*) as n from approvals where kind='budget_move'").fetchone()["n"] == 1
    assert conn.execute("select count(*) as n, bool_and(sandbox) as sb from budget_moves").fetchone() == {"n": 1, "sb": True}
    assert float(conn.execute("select budget_usd from ad_tests where id=%s", (t,)).fetchone()["budget_usd"]) == 5.0   # sandbox: nothing changed


def test_budget_change_cannot_exceed_what_was_approved(conn):
    s, plugins = ads_world(conn)
    vid = run_loop(conn, s, plugins)
    prop = conn.execute("select * from approvals where kind='budget_move'").fetchone()
    approvals.decide(conn, prop["id"], "approved")
    win = conn.execute("select id from ad_tests where state='winner' limit 1").fetchone()["id"]
    with pytest.raises(ApprovalRequired):
        plugins.ads.change_budget(conn, win, 500.0, approval_id=prop["id"], now=NOW)
    losers_test = conn.execute("select id from ad_tests where state='testing' limit 1").fetchone()["id"]
    with pytest.raises(ApprovalRequired):                                  # not part of the approved moves
        plugins.ads.change_budget(conn, losers_test, 6.0, approval_id=prop["id"], now=NOW)
    assert plugins.ads.change_budget(conn, win, 15.0, approval_id=prop["id"], now=NOW)["state"] == "sandboxed"


def test_changed_winners_update_an_open_proposal_instead_of_adding_one(conn):
    s, plugins = ads_world(conn)
    vid = run_loop(conn, s, plugins)
    prop = conn.execute("select id, payload from approvals where kind='budget_move'").fetchone()
    conn.execute("update approvals set payload = jsonb_set(payload, '{winner_test_ids}', '[1]') where id=%s", (prop["id"],))
    queue.enqueue(conn, "testing.evaluate", {"video_id": vid, "as_of": (NOW + timedelta(hours=50)).isoformat()},
                  profile_id=s["pid"], is_demo=True, idempotency_key="eval50")
    drain(conn, plugins)
    rows = conn.execute("select payload from approvals where kind='budget_move'").fetchall()
    assert len(rows) == 1 and len(rows[0]["payload"]["winner_test_ids"]) == 3


# ---- departments end to end with a simulated clock ---------------------------------------------------------------------
def test_queue_approve_release_flow_records_only(conn):
    s = seed(conn, accounts={"tiktok": 2, "reels": 2, "shorts": 1})
    plugins = PluginSet(load_settings({}))
    vid = s["videos"][0]
    queue.enqueue(conn, "publishing.queue", {"video_id": vid, "as_of": NOW.isoformat()}, profile_id=s["pid"], is_demo=True,
                  idempotency_key="q")
    drain(conn, plugins)
    assert conn.execute("select count(*) as n from posts where state='awaiting_approval'").fetchone()["n"] == 5
    ap = conn.execute("select * from approvals where kind='post_batch'").fetchone()
    assert ap["payload"]["organic_posts"] == 5 and ap["payload"]["spends_money"] is False and "ad_test" not in ap["payload"]
    test_ap = conn.execute("select * from approvals where kind='ad_test'").fetchone()
    assert test_ap["payload"]["max_total_usd"] == 200.0 and test_ap["payload"]["total_daily_usd"] == 100.0
    assert test_ap["payload"]["units"]["max_total_usd"].endswith("in total for the whole test")
    assert plugins.recorder.entries == []
    # a direct attempt before approval is refused by the adapter
    pid_ = conn.execute("select id from posts limit 1").fetchone()["id"]
    with pytest.raises(ApprovalRequired):
        plugins.publish.publish_post(conn, pid_, approval_id=ap["id"], now=NOW)
    approvals.decide(conn, ap["id"], "approved")
    queue.enqueue(conn, "publishing.tick", {"as_of": (NOW + timedelta(days=1)).isoformat()}, profile_id=s["pid"], is_demo=True,
                  idempotency_key="t1")
    drain(conn, plugins)
    states = {r["state"]: r["n"] for r in conn.execute("select state, count(*)::int as n from posts group by 1")}
    assert states == {"sandboxed": 5}
    actions = [e["action"] for e in plugins.recorder.entries]
    # approving the post batch did NOT start the paid test
    assert actions.count("publish") == 5 and actions.count("upload_creative") == 0 and actions.count("create_test") == 0
    approvals.decide(conn, test_ap["id"], "approved")
    drain(conn, plugins)
    actions = [e["action"] for e in plugins.recorder.entries]
    assert actions.count("upload_creative") == 20 and actions.count("create_test") == 1
    # re-running changes nothing
    queue.enqueue(conn, "publishing.tick", {"as_of": (NOW + timedelta(days=2)).isoformat()}, profile_id=s["pid"], is_demo=True,
                  idempotency_key="t2")
    drain(conn, plugins)
    assert [e["action"] for e in plugins.recorder.entries].count("publish") == 5
