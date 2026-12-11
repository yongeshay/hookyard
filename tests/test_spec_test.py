"""Spec-test profiles (a private test of a brand you are not affiliated with): loader, hard refusal to schedule, publish or
advertise in every mode, row marks, and the chain stopping after the variants."""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from psycopg.types.json import Jsonb

from hookyard_engine import approvals, departments, sandbox_state  # noqa: F401
from hookyard_engine.brandkit import load_brief
from hookyard_engine.brands import SPEC_LABEL, is_spec_test, kit_extra, load, read_brand
from hookyard_engine.config import load_settings
from hookyard_engine.pipeline import start_brief
from hookyard_engine.platforms import guard, scheduler
from hookyard_engine.platforms.errors import Refusal, SpecTestRefused
from hookyard_engine.registry import PluginSet, get_plugin
from hookyard_engine.safety import SandboxRecorder
from hookyard_engine.worker import run_until_idle

ROOT = Path(__file__).resolve().parents[1]
BRAND = ROOT / "brands" / "sample-spec-test.json"


def kit():
    return read_brand(BRAND)


def spec_profile(conn, **kw):
    return load(conn, kit(), **kw)["profile_id"]


def test_the_brand_file_is_a_spec_test_and_keeps_its_rules():
    data = kit()
    assert data["spec_test"] is True and "not affiliated" in data["spec_note"].lower()
    extra = kit_extra(data)
    assert extra["spec_test"] and extra["spec_label"] == SPEC_LABEL
    assert extra["required_on_screen_disclaimer"] == "Results vary. Not a medical service."
    assert extra["cutaway_cards"] and extra["call_to_action"].startswith("See how")
    assert set(extra["banned_categories"]) == {"shaming", "outcome promise", "price", "social proof",
                                               "comparison or superlative", "medical or treatment", "minors"}
    assert extra["media"] == [] and extra["music"] == {"enabled": False}


def test_loader_creates_a_real_profile_once_and_is_idempotent(conn):
    first = load(conn, kit(), source="brands/sample-spec-test.json")
    assert first["created"] and first["changed"]
    again = load(conn, kit(), source="brands/sample-spec-test.json")
    assert not again["created"] and not again["changed"] and again["profile_id"] == first["profile_id"]
    pid = first["profile_id"]
    p = conn.execute("select * from profiles where id=%s", (pid,)).fetchone()
    assert p["is_demo"] is False and p["slug"] == "sample-spec-test" and len(p["allowed_claims"]) == 8
    assert conn.execute("select count(*)::int n from brand_kits where profile_id=%s", (pid,)).fetchone()["n"] == 1
    assert conn.execute("select value from settings where profile_id=%s and key='spec_test'", (pid,)).fetchone()["value"] is True
    brief = load_brief(conn, pid)
    assert brief["spec_test"] and brief["tone_rules"] and brief["banned_categories"] and brief["call_to_action"]
    # an edited file updates the same kit in place
    changed = kit()
    changed["call_to_action"] = "See how the guide works at lumavale.example today"
    assert load(conn, changed)["changed"]
    assert conn.execute("select count(*)::int n from brand_kits where profile_id=%s", (pid,)).fetchone()["n"] == 1


def test_brand_file_validation():
    from hookyard_engine.brands import BrandFileError
    with pytest.raises(BrandFileError):
        read_brand_dict({"slug": "Bad Slug", "name": "x", "product": {"name": "y"}, "allowed_claims": ["a"]})
    with pytest.raises(BrandFileError, match="spec_note"):
        read_brand_dict({"slug": "ok-slug", "name": "x", "product": {"name": "y"}, "allowed_claims": ["a"], "spec_test": True})


def read_brand_dict(d, tmp=Path("/tmp")):
    p = tmp / f"brand-{abs(hash(json.dumps(d, sort_keys=True)))}.json"
    p.write_text(json.dumps(d))
    return read_brand(p)


