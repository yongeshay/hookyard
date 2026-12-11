"""Acceptance review fixes 1 to 3 (sandbox approvals, cost cap, duplicate posts). Ported from the reviewer's
reproduction scripts `sandbox_carryover.py` and `dup_post.py`; each test failed on the code the review saw."""
from datetime import datetime, timedelta, timezone

import pytest
from psycopg.types.json import Jsonb

from hookyard_engine import approvals, budgets, departments, queue, sandbox_state  # noqa: F401
from hookyard_engine.config import load_settings
from hookyard_engine.db import create_profile
from hookyard_engine.pipeline import start_brief
from hookyard_engine.platforms import guard
from hookyard_engine.platforms.credentials import Credentials, Token
from hookyard_engine.platforms.errors import ApprovalRequired, DuplicatePost, Refusal
from hookyard_engine.platforms.http import HttpResponse
from hookyard_engine.registry import PluginSet, get_plugin
from hookyard_engine.safety import CostCapExceeded, SandboxRecorder
from hookyard_engine.slots import Avatar, Media
from hookyard_engine.worker import run_once, run_until_idle

LIVE = {"HOOKYARD_SANDBOX": "0", "HOOKYARD_PUBLISH": "router"}


class FakeT:
    """The reviewer's fake transport: answers every request with success."""

    def __init__(self, fn=None):
        self.sent, self.fn = [], fn

    def request(self, method, url, headers, params, json_body, form, body, timeout):
        self.sent.append((method, url))
        if self.fn:
            return self.fn(method, url)
        return HttpResponse(200, {"data": {"publish_id": "x", "upload_url": "https://open-upload.tiktokapis.com/x"},
                                  "id": "1", "status_code": "FINISHED"}, {"location": "https://youtube.googleapis.com/x"})


class FakeC(Credentials):
    def get(self, provider, profile_id, account):
        return Token("tok")


def live_kw(t, **kw):
    return dict(now=datetime.now(timezone.utc) + timedelta(days=1), transport=t, credentials=FakeC(),
                file_loader=lambda fb: b"x" * fb.length, sleep=lambda s: None, **kw)


def pipeline_to_queued_posts(conn, tmp_path, slug="acc-carry"):
    sb = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path)}))
    pid = create_profile(conn, slug, "Carryover test", ["Fits standard cup holders"], is_demo=False)
    start_brief(conn, pid, {"product": "Carry", "audience": "x"})
    run_until_idle(conn, sb)
    appr = conn.execute("select id from approvals where profile_id=%s and kind='post_batch'", (pid,)).fetchone()["id"]
    approvals.decide(conn, appr, "approved")          # owner taps Approve while sandbox is ON ("nothing is posted")
    run_until_idle(conn, sb)
    conn.execute("update platform_accounts set status='connected', audited=true where profile_id=%s", (pid,))
    return pid, appr


# ---- 1. sandbox approvals never authorise live actions ---------------------------------------------------------------
def test_sandbox_carryover_approval_given_in_sandbox_never_posts_live(conn, tmp_path):
    """Port of sandbox_carryover.py: before the fix this printed `LIVE OUTCOME: posted` after 5 requests."""
    pid, appr = pipeline_to_queued_posts(conn, tmp_path)
    row = conn.execute("select given_in_sandbox, decided_at from approvals where id=%s", (appr,)).fetchone()
    assert row["given_in_sandbox"] is True and row["decided_at"] is not None
    sandbox_state.set_sandbox(conn, False, by="test")                  # the owner turns sandbox off ...
    live = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path), **LIVE}))
    post = conn.execute("select id, approval_id from posts where profile_id=%s and state='queued' order by id limit 1",
                        (pid,)).fetchone()
    t = FakeT()
    with pytest.raises(ApprovalRequired, match="sandbox was on"):
        live.publish.publish_post(conn, post["id"], approval_id=post["approval_id"], **live_kw(t))
    assert t.sent == []
    assert conn.execute("select state from posts where id=%s", (post["id"],)).fetchone()["state"] == "queued"
    # ... and gets a fresh approval to give with sandbox off; that one may post
    renewal = conn.execute("select id from approvals where renewed_from=%s", (appr,)).fetchone()["id"]
    approvals.decide(conn, renewal, "approved")
    run_until_idle(conn, live, types=["publishing.post_approved"])
    post = conn.execute("select id, approval_id from posts where id=%s", (post["id"],)).fetchone()
    assert post["approval_id"] == renewal
    out = live.publish.publish_post(conn, post["id"], approval_id=renewal, **live_kw(t))
    assert out.state == "posted" and t.sent


