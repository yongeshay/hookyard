"""Real synthesis with each directed plug-in on one short line. Slow (model weights, minutes of CPU): marked `slow`, so ci.yml
never runs it. Run by hand in an environment that has the model package:
    HOOKYARD_SLOW_TESTS=1 python -m pytest -q tests/test_voice_slow.py -k kokoro
"""
import io
import wave

import pytest

from hookyard_engine.config import load_settings
from hookyard_engine.registry import get_plugin

pytestmark = pytest.mark.slow
LINE = {"shots": [{"beat": "hook", "line": "Not sure where to start with your skincare routine?"}, {"beat": "cta", "line": "See how it works at lumavale.example"}]}


@pytest.mark.parametrize("plugin,voice,package", [("kokoro_directed", "af_bella", "kokoro"), ("chatterbox", "default", "chatterbox"), ("chatterbox_turbo", "default", "chatterbox"),
                                                  ("qwen3tts", "vivian", "qwen_tts")])
def test_a_directed_plugin_speaks_the_line(plugin, voice, package):
    pytest.importorskip(package)
    v = get_plugin("voice", plugin, settings=load_settings({}))
    m = v.read_script(LINE, voice, pronunciations={"Lumavale": "Loo-ma-vale"}, window=None, seed=1)
    with wave.open(io.BytesIO(m.data)) as w:
        assert w.getnchannels() == 1 and w.getframerate() == v.rate
    assert 3.0 < m.duration_s < 14.0 and len(m.meta["units"]) == 2
    assert [w["word"] for w in m.meta["words"]][-3:] == ["vale", "dot", "example"]
    again = v.read_script(LINE, voice, pronunciations={"Lumavale": "Loo-ma-vale"}, window=None, seed=1)
    assert abs(again.duration_s - m.duration_s) < 0.05                     # deterministic seeding (same hardware and threads)


def test_kokoro_natural_reads_the_line_in_af_heart():
    pytest.importorskip("kokoro")
    v = get_plugin("voice", "kokoro_directed", settings=load_settings({}))
    m = v.read_script(LINE, "af_heart", pronunciations={"Lumavale": "Loo-ma-vale"}, window=None, style="natural", seed=1)
    assert 3.0 < m.duration_s < 14.0 and m.meta["style"] == "natural" and len(m.meta["units"]) == 2


def test_chatterbox_female_speaks_on_a_synthetic_kokoro_reference(tmp_path, monkeypatch):
    pytest.importorskip("chatterbox")
    pytest.importorskip("kokoro")
    monkeypatch.setenv("HOOKYARD_VOICE_REF_DIR", str(tmp_path))
    v = get_plugin("voice", "chatterbox_female", settings=load_settings({}))
    m = v.read_script(LINE, "kokoro-ref", pronunciations={"Lumavale": "Loo-ma-vale"}, window=None, style="calm", seed=1)
    assert 3.0 < m.duration_s < 16.0 and list(tmp_path.glob("ref-af_heart-*.wav"))


@pytest.mark.skipif(not __import__("os").environ.get("GEMINI_API_KEY") or __import__("os").environ.get("HOOKYARD_ONLINE_TTS") != "1",
                    reason="spends one of the free tier's few daily TTS requests: set HOOKYARD_ONLINE_TTS=1 and GEMINI_API_KEY")
def test_gemini_tts_online_one_short_read(tmp_path, monkeypatch):
    monkeypatch.setenv("HOOKYARD_TTS_CACHE_DIR", str(tmp_path))
    monkeypatch.setenv("HOOKYARD_GEMINI_TTS_MAX_REQUESTS", "1")
    monkeypatch.setenv("HOOKYARD_GEMINI_TTS_FALLBACK", "none")
    v = get_plugin("voice", "gemini_tts", settings=load_settings({}))
    m = v.read_script(LINE, "Sulafat", pronunciations={"Lumavale": "Loo-ma-vale"}, window=None)
    assert 2.0 < m.duration_s < 14.0 and m.meta["requests_used"] == 1