def test_spec_test_is_detected_from_the_setting_or_the_kit(conn):
    pid = spec_profile(conn)
    assert is_spec_test(conn, pid)
    conn.execute("delete from settings where profile_id=%s", (pid,))
    assert is_spec_test(conn, pid)                    # the kit alone is enough (fails closed)
    assert not is_spec_test(conn, None)


# ---- hard refusal in every mode -------------------------------------------------------------------------------------
def approved(conn, pid, kind, payload):
    return conn.execute("insert into approvals(profile_id, kind, payload, state) values (%s,%s,%s,'approved') returning id",
                        (pid, kind, Jsonb(payload))).fetchone()["id"]


@pytest.mark.parametrize("kind", [guard.POST_KIND, guard.AD_TEST_KIND, guard.BUDGET_KIND])
@pytest.mark.parametrize("live", [True, False])
def test_guard_refuses_spec_test_even_live_with_fresh_owner_approvals(conn, kind, live):
    pid = spec_profile(conn)
    sandbox_state.set_sandbox(conn, False, by="test")             # sandbox OFF in the database ...
    aid = approved(conn, pid, kind, {"video_id": 1})              # ... and an approval given after that
    with pytest.raises(SpecTestRefused):
        guard.require_approval(conn, aid, kind, pid, 1, live=live)
    assert issubclass(SpecTestRefused, Refusal)


def test_scheduler_and_publishing_queue_refuse_a_spec_test(conn, tmp_path):
    pid = spec_profile(conn)
    vid = conn.execute("insert into videos(profile_id, state) values (%s,'made') returning id", (pid,)).fetchone()["id"]
    with pytest.raises(SpecTestRefused):
        scheduler.schedule_video(conn, pid, vid, datetime.now(timezone.utc))
    from hookyard_engine import queue
    from hookyard_engine.worker import run_once
    queue.enqueue(conn, "publishing.queue", {"video_id": vid}, profile_id=pid, idempotency_key="pq1")
    plugins = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path), "HOOKYARD_SANDBOX": "0"}))
    run_once(conn, plugins, types=["publishing.queue"])
    job = conn.execute("select status, last_error from jobs where idempotency_key='pq1'").fetchone()
    assert job["last_error"].startswith("SpecTestRefused")
    assert conn.execute("select count(*)::int n from posts where profile_id=%s", (pid,)).fetchone()["n"] == 0
    assert conn.execute("select count(*)::int n from approvals where profile_id=%s", (pid,)).fetchone()["n"] == 0


def test_live_publish_and_ad_test_send_nothing_for_a_spec_test(conn, tmp_path):
    """Sandbox off on the runner and in the database, approvals given by the owner after that: still refused, and
    not one request leaves the process."""
    from test_acceptance_safety import FakeC, FakeT, live_kw
    pid = spec_profile(conn)
    sandbox_state.set_sandbox(conn, False, by="test")
    vid = conn.execute("insert into videos(profile_id, state) values (%s,'made') returning id", (pid,)).fetchone()["id"]
    var = conn.execute("insert into variants(profile_id, video_id, label, storage_uri, state, meta) values "
                       "(%s,%s,'Hook A','stub://v','done',%s) returning id", (pid, vid, Jsonb({"size_bytes": 100}))).fetchone()["id"]
    acc = conn.execute("insert into platform_accounts(profile_id, platform, handle, status, audited) values "
                       "(%s,'tiktok','@x','connected',true) returning id", (pid,)).fetchone()["id"]
    post_appr = approved(conn, pid, guard.POST_KIND, {"video_id": vid})
    post = conn.execute("insert into posts(profile_id, variant_id, video_id, account_id, platform, state, approval_id, "
                        "scheduled_for) values (%s,%s,%s,%s,'tiktok','queued',%s,now()) returning id",
                        (pid, var, vid, acc, post_appr)).fetchone()["id"]
    live = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path), "HOOKYARD_SANDBOX": "0", "HOOKYARD_PUBLISH": "router"}))
    t = FakeT()
    with pytest.raises(SpecTestRefused):
        live.publish.publish_post(conn, post, approval_id=post_appr, **live_kw(t))
    test_appr = approved(conn, pid, guard.AD_TEST_KIND, {"video_id": vid, "variants": 1, "daily_usd_each": 5.0,
                                                         "total_daily_usd": 5.0, "hours": 48.0, "max_total_usd": 10.0})
    ads = get_plugin("ads", "meta", settings=load_settings({"HOOKYARD_SANDBOX": "0", "HOOKYARD_COST_CAP_USD": "100"}),
                     recorder=SandboxRecorder())
    with pytest.raises(SpecTestRefused):
        ads.start_test(conn, vid, approval_id=test_appr, transport=t, credentials=FakeC(), sleep=lambda s: None)
    assert t.sent == []
    assert conn.execute("select state from posts where id=%s", (post,)).fetchone()["state"] == "queued"
    assert conn.execute("select count(*)::int n from cost_ledger").fetchone()["n"] == 0