def test_approval_decided_before_sandbox_was_turned_off_is_refused(conn):
    pid = create_profile(conn, "t1", "T1", [])
    sandbox_state.set_sandbox(conn, False)
    aid = conn.execute("insert into approvals(profile_id, kind, payload, state) values (%s,'post_batch',%s,'approved') "
                       "returning id", (pid, Jsonb({"video_id": 1}))).fetchone()["id"]
    guard.require_approval(conn, aid, guard.POST_KIND, pid, 1, live=True)           # valid now
    sandbox_state.set_sandbox(conn, True)
    with pytest.raises(ApprovalRequired, match="sandbox switch is on"):
        guard.require_approval(conn, aid, guard.POST_KIND, pid, 1, live=True)
    sandbox_state.set_sandbox(conn, False)                                          # off again: fresh approvals needed
    with pytest.raises(ApprovalRequired, match="predates"):
        guard.require_approval(conn, aid, guard.POST_KIND, pid, 1, live=True)
    guard.require_approval(conn, aid, guard.POST_KIND, pid, 1, live=False)          # still fine for sandbox recording


def test_the_sandbox_stamp_and_decision_time_cannot_be_rewritten(conn):
    pid = create_profile(conn, "t2", "T2", [])
    aid = conn.execute("insert into approvals(profile_id, kind, payload) values (%s,'post_batch',%s) returning id",
                       (pid, Jsonb({"video_id": 1}))).fetchone()["id"]
    approvals.decide(conn, aid, "approved")
    sandbox_state.set_sandbox(conn, False)
    conn.execute("update approvals set given_in_sandbox=false, decided_at=now() + interval '1 day' where id=%s", (aid,))
    row = conn.execute("select given_in_sandbox, decided_at from approvals where id=%s", (aid,)).fetchone()
    assert row["given_in_sandbox"] is True and row["decided_at"] < datetime.now(timezone.utc)
    with pytest.raises(ApprovalRequired):
        guard.require_approval(conn, aid, guard.POST_KIND, pid, 1, live=True)


def test_missing_sandbox_row_counts_as_sandbox_on(conn):
    conn.execute("delete from settings where key='sandbox_state'")
    assert sandbox_state.get(conn).on is True
    pid = create_profile(conn, "t3", "T3", [])
    aid = conn.execute("insert into approvals(profile_id, kind, payload, state) values (%s,'post_batch',%s,'approved') "
                       "returning id", (pid, Jsonb({"video_id": 1}))).fetchone()["id"]
    assert conn.execute("select given_in_sandbox from approvals where id=%s", (aid,)).fetchone()["given_in_sandbox"] is True


def ad_world(conn, *, adset=False, ends_in_h=24):
    pid = create_profile(conn, "ads", "Ads", [], is_demo=True)
    vid = conn.execute("insert into videos(profile_id, state, is_demo) values (%s,'made',true) returning id", (pid,)).fetchone()["id"]
    tests = []
    for i in range(3):
        var = conn.execute("insert into variants(profile_id, video_id, label, storage_uri, meta, is_demo) "
                           "values (%s,%s,%s,'stub://v',%s,true) returning id", (pid, vid, f"Hook {i}", Jsonb({"size_bytes": 100}))).fetchone()["id"]
        tests.append(conn.execute(
            "insert into ad_tests(profile_id, variant_id, platform, phase, budget_usd, creative_ref, adset_ref, ends_at, is_demo) "
            "values (%s,%s,'reels','creative',5,%s,%s,%s,true) returning id",
            (pid, var, "cr" if True else None, f"as{i}" if adset else None,
             datetime.now(timezone.utc) + timedelta(hours=ends_in_h))).fetchone()["id"])
    conn.execute("insert into ad_accounts(profile_id, provider, external_ref, status) values (%s,'meta','act_1','connected')", (pid,))
    return pid, vid, tests


