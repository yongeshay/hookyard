import io
import json
import os
import re

import pytest

from gpu import budget
from gpu.engines import DEFAULT_ENGINE, ENGINES, FACES
from hookyard_engine.casting import cast_voice
from hookyard_engine.config import load_settings
from hookyard_engine.registry import get_plugin
from plugins.voice import _kokoro_core as kokoro_core

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_voice_caster_is_deterministic_and_respects_group():
    voices = kokoro_core.VOICES
    a = cast_voice("p01", voices, "woman")
    assert a == cast_voice("p01", list(reversed(voices)), "woman")  # order of the list does not matter
    assert a["group"] == "woman"
    assert cast_voice("p02", voices, "man")["group"] == "man"
    picks = {cast_voice(f"p{i:02d}", voices)["id"] for i in range(40)}
    assert len(picks) > 4  # spreads presenters over several voices
    with pytest.raises(ValueError):
        cast_voice("x", [])


def test_stub_voice_has_word_timings_and_caster(settings):
    v = get_plugin("voice", settings=settings)
    m = v.synthesize("hello there friend")
    assert [w["word"] for w in m.meta["words"]] == ["hello", "there", "friend"]
    assert v.cast_voice("stub-avatar-01", "man")["id"] == "stub-b"


def test_kokoro_voices_are_distinct_and_selectable():
    ids = [v["id"] for v in kokoro_core.VOICES]
    assert len(ids) == len(set(ids)) >= 8
    assert {v["group"] for v in kokoro_core.VOICES} == {"woman", "man"}
    s = load_settings({"HOOKYARD_VOICE": "kokoro"})
    p = get_plugin("voice", settings=s)
    assert p.name == "kokoro" and len(p.list_voices()) == len(ids)
    assert get_plugin("voice", "modal_kokoro", settings=s).list_voices() == p.list_voices()
    with pytest.raises(ValueError):
        kokoro_core.synthesize("hi", "not-a-voice")


@pytest.mark.skipif(not os.environ.get("HOOKYARD_TEST_KOKORO"), reason="set HOOKYARD_TEST_KOKORO=1 to run real TTS")
def test_kokoro_real_synthesis():
    out = kokoro_core.synthesize("Meet the Fernwick Clip Lamp.", "af_heart")
    assert out["wav"][:4] == b"RIFF" and 1.0 < out["duration_s"] < 6.0
    assert out["words"] and out["words"][0]["start"] is not None


def test_stub_avatar_flags_ai_presenter(settings):
    a = get_plugin("avatar", settings=settings)
    faces = a.list_avatars()
    assert all(f["voice_group"] in {"woman", "man"} for f in faces)
    from hookyard_engine.slots import Media
    m = a.render(faces[0]["id"], Media(b"x", 3.0), "script")
    assert m.meta["ai_generated_presenter"] is True


def test_gallery_is_synthetic_adult_and_varied():
    g = json.load(open(os.path.join(ROOT, "plugins/avatar/presenters.json")))
    ps = g["presenters"]
    assert len(ps) >= 8 and len({p["id"] for p in ps}) == len(ps)
    assert {p["voice_group"] for p in ps} == {"woman", "man"}
    neg = g["negative"].lower()
    for word in ("child", "teenager", "minor", "celebrity"):
        assert word in neg
    for p in ps:
        text = (p["subject"] + " " + p["set"]).lower()
        assert re.search(r"\b(twenties|thirties|forties|fifties|sixties)\b", text), p["id"]
        assert not re.search(r"\b(teen|girl|boy|child|celebrity|famous|style of|looks like)\b", text), p["id"]
    assert g["height"] > g["width"]  # portrait, 9:16-friendly


def test_modal_presenter_lists_gallery_and_refuses_without_budget(monkeypatch):
    monkeypatch.delenv("HOOKYARD_MODAL_GPU_S", raising=False)
    p = get_plugin("avatar", "modal_presenter", settings=load_settings({}))
    assert [a["id"] for a in p.list_avatars()][:2] == ["p01", "p02"]
    assert p.engine() == DEFAULT_ENGINE
    with pytest.raises(budget.BudgetRefused):
        p.budget()
    monkeypatch.setenv("HOOKYARD_AVATAR_ENGINE", "nope")
    with pytest.raises(ValueError):
        p.engine()


class FakeVolume:
    def __init__(self):
        self.files = {}

    def read_file(self, path):
        if path not in self.files:
            raise FileNotFoundError(path)
        yield self.files[path]

    def batch_upload(self, force=False):
        vol = self

        class Batch:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def put_file(self, fh, path):
                vol.files[path] = fh.read() if isinstance(fh, io.IOBase) else open(fh, "rb").read()
        return Batch()


def test_modal_volume_storage_roundtrip_unguessable_and_stable(monkeypatch):
    monkeypatch.setenv("HOOKYARD_STORAGE_URL", "https://example.modal.run/")
    st = get_plugin("storage", "modal_volume", settings=load_settings({}))
    st._vol = FakeVolume()
    uri = st.put("profiles/1/footage/9.mp4", b"video")
    m = re.match(r"^https://example\.modal\.run/f/([A-Za-z0-9_-]{32})\.mp4$", uri)
    assert m, uri
    assert st.get("profiles/1/footage/9.mp4") == b"video" and st.exists("profiles/1/footage/9.mp4")
    assert st.put("profiles/1/footage/9.mp4", b"v2") == uri  # same key keeps its link
    assert not st.exists("profiles/1/footage/10.mp4")
    with pytest.raises(FileNotFoundError):
        st.get("nope.mp4")
    for bad in ("../x", "/abs", "a/../b", "a//b", ""):
        with pytest.raises(ValueError):
            st.put(bad, b"x")


def test_engines_have_known_gpus_and_licences():
    for e in list(ENGINES.values()) + [FACES]:
        assert e["gpu"] in budget.GPU_RATE and e["licence"]
    # gpu/hk_modal.py declares the container size the cost model assumes
    src = open(os.path.join(ROOT, "gpu/hk_modal.py")).read()
    assert f"GPU_CPU, GPU_MEM_MB = {budget.DEFAULT_CORES}, {int(budget.DEFAULT_MEM_GIB * 1024)}" in src


def test_every_modal_function_has_a_timeout_and_short_scaledown():
    for name in os.listdir(os.path.join(ROOT, "gpu")):
        if not name.startswith("app_"):
            continue
        src = open(os.path.join(ROOT, "gpu", name)).read()
        decorators = re.findall(r"@app\.(?:function|cls)\((.*?)\)\n", src, flags=re.S)
        assert decorators, name
        for d in decorators:
            assert "timeout=" in d and "scaledown_window=" in d, (name, d)