def stub_friendly(data):
    """The offline stub brain writes "number 1" and "take ten seconds": fine for mechanics, but a tone-ruled kit rejects
    invented numbers, so these pipeline tests load the kit without its tone rules."""
    data = dict(data)
    data.update(tone_rules=[], audience="Adults")
    return data


def test_the_pipeline_stops_after_the_variants_and_marks_the_rows(conn, tmp_path):
    pid = load(conn, stub_friendly(kit()))["profile_id"]
    plugins = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path)}))
    start_brief(conn, pid, load_brief(conn, pid), n_hooks=12, variants=2, max_scripts=2)
    run_until_idle(conn, plugins)
    videos = conn.execute("select meta from videos where profile_id=%s", (pid,)).fetchall()
    assert videos and all(v["meta"]["spec_test"] is True for v in videos)
    assert conn.execute("select count(*)::int n from variants where profile_id=%s", (pid,)).fetchone()["n"] >= 1
    for t in ("posts", "ad_tests", "approvals"):
        assert conn.execute(f"select count(*)::int n from {t} where profile_id=%s", (pid,)).fetchone()["n"] == 0, t
    assert conn.execute("select count(*)::int n from jobs where profile_id=%s and type like 'publishing.%%'",
                        (pid,)).fetchone()["n"] == 0
    log = [r["message"] for r in conn.execute("select message from agent_log where profile_id=%s", (pid,)).fetchall()]
    assert any("spec test" in m for m in log)
    # the kit's own call to action is used word for word
    cta = load_brief(conn, pid)["call_to_action"]
    for s in conn.execute("select body, cta_text from scripts where profile_id=%s and status='approved'", (pid,)).fetchall():
        assert s["cta_text"] == cta and s["body"].endswith(cta)


def test_a_normal_profile_still_publishes_in_sandbox(conn, tmp_path):
    data = stub_friendly(kit())
    data.update(slug="not-spec", spec_test=False)
    data.pop("spec_note")
    pid = load(conn, data, is_demo=True)["profile_id"]
    assert not is_spec_test(conn, pid)
    plugins = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path)}))
    start_brief(conn, pid, load_brief(conn, pid), n_hooks=12, variants=2, max_scripts=2)
    run_until_idle(conn, plugins)
    assert conn.execute("select count(*)::int n from approvals where profile_id=%s and kind='post_batch'", (pid,)).fetchone()["n"] == 1


def test_scheduled_spec_profile_can_not_be_unblocked_by_removing_the_setting(conn):
    pid = spec_profile(conn)
    conn.execute("delete from settings where profile_id=%s", (pid,))
    sandbox_state.set_sandbox(conn, False, by="test")
    aid = approved(conn, pid, guard.POST_KIND, {"video_id": 1})
    with pytest.raises(SpecTestRefused):
        guard.require_approval(conn, aid, guard.POST_KIND, pid, 1, live=True)