TERMS = {"variants": 3, "daily_usd_each": 5.0, "total_daily_usd": 15.0, "hours": 48.0, "max_total_usd": 30.0}


def approve_raw(conn, pid, kind, payload):
    return conn.execute("insert into approvals(profile_id, kind, payload, state, is_demo) values (%s,%s,%s,'approved',true) "
                        "returning id", (pid, kind, Jsonb(payload))).fetchone()["id"]


def meta(env):
    return get_plugin("ads", "meta", settings=load_settings(env), recorder=SandboxRecorder())


def test_sandbox_approved_ad_test_and_budget_move_are_refused_live(conn):
    pid, vid, tests = ad_world(conn, adset=True)
    test_appr = approve_raw(conn, pid, "ad_test", {"video_id": vid, **TERMS})       # given in sandbox
    move_appr = approve_raw(conn, pid, "budget_move", {"video_id": vid, "moves": [
        {"test_id": tests[0], "to_usd": 15.0, "max_extra_total_usd": 10.0}]})
    sandbox_state.set_sandbox(conn, False)
    t = FakeT()
    ads = meta({"HOOKYARD_SANDBOX": "0", "HOOKYARD_COST_CAP_USD": "1000"})
    with pytest.raises(ApprovalRequired):
        ads.start_test(conn, vid, approval_id=test_appr, transport=t, credentials=FakeC(), sleep=lambda s: None)
    with pytest.raises(ApprovalRequired):
        ads.change_budget(conn, tests[0], 15.0, approval_id=move_appr, transport=t, credentials=FakeC(), sleep=lambda s: None)
    assert t.sent == []


def test_a_post_batch_approval_never_covers_an_ad_test(conn):
    pid, vid, tests = ad_world(conn)
    post_appr = approve_raw(conn, pid, "post_batch", {"video_id": vid})
    with pytest.raises(ApprovalRequired):
        meta({}).start_test(conn, vid, approval_id=post_appr)
    big = approve_raw(conn, pid, "ad_test", {"video_id": vid, **TERMS, "max_total_usd": 10.0})   # states less than the test needs
    with pytest.raises(ApprovalRequired, match="larger than approval"):
        meta({}).start_test(conn, vid, approval_id=big)


# ---- 2. the cost cap covers everything that costs money ----------------------------------------------------------------
def test_cap_zero_blocks_every_paid_action_even_live_with_fresh_approvals(conn):
    pid, vid, tests = ad_world(conn, adset=True)
    sandbox_state.set_sandbox(conn, False)
    test_appr = approve_raw(conn, pid, "ad_test", {"video_id": vid, **TERMS})       # fresh, sandbox off
    move_appr = approve_raw(conn, pid, "budget_move", {"video_id": vid, "moves": [
        {"test_id": tests[0], "to_usd": 15.0, "max_extra_total_usd": 10.0}]})
    t = FakeT()
    ads = meta({"HOOKYARD_SANDBOX": "0"})                                            # cap defaults to 0
    assert ads.paid is True
    with pytest.raises(CostCapExceeded):
        ads.start_test(conn, vid, approval_id=test_appr, transport=t, credentials=FakeC(), sleep=lambda s: None)
    with pytest.raises(CostCapExceeded):
        ads.change_budget(conn, tests[0], 15.0, approval_id=move_appr, transport=t, credentials=FakeC(), sleep=lambda s: None)
    with pytest.raises(CostCapExceeded):
        ads.upload_creative(conn, tests[1], approval_id=test_appr, transport=t, credentials=FakeC(), sleep=lambda s: None)
    assert t.sent == [] and conn.execute("select count(*) n from cost_ledger").fetchone()["n"] == 0


