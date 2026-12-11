import pytest

from hookyard_engine.config import load_settings
from hookyard_engine.registry import get_plugin
from hookyard_engine.safety import CostCapExceeded, SandboxRefused
from hookyard_engine.slots import Brain


def test_sandbox_defaults_on_and_parses_flags():
    assert load_settings({}).sandbox is True
    assert load_settings({"HOOKYARD_SANDBOX": ""}).sandbox is True
    for off in ("0", "false", "FALSE", "no", "off"):
        assert load_settings({"HOOKYARD_SANDBOX": off}).sandbox is False
    assert load_settings({"HOOKYARD_SANDBOX": "1"}).sandbox is True


def test_publish_in_sandbox_records_and_does_not_go_live(settings, monkeypatch):
    p = get_plugin("publish", settings=settings)
    called = []
    monkeypatch.setattr(p, "_publish_live", lambda **kw: called.append(kw))
    res = p.publish("stub://v", "tiktok", "cap")
    assert res["state"] == "sandboxed" and not called
    assert len(p.recorder.entries) == 1
    e = p.recorder.entries[0]
    assert e["action"] == "publish" and e["executed"] is False and e["payload"]["platform"] == "tiktok"


def test_ads_in_sandbox_record_every_live_action(settings, monkeypatch):
    a = get_plugin("ads", settings=settings)
    for name in ("_upload_ad_live", "_move_budget_live", "_fetch_stats_live"):
        monkeypatch.setattr(a, name, lambda *x, **k: pytest.fail("live call in sandbox"))
    assert a.upload_ad("stub://v", "tiktok", 5)["state"] == "sandboxed"
    assert a.move_budget("x", 50)["state"] == "sandboxed"
    assert set(a.fetch_stats("x")) == {"hold_3s", "ctr"}  # recorded stats, not live
    assert [e["action"] for e in a.recorder.entries] == ["upload_ad", "move_budget"]


def test_sandbox_off_allows_live_path():
    s = load_settings({"HOOKYARD_SANDBOX": "0"})
    p = get_plugin("publish", settings=s)
    assert p.publish("stub://v", "reels", "c")["state"] == "posted"
    assert p.recorder.entries == []


def test_require_live_refuses_in_sandbox(settings):
    p = get_plugin("publish", settings=settings)
    with pytest.raises(SandboxRefused):
        p.require_live("custom", {"a": 1})
    assert p.recorder.entries[0]["action"] == "custom"


def test_sandbox_log_file(tmp_path, monkeypatch):
    log = tmp_path / "s.jsonl"
    monkeypatch.setenv("HOOKYARD_SANDBOX_LOG", str(log))
    p = get_plugin("publish", settings=load_settings({}))
    p.publish("stub://v", "shorts", "c")
    assert '"action": "publish"' in log.read_text()


class PaidBrain(Brain):
    name, paid = "paid-test", True

    def complete(self, prompt, system=None): return "ok"
    def generate_hooks(self, brief, n, allowed_claims): return []
    def write_script(self, hook, brief, allowed_claims): return {}


def test_cost_cap_zero_refuses_paid_plugins(settings):
    p = PaidBrain(settings=settings)
    ran = []
    with pytest.raises(CostCapExceeded):
        p.paid_call(0.01, lambda: ran.append(1))
    with pytest.raises(CostCapExceeded):
        p.paid_call(0, lambda: ran.append(1))  # paid plug-in with $0 cap refuses even a free-looking call
    assert not ran


def test_cost_cap_allows_until_exceeded():
    p = PaidBrain(settings=load_settings({"HOOKYARD_COST_CAP_USD": "1.00"}))
    assert p.paid_call(0.6, lambda: "a") == "a"
    assert p.tracker.spent_usd == pytest.approx(0.6)
    with pytest.raises(CostCapExceeded):
        p.paid_call(0.6, lambda: "b")
    assert p.tracker.spent_usd == pytest.approx(0.6)


def test_bad_cap_values_fail_closed():
    for bad in ("abc", "-5", ""):
        assert load_settings({"HOOKYARD_COST_CAP_USD": bad}).cost_cap_usd == 0.0


def test_free_plugin_with_zero_cost_needs_no_cap(settings):
    p = get_plugin("brain", settings=settings)
    assert p.paid is False
    assert p.paid_call(0, lambda: 1) == 1
