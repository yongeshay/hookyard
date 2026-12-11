"""Gemini TTS plug-in with the HTTP call stubbed: one request for the whole script, cache, retry and fallback rules, the audio
read from both response shapes, pause tightening. No network, no key, no model."""
import base64
import io
import wave

import numpy as np
import pytest

from hookyard_engine import direction
from hookyard_engine.config import load_settings
from hookyard_engine.registry import get_plugin
from plugins.voice import gemini_tts as g

SCRIPT = {"shots": [{"beat": "hook", "line": "Not sure where to start with your skincare routine?"},
                    {"beat": "situation", "line": "You want to know why. You look for a way."},
                    {"beat": "cta", "line": "See how it works at lumavale.example"}]}
PRON = {"Lumavale": "Loo-ma-vale"}


def tone_wav(secs=6.0, gap_at=3.0, gap=1.5, rate=24000) -> bytes:
    t = np.arange(int(secs * rate)) / rate
    x = 0.3 * np.sin(2 * np.pi * 220 * t)
    x[int(gap_at * rate):int((gap_at + gap) * rate)] = 0
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate)
        w.writeframes((x * 32767).astype("<i2").tobytes())
    return buf.getvalue()


def interactions_reply(wav: bytes) -> dict:
    return {"steps": [{"type": "model_input"}, {"type": "model_output", "content": [{"type": "audio", "data": base64.b64encode(wav).decode()}]}]}


def generate_content_reply(wav: bytes) -> dict:
    pcm = wav[44:]
    return {"candidates": [{"content": {"parts": [{"inlineData": {"mimeType": "audio/L16;rate=24000", "data": base64.b64encode(pcm).decode()}}]}}],
            "usageMetadata": {"candidatesTokenCount": 150}}