def test_ad_spend_counts_its_maximum_against_the_cap_and_is_booked(conn):
    pid, vid, tests = ad_world(conn)
    conn.execute("update ad_tests set adset_ref=null")
    sandbox_state.set_sandbox(conn, False)
    test_appr = approve_raw(conn, pid, "ad_test", {"video_id": vid, **TERMS})
    t = FakeT(lambda m, u: HttpResponse(200, {"id": "x1", "success": True}))
    ads = meta({"HOOKYARD_SANDBOX": "0", "HOOKYARD_COST_CAP_USD": "40"})
    assert ads.start_test(conn, vid, approval_id=test_appr, transport=t, credentials=FakeC(), sleep=lambda s: None)["state"] == "started"
    booked = conn.execute("select amount_usd, slot, note from cost_ledger").fetchall()
    assert len(booked) == 1 and float(booked[0]["amount_usd"]) == 30.0 and booked[0]["slot"] == "ads"   # 3 x $5 x 48 h
    # a budget increase now: +$10/day for a day would make 40.01+ > 40 -> refused before any request
    move_appr = approve_raw(conn, pid, "budget_move", {"video_id": vid, "moves": [
        {"test_id": tests[0], "to_usd": 15.0, "max_extra_total_usd": 20.0}]})
    n = len(t.sent)
    with pytest.raises(CostCapExceeded):
        ads.change_budget(conn, tests[0], 15.0, approval_id=move_appr, transport=t, credentials=FakeC(), sleep=lambda s: None)
    assert len(t.sent) == n
    # pausing costs nothing and is allowed
    pause = approve_raw(conn, pid, "budget_move", {"video_id": vid, "moves": [{"test_id": tests[1], "to_usd": 0.0}]})
    assert ads.change_budget(conn, tests[1], 0.0, approval_id=pause, transport=t, credentials=FakeC(), sleep=lambda s: None)["state"] == "moved"


def test_budget_proposal_states_per_day_total_and_the_pauses():
    from hookyard_engine.departments.testing import proposal_summary, remaining_days
    now = datetime(2026, 12, 14, tzinfo=timezone.utc)
    assert remaining_days(now + timedelta(hours=12), now) == 1.0 and remaining_days(now + timedelta(hours=72), now) == 3.0
    text = proposal_summary(3, 30.0, 60.0, 3, 15.0, 48)
    assert "per day" in text and "$60 in total" in text and "also pauses 3 losing ads" in text


def test_modal_budget_uses_this_months_ledger_and_the_meter_factor(conn):
    now = datetime.now(timezone.utc)
    conn.execute("insert into cost_ledger(ts, slot, plugin, amount_usd) values (%s,'avatar','modal_presenter',1.5)", (now,))
    conn.execute("insert into cost_ledger(ts, slot, plugin, amount_usd) values (%s,'avatar','modal_presenter',9)",
                 (budgets.month_start(now) - timedelta(days=2),))                    # last month: not counted
    budgets.check_modal(conn, 0.0, 0.1, "t", env={})                                 # (1.5 + 0.1) x 3 = 4.8 <= 5
    with pytest.raises(budgets.ModalBudgetExhausted):
        budgets.check_modal(conn, 0.0, 0.2, "t", env={})                             # 5.1 > 5
    # raising the Modal budget above the free credit needs cash headroom: with cap 0 it stays at the free credit
    assert budgets.modal_budget_usd(0.0, {"HOOKYARD_MODAL_MONTHLY_USD": "30"}) == 5.0
    assert budgets.modal_budget_usd(10.0, {"HOOKYARD_MODAL_MONTHLY_USD": "30"}) == 15.0
    assert budgets.modal_budget_usd(0.0, {"HOOKYARD_MODAL_MONTHLY_USD": "2"}) == 2.0
    with pytest.raises(budgets.ModalBudgetExhausted):
        budgets.check_modal(None, 0.0, 0.0, "t", env={})                             # no ledger: refuse
    budgets.mark_modal_exhausted(conn, "workspace billing cycle spend limit reached")
    with pytest.raises(budgets.ModalBudgetExhausted, match="spend limit"):
        budgets.check_modal(conn, 0.0, 0.0, "t", env={})
    conn.execute("delete from settings where key='modal_budget'")
    with pytest.raises(budgets.ModalBudgetExhausted, match="paused"):
        budgets.check_modal(conn, 0.0, 0.0, "t", env={"HOOKYARD_MODAL_PAUSED_UNTIL": "2999-01-01"})
    budgets.check_modal(conn, 0.0, 0.0, "t", env={"HOOKYARD_MODAL_PAUSED_UNTIL": "2000-01-01"})   # in the past: no pause


