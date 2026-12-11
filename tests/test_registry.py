import pytest

from hookyard_engine.config import SLOTS, load_settings
from hookyard_engine.registry import PluginError, PluginSet, get_plugin
from hookyard_engine.slots import SLOT_INTERFACES


@pytest.mark.parametrize("slot", SLOTS)
def test_every_slot_has_a_working_stub(slot, settings):
    p = get_plugin(slot, settings=settings)
    assert isinstance(p, SLOT_INTERFACES[slot])
    assert p.name == "stub"


def test_default_settings_are_safe():
    s = load_settings({})
    assert s.sandbox is True and s.cost_cap_usd == 0.0
    assert all(v == "stub" for v in s.plugins.values())


def test_env_picks_implementation():
    s = load_settings({"HOOKYARD_BRAIN": "gemini", "HOOKYARD_GEMINI_MODEL": "some-model"})
    assert s.plugin_name("brain") == "gemini" and s.plugin_name("voice") == "stub"
    assert s.gemini_model == "some-model"
    assert get_plugin("brain", settings=s).name == "gemini"


def test_unknown_plugin_and_slot():
    with pytest.raises(PluginError):
        get_plugin("brain", "nope")
    with pytest.raises(PluginError):
        get_plugin("telepathy")
    with pytest.raises(PluginError):
        get_plugin("brain", "../etc")


def test_pluginset_shares_tracker_and_recorder(settings):
    ps = PluginSet(settings)
    assert ps.publish.recorder is ps.ads.recorder and ps.brain.tracker is ps.voice.tracker


def test_stubs_are_deterministic(settings):
    a, b = get_plugin("brain", settings=settings), get_plugin("brain", settings=settings)
    brief = {"product": "Glow"}
    assert a.generate_hooks(brief, 5, ["x"]) == b.generate_hooks(brief, 5, ["x"])
    v = get_plugin("voice", settings=settings)
    assert v.synthesize("hello there").data == v.synthesize("hello there").data


def test_storage_stub_roundtrip_and_traversal(tmp_path):
    s = load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path)})
    st = get_plugin("storage", settings=s)
    uri = st.put("a/b.bin", b"hi")
    assert uri == "stub://a/b.bin" and st.get("a/b.bin") == b"hi" and st.exists("a/b.bin")
    with pytest.raises(ValueError):
        st.put("../evil", b"x")


def test_gemini_plugin_parses_response_without_network(monkeypatch):
    s = load_settings({"HOOKYARD_BRAIN": "gemini", "HOOKYARD_GEMINI_MODEL": "m1"})
    p = get_plugin("brain", settings=s)
    seen = {}

    def fake_post(url, body, key):
        seen["url"] = url
        return {"candidates": [{"content": {"parts": [{"text": '```json\n[{"text": "Hi", "angle": "a", "claims": []}]\n```'}]}}]}

    monkeypatch.setattr(p, "_post", fake_post)
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-test")
    hooks = p.generate_hooks({"product": "x"}, 3, [])
    assert hooks == [{"text": "Hi", "angle": "a", "technique": "", "rank": 99, "claims": []}]
    assert seen["url"].endswith("/v1beta/models/m1:generateContent")


def test_gemini_requires_key(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    p = get_plugin("brain", "gemini", settings=load_settings({}))
    with pytest.raises(Exception) as e:
        p.complete("hi")
    assert "GEMINI_API_KEY" in str(e.value)