@pytest.fixture
def plug(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")
    monkeypatch.setenv("HOOKYARD_TTS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("HOOKYARD_GEMINI_TTS_FALLBACK", "stub_directed")
    monkeypatch.delenv("HOOKYARD_WHISPER_CLI", raising=False)
    p = get_plugin("voice", "gemini_tts", settings=load_settings({}))
    p._sleep = lambda s: None
    p.calls = []
    return p


def script_posts(plug, replies):
    """Make _post answer from `replies` (dicts, or GeminiTTSError instances to raise), recording (url, body)."""
    it = iter(replies)

    def post(url, body, key):
        plug.calls.append((url, body))
        r = next(it)
        if isinstance(r, Exception):
            raise r
        return r
    plug._post = post


def test_the_whole_script_goes_in_one_request_with_style_and_voice(plug):
    script_posts(plug, [interactions_reply(tone_wav())])
    m = plug.read_script(SCRIPT, "Sulafat", pronunciations=PRON, product_name="Lumavale", window=None)
    assert len(plug.calls) == 1 and m.meta["requests_used"] == 1 and m.meta["fallback"] is None
    url, body = plug.calls[0]
    assert url.endswith("/interactions") and body["model"] == "gemini-3.8-flash-tts"
    part = body["input"][0]["content"][0]
    assert "Not sure where to start with your skincare routine?" in part["text"] and "Loo ma vale dot example" in part["text"] and "\n\n" in part["text"]
    assert part["annotations"][0]["type"] == "speech_metadata" and "American woman" in part["annotations"][0]["style"]
    assert body["generation_config"]["speech_config"] == [{"voice": "Sulafat"}]
    assert m.mime == "audio/wav" and m.meta["voice_id"] == "Sulafat" and [w["word"] for w in m.meta["words"]][-3:] == ["vale", "dot", "example"]


def test_a_repeat_read_is_served_from_the_cache_without_a_request(plug):
    script_posts(plug, [interactions_reply(tone_wav())])
    plug.read_script(SCRIPT, "Sulafat", pronunciations=PRON, window=None)
    plug.calls.clear()
    again = plug.read_script(SCRIPT, "Sulafat", pronunciations=PRON, window=None)
    assert plug.calls == [] and again.meta["cache_hit"] is True and again.meta["requests_used"] == 0


def test_quota_used_up_moves_to_the_next_model_without_waiting_and_503_is_retried(plug):
    quota = g.GeminiTTSError("HTTP 429 RESOURCE_EXHAUSTED", 429, "RESOURCE_EXHAUSTED", retry_after=40000)
    busy = g.GeminiTTSError("HTTP 503 UNAVAILABLE", 503, "UNAVAILABLE")
    script_posts(plug, [quota, busy, generate_content_reply(tone_wav())])
    plug.max_requests = 4
    m = plug.read_script(SCRIPT, "Aoede", pronunciations=PRON, window=None)
    models = [c[1].get("model") or c[0].split("/models/")[1].split(":")[0] for c in plug.calls]
    assert models == ["gemini-3.8-flash-tts", "gemini-3.1-flash-tts-preview", "gemini-3.1-flash-tts-preview"]
    assert m.meta["model"] == "gemini-3.1-flash-tts-preview" and m.meta["api_shape"] == "generatecontent" and m.meta["requests_used"] == 3
    assert "generateContent" in plug.calls[2][0] and plug.calls[2][1]["generationConfig"]["responseModalities"] == ["AUDIO"]
    assert [r["http"] for r in m.meta["request_log"]] == [429, 503, 200]


def test_a_400_tries_the_other_request_shape_once(plug):
    script_posts(plug, [g.GeminiTTSError("HTTP 400 INVALID_ARGUMENT", 400, "INVALID_ARGUMENT"), generate_content_reply(tone_wav())])
    m = plug.read_script(SCRIPT, "Sulafat", pronunciations=PRON, window=None)
    assert [c[0].rsplit("/", 1)[1] for c in plug.calls][0] == "interactions" and "generateContent" in plug.calls[1][0]
    assert m.meta["api_shape"] == "generatecontent" and m.meta["model"] == "gemini-3.8-flash-tts"


def test_when_every_model_fails_the_read_falls_back_to_a_local_voice_and_says_so(plug):
    quota = g.GeminiTTSError("HTTP 429 RESOURCE_EXHAUSTED", 429, "RESOURCE_EXHAUSTED", retry_after=40000)
    script_posts(plug, [quota] * 6)
    plug.max_requests = 6
    m = plug.read_script(SCRIPT, "Sulafat", pronunciations=PRON, window=None)
    assert len(plug.calls) == 3 and m.meta["fallback"]["plugin"] == "stub_directed" and "429" in m.meta["fallback"]["reason"]
    assert m.meta["requests_used"] == 3 and m.duration_s > 3


def test_request_cap_and_daily_cap_stop_the_spending(plug):
    busy = g.GeminiTTSError("HTTP 503 UNAVAILABLE", 503, "UNAVAILABLE")
    script_posts(plug, [busy] * 10)
    plug.max_requests = 2
    m = plug.read_script(SCRIPT, "Sulafat", pronunciations=PRON, window=None)
    assert len(plug.calls) == 2 and "cap" in m.meta["fallback"]["reason"]
    plug.daily_limit = 2
    plug.calls.clear()
    plug.max_requests = 5
    m2 = plug.read_script({"shots": [{"beat": "hook", "line": "A different line."}]}, "Sulafat", window=None)
    assert plug.calls == [] and "daily cap" in m2.meta["fallback"]["reason"]


def test_no_key_means_fallback_not_a_crash(plug, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY")
    m = plug.read_script(SCRIPT, "Sulafat", pronunciations=PRON, window=None)
    assert m.meta["fallback"]["plugin"] == "stub_directed" and "GEMINI_API_KEY" in m.meta["fallback"]["reason"]


def test_long_silences_are_cut_back_without_touching_speech():
    x = np.frombuffer(tone_wav(8.0, 3.0, 2.5)[44:], dtype="<i2").astype("float32") / 32768
    y, pauses = g.tighten_pauses(x, 24000, max_pause=0.6)
    assert abs(len(x) - len(y) - int(1.9 * 24000)) < 480 and pauses == [0.6]
    assert np.sum(np.abs(y) > 0.1) == np.sum(np.abs(x) > 0.1)


def test_wav_and_raw_pcm_decode_to_the_same_samples():
    wav = tone_wav(1.0)
    assert np.allclose(g.pcm_from_wav(wav), g.pcm_from_wav(wav[44:]))


def test_the_plugin_loads_without_a_key_and_lists_women_only():
    v = get_plugin("voice", "gemini_tts", settings=load_settings({}))
    assert v.directed and {x["group"] for x in v.list_voices()} == {"woman"} and v.cast_voice("h01", "woman")["id"] in {x["id"] for x in v.list_voices()}


def test_round_two_trigger_file_is_parsed_and_the_gemini_request_cap_defaults_low():
    import sys
    sys.path.insert(0, "ci")
    import voice_ab2_params as p
    out = p.parse("# c\nprobe=yes\ngemini=A,B\nmax_requests=3\ncb=yes\nfinish=yes\npublish=yes\nraw_run=123\n")
    assert out["gemini"] == "A,B" and out["max_requests"] == "3" and out["cb"] == "yes" and out["publish"] == "yes" and out["raw_run"] == "123"
    off = p.parse("gemini=none\n")
    assert off["gemini"] == "" and off["cb"] == "" and off["publish"] == "" and off["max_requests"] == "2"


def test_gemini_cost_is_zero_on_the_free_tier_and_a_fraction_of_a_cent_to_a_few_cents_on_the_paid_one():
    import sys
    sys.path.insert(0, "ci")
    import voice_ab2 as ab2
    c = ab2.gemini_cost({"gemini": {"usage": {}}}, 25.0)
    assert c["free_tier_usd"] == 0.0 and 0.005 < c["paid_equivalent_usd"] < 0.01