def test_modal_presenter_checks_the_monthly_budget_before_any_remote_call(conn):
    p = get_plugin("avatar", "modal_presenter", settings=load_settings({}))
    assert p.paid is True
    p.tracker.conn = conn
    conn.execute("insert into cost_ledger(slot, plugin, amount_usd) values ('avatar','modal_presenter',2)")   # x3 = 6 > 5
    with pytest.raises(budgets.ModalBudgetExhausted):
        p.render_many("p01", [("one", Media(b"RIFF", 3.0, "audio/wav"), "hi")])
    assert p.sync_score(b"mp4") == {"error": "ModalBudgetExhausted"}
    k = get_plugin("voice", "modal_kokoro", settings=load_settings({}))
    k.tracker.conn = conn
    with pytest.raises(budgets.ModalBudgetExhausted):
        k.synthesize("hello")


class OutOfCredit(Avatar):
    """A Modal-like presenter whose account has hit Modal's own spend limit."""
    name, paid, renders_mp4 = "modal_presenter", True, False

    def list_avatars(self):
        return [{"id": "p01", "name": "P"}]

    def render(self, avatar_id, audio, script):
        self.require_modal_budget(1.0, "test render")
        raise AssertionError("must not be reached")


def test_presenter_job_waits_for_gpu_budget_instead_of_failing(conn, tmp_path):
    plugins = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path)}))
    plugins._cache["avatar"] = OutOfCredit(settings=plugins.settings, tracker=plugins.tracker, recorder=plugins.recorder)
    pid = create_profile(conn, "gpu", "GPU", [])
    sid = conn.execute("insert into scripts(profile_id, body) values (%s,'hello there') returning id", (pid,)).fetchone()["id"]
    uri = plugins.storage.put("v.wav", b"RIFF....")
    conn.execute("insert into cost_ledger(slot, plugin, amount_usd) values ('avatar','modal_presenter',5)")
    jid = queue.enqueue(conn, "creators.render", {"script_id": sid, "presenter": "p01", "voice_uri": uri, "voice_s": 2.0},
                        profile_id=pid)
    assert run_once(conn, plugins)
    job = conn.execute("select status, attempts, last_error from jobs where id=%s", (jid,)).fetchone()
    assert job["status"] == budgets.WAITING_FOR_GPU and job["attempts"] == 0 and "Modal" in job["last_error"]
    assert not run_once(conn, plugins)                                    # parked: not picked up again
    assert conn.execute("select count(*) n from agent_log where status='waiting_for_you' and message like 'waiting for GPU budget%%'").fetchone()["n"] == 1
    assert queue.release_waiting(conn, budgets.WAITING_FOR_GPU) == 1
    assert conn.execute("select status from jobs where id=%s", (jid,)).fetchone()["status"] == "queued"


# ---- 3. no duplicate public posts -----------------------------------------------------------------------------------------
def reels_world(conn):
    pid = create_profile(conn, "dup", "Dup", [], is_demo=True)
    vid = conn.execute("insert into videos(profile_id, state, duration_s, is_demo) values (%s,'made',20,true) returning id", (pid,)).fetchone()["id"]
    var = conn.execute("insert into variants(profile_id, video_id, label, storage_uri, meta, is_demo) values (%s,%s,'Hook A','stub://a',%s,true) "
                       "returning id", (pid, vid, Jsonb({"size_bytes": 1000}))).fetchone()["id"]
    acct = {}
    for platform in ("reels", "shorts", "tiktok"):
        acct[platform] = conn.execute("insert into platform_accounts(profile_id, platform, handle, external_ref, status, audited, is_demo) "
                                      "values (%s,%s,%s,'ig1','connected',true,true) returning id", (pid, platform, f"h_{platform}")).fetchone()["id"]
    sandbox_state.set_sandbox(conn, False)
    appr = approve_raw(conn, pid, "post_batch", {"video_id": vid})
    posts = {p: conn.execute("insert into posts(profile_id, variant_id, video_id, platform, account_id, state, approval_id, ai_label, is_demo) "
                             "values (%s,%s,%s,%s,%s,'queued',%s,true,true) returning id", (pid, var, vid, p, a, appr)).fetchone()["id"]
             for p, a in acct.items()}
    return pid, vid, appr, posts


def ig_platform(published: dict):
    def fn(method, url):
        if url.endswith("/media") and method == "POST":
            return HttpResponse(200, {"id": "cont1"})
        if "media_publish" in url:
            published["n"] += 1
            published["state"] = "PUBLISHED"
            return HttpResponse(200, {"id": "media1"})
        if "cont1" in url and method == "GET":
            return HttpResponse(200, {"status_code": published.get("state", "FINISHED")})
        return HttpResponse(200, {"data": []})
    return fn


def test_dup_post_live_send_inside_a_transaction_is_refused_before_any_request(conn):
    """Port of dup_post.py, attempt 1: the worker used to wrap the send in the job's transaction."""
    pid, vid, appr, posts = reels_world(conn)
    t = FakeT(ig_platform({"n": 0}))
    pub = get_plugin("publish", "router", settings=load_settings(LIVE), recorder=SandboxRecorder())
    with pytest.raises(Refusal, match="transaction"):
        with conn.transaction():
            pub.publish_post(conn, posts["reels"], approval_id=appr, **live_kw(t))
    assert t.sent == [] and conn.execute("select state from posts where id=%s", (posts["reels"],)).fetchone()["state"] == "queued"


def test_dup_post_failure_after_the_platform_accepted_never_sends_twice(conn, monkeypatch):
    """Port of dup_post.py: a failure after the send used to roll the post back to queued; the retry sent it again
    (platform requests went 2 then 4). Now the claim, the container id and 'create request sent' are committed first;
    the retry reconciles with the platform and publishes nothing new."""
    from hookyard_engine.platforms import publisher
    pid, vid, appr, posts = reels_world(conn)
    published = {"n": 0}
    t = FakeT(ig_platform(published))
    pub = get_plugin("publish", "router", settings=load_settings(LIVE), recorder=SandboxRecorder())
    real_finish = publisher.PlatformPublisher._finish

    def crash(self, conn_, post_id, **kw):
        if kw.get("state") == "posted":
            raise RuntimeError("simulated failure after the send (connection drop)")
        return real_finish(self, conn_, post_id, **kw)
    monkeypatch.setattr(publisher.PlatformPublisher, "_finish", crash)
    with pytest.raises(RuntimeError):
        pub.publish_post(conn, posts["reels"], approval_id=appr, **live_kw(t))
    monkeypatch.setattr(publisher.PlatformPublisher, "_finish", real_finish)
    row = conn.execute("select state, external_id, publish_token, create_sent_at from posts where id=%s", (posts["reels"],)).fetchone()
    assert row["state"] == "publishing" and row["external_id"] == "cont1" and row["publish_token"] and row["create_sent_at"]
    assert published["n"] == 1
    # a second worker while the heartbeat is fresh: refused, nothing sent
    n = len(t.sent)
    with pytest.raises(DuplicatePost):
        pub.publish_post(conn, posts["reels"], approval_id=appr, **live_kw(t))
    assert len(t.sent) == n
    # after the visibility timeout: reconciled from the platform's status, not sent again
    conn.execute("update posts set heartbeat_at = clock_timestamp() - interval '1 hour' where id=%s", (posts["reels"],))
    out = pub.publish_post(conn, posts["reels"], approval_id=appr, **live_kw(t))
    assert out.state == "posted" and published["n"] == 1
    assert sum("rupload" in u for _, u in t.sent) == 1 and sum(u.endswith("/media") for _, u in t.sent) == 1


def test_unknown_outcome_without_a_platform_id_goes_to_needs_check(conn):
    from hookyard_engine.platforms.errors import PlatformError
    pid, vid, appr, posts = reels_world(conn)

    def yt(method, url):
        if "uploadType" in url or method == "POST":
            return HttpResponse(200, {}, {"Location": "https://youtube.googleapis.com/upload/x"})
        raise PlatformError(None, "network_error", "connection reset during the upload")   # no answer: did it land?
    t = FakeT(yt)
    pub = get_plugin("publish", "router", settings=load_settings(LIVE), recorder=SandboxRecorder())
    out = pub.publish_post(conn, posts["shorts"], approval_id=appr, **live_kw(t, retries=1))
    row = conn.execute("select state, check_reason from posts where id=%s", (posts["shorts"],)).fetchone()
    assert out.state == "needs_check" and row["state"] == "needs_check" and "check the account" in row["check_reason"]
    n = len(t.sent)
    with pytest.raises(DuplicatePost):
        pub.publish_post(conn, posts["shorts"], approval_id=appr, **live_kw(t))
    assert len(t.sent) == n


def test_worker_runs_the_live_send_outside_the_job_transaction_and_heartbeats(conn, tmp_path, monkeypatch):
    """Through the real worker: post_one is long-running, so the claim is committed before the platform is called;
    a handler failure after the send leaves the post publishing (never queued) and the retry does not resend."""
    from hookyard_engine.departments import publishing as pub_dept
    pid, vid, appr, posts = reels_world(conn)
    published = {"n": 0}
    t = FakeT(ig_platform(published))
    plugins = PluginSet(load_settings({**LIVE, "HOOKYARD_STORAGE_DIR": str(tmp_path)}))
    router = plugins.publish
    orig = router.publish_post
    seen = {}

    def spy(conn_, post_id, **kw):
        seen["autocommit"] = conn_.autocommit
        seen["beat"] = kw.get("on_beat") is not None
        kw.update(transport=t, credentials=FakeC(), file_loader=lambda fb: b"x" * fb.length, sleep=lambda s: None)
        out = orig(conn_, post_id, **kw)
        raise RuntimeError("agent_log insert failed after the send")
    monkeypatch.setattr(router, "publish_post", spy)
    plugins.storage.put("a", b"x" * 1000)
    queue.enqueue(conn, "publishing.post_one", {"post_id": posts["reels"]}, profile_id=pid, is_demo=True, idempotency_key="p1")
    assert run_once(conn, plugins)
    assert seen == {"autocommit": True, "beat": True} and published["n"] == 1
    row = conn.execute("select state, external_id from posts where id=%s", (posts["reels"],)).fetchone()
    assert row["state"] == "posted" and row["external_id"] == "media1"           # committed: not rolled back to queued
    job = conn.execute("select status from jobs where idempotency_key='p1'").fetchone()
    assert job["status"] == "queued"                                            # the handler failure is retried ...
    conn.execute("update jobs set run_after=now() where idempotency_key='p1'")
    monkeypatch.setattr(router, "publish_post", lambda c, pid_, **kw: orig(c, pid_, **{**kw, **dict(
        transport=t, credentials=FakeC(), file_loader=lambda fb: b"x" * fb.length, sleep=lambda s: None)}))
    assert run_once(conn, plugins)
    assert published["n"] == 1 and len([u for _, u in t.sent if "media_publish" in u]) == 1   # ... and sends nothing
    assert pub_dept.post_one.__name__ == "post_one"


def test_tick_hands_stale_publishing_posts_to_reconcile_jobs(conn, tmp_path):
    pid, vid, appr, posts = reels_world(conn)
    conn.execute("update posts set state='publishing', external_id='cont1', heartbeat_at=clock_timestamp() - interval '1 hour' "
                 "where id=%s", (posts["reels"],))
    conn.execute("update posts set state='publishing', heartbeat_at=clock_timestamp() where id=%s", (posts["tiktok"],))
    plugins = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path)}))
    queue.enqueue(conn, "publishing.tick", {"as_of": datetime.now(timezone.utc).isoformat()}, profile_id=pid, idempotency_key="tk")
    run_once(conn, plugins)
    jobs = [r["payload"]["post_id"] for r in conn.execute("select payload from jobs where type='publishing.post_one'")]
    assert posts["reels"] in jobs and posts["tiktok"] not in jobs
