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


# ---- quality-v2: owner's defaults, one request per video (script + hook lines), persistent daily ledger, fallback record ----------
HOOKS = [("11", "Check your routine against a written guide."), ("12", "Your skincare routine deserves a plan.")]


def three_part_wav(rate=24000) -> bytes:
    """Base read (9 s with one short inner pause), 1.3 s gap, hook 1 (2 s), 1.3 s gap, hook 2 (2 s)."""
    t = np.arange(int(15.6 * rate)) / rate
    x = 0.3 * np.sin(2 * np.pi * 220 * t)
    for a, b in [(3.0, 3.4), (9.0, 10.3), (12.3, 13.6)]:
        x[int(a * rate):int(b * rate)] = 0
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate)
        w.writeframes((x * 32767).astype("<i2").tobytes())
    return buf.getvalue()


def test_owner_defaults_sulafat_and_the_owners_style_prompt_and_every_presenter_gets_that_voice(plug):
    assert plug.default_voice() == "Sulafat"
    assert plug.cast_voice("h01", "woman")["id"] == "Sulafat" and plug.cast_voice("h07")["id"] == "Sulafat"
    assert "warm, upbeat American woman in her late twenties talking to camera" in plug.style_note and "not an announcer" in plug.style_note
    assert plug.daily_limit == 8


def test_script_and_all_hook_lines_are_one_request_and_the_take_is_cut_at_the_gaps(plug, monkeypatch):
    script_posts(plug, [interactions_reply(three_part_wav())])
    base, hooks = plug.read_bundle(SCRIPT, HOOKS, "Sulafat", pronunciations=PRON, product_name="Lumavale", window=None)
    assert len(plug.calls) == 1 and base.meta["requests_used"] == 1 and all(h.meta["requests_used"] == 0 for h in hooks.values())
    text = plug.calls[0][1]["input"][0]["content"][0]["text"]
    assert text.endswith("Your skincare routine deserves a plan.") and "Check your routine against a written guide." in text
    assert text.count("\n\n") >= 4                               # beats of the script, then each hook line as its own paragraph
    assert set(hooks) == {"11", "12"} and base.meta["split"] == "longest silences"
    assert 7.5 < base.duration_s < 10 and 1.5 < hooks["11"].duration_s < 2.6 and 1.5 < hooks["12"].duration_s < 2.6
    assert base.meta["fallback"] is None and base.meta["timing_source"].startswith("spread")     # no whisper.cpp in the unit test: said so


def test_the_cut_follows_whisper_word_times_when_they_exist(plug, monkeypatch):
    def fake_words(wav, spoken):          # 0.3 s a word, 0.9 s after the last word of each part
        out, t = [], 0.0
        sizes = [len(v) for v in fake_words.sizes]
        edges = {sum(sizes[:k + 1]) for k in range(len(sizes))} if len(spoken) == sum(sizes) else set()
        for i, w in enumerate(spoken, 1):
            out.append({"word": w, "start": round(t, 3), "end": round(t + 0.25, 3)})
            t += 0.3 + (0.9 if i in edges else 0.0)
        return out

    import plugins.voice._directed as dd
    parts_seen = []
    real_split = plug._split

    def spy(wav, readings):
        fake_words.sizes = [__import__("re").findall(r"[A-Za-z0-9']+", r.text) for r in readings]
        parts_seen.append(len(readings))
        return real_split(wav, readings)
    monkeypatch.setattr(dd, "whisper_words", fake_words)
    monkeypatch.setattr(plug, "_split", spy)
    wav = interactions_reply(three_part_wav())
    script_posts(plug, [wav])
    base, hooks = plug.read_bundle(SCRIPT, HOOKS, "Sulafat", pronunciations=PRON, window=None)
    assert parts_seen == [3] and base.meta["split"] == "whisper.cpp guide + nearest silence" and base.meta["timing_source"] == "whisper.cpp"
    assert base.meta["split_info"]["cuts_s"] and not base.meta["split_info"].get("guide_unusable")
    assert abs(base.meta["split_info"]["cuts_s"][0] - 9.3) < 0.3 and abs(base.meta["split_info"]["cuts_s"][1] - 11.9) < 0.3      # the middle of the gaps (after the 0.6 s tightening)
    assert base.meta["words"][0]["start"] < 0.1
    assert [w["word"] for w in hooks["11"].meta["words"]][:2] == ["Check", "your"] and hooks["11"].meta["words"][0]["start"] < 0.1
    assert hooks["12"].meta["words"][-1]["word"] == "plan"


def test_a_failed_bundle_falls_back_to_kokoro_style_voice_for_every_part_and_says_so(plug):
    quota = g.GeminiTTSError("HTTP 429 RESOURCE_EXHAUSTED", 429, "RESOURCE_EXHAUSTED", retry_after=40000)
    script_posts(plug, [quota] * 3)
    base, hooks = plug.read_bundle(SCRIPT, HOOKS, "Sulafat", pronunciations=PRON, window=None)
    assert base.meta["fallback"]["plugin"] == "stub_directed" and base.meta["fallback"]["requested"] == "gemini_tts"
    assert set(hooks) == {"11", "12"} and all(h.meta["fallback"]["reason"].startswith("HTTP 429") for h in hooks.values())


def test_the_daily_ledger_survives_the_run_counts_in_pacific_days_and_stops_at_the_cap(plug, monkeypatch, tmp_path):
    from datetime import datetime, timezone
    led = tmp_path / "ledger.json"
    monkeypatch.setenv("HOOKYARD_GEMINI_LEDGER", str(led))
    day = g.quota_day()
    led.write_text(f'{{"days": {{"{day}": 7}}, "log": []}}')
    plug.daily_limit = 8
    script_posts(plug, [interactions_reply(three_part_wav())])
    plug.read_bundle(SCRIPT, HOOKS, "Sulafat", pronunciations=PRON, window=None)
    import json
    data = json.loads(led.read_text())
    assert data["days"][day] == 8 and data["log"][-1]["http"] == 200 and data["log"][-1]["model"] == "gemini-3.8-flash-tts"
    plug.calls.clear()                                              # a different text: the cache cannot help, the cap must
    base, hooks = plug.read_bundle({"shots": [{"beat": "hook", "line": "A new line."}]}, HOOKS[:1], "Sulafat", window=None)
    assert plug.calls == [] and "daily cap" in base.meta["fallback"]["reason"]
    # 23:30 Pacific on the 11th is already the 12th in UTC: the quota day is the Pacific one
    assert g.quota_day(datetime(2026, 12, 12, 6, 30, tzinfo=timezone.utc)) == "2026-12-11"
    assert g.quota_day(datetime(2026, 12, 12, 9, 0, tzinfo=timezone.utc)) == "2026-12-12"


def test_the_old_plain_ledger_format_still_reads_and_the_seed_never_lowers_a_count(tmp_path):
    import sys
    sys.path.insert(0, "ci")
    import gemini_ledger as gl
    p = tmp_path / "l.json"
    p.write_text('{"2026-12-12": 3}')
    assert gl.load(p)["days"] == {"2026-12-12": 3}
    out = gl.restore(tmp_path / "r.json", "2026-12-12:2")        # no token: starts empty, then seeds
    assert out["days"] == {"2026-12-12": 2}


def _run_voice_stage(conn, tmp_path, monkeypatch, replies, key=True):
    from hookyard_engine import departments  # noqa: F401
    from hookyard_engine.db import create_profile
    from hookyard_engine.pipeline import start_brief
    from hookyard_engine.registry import PluginSet
    from hookyard_engine.worker import run_until_idle
    if key:
        monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")
    else:
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("HOOKYARD_TTS_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("HOOKYARD_GEMINI_LEDGER", str(tmp_path / "ledger.json"))
    monkeypatch.setenv("HOOKYARD_GEMINI_TTS_FALLBACK", "stub_directed")
    monkeypatch.delenv("HOOKYARD_WHISPER_CLI", raising=False)
    sent = []
    it = iter(replies)

    def post(self, url, body, k):
        sent.append(body)
        r = next(it)
        if isinstance(r, Exception):
            raise r
        return r
    monkeypatch.setattr(g.Plugin, "_post", post)
    plugins = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path / "s"), "HOOKYARD_VOICE": "gemini_tts"}))
    pid = create_profile(conn, "gem", "Gem", ["Fits standard cup holders"])
    start_brief(conn, pid, {"product": "Carry", "audience": "x"}, variants=2)
    run_until_idle(conn, plugins, types=["trends.scan", "scripts.hooks", "scripts.scripts", "creators.cast", "voice.synthesize"])
    res = conn.execute("select result from jobs where type='voice.synthesize'").fetchone()["result"]
    payload = conn.execute("select payload from jobs where type='creators.render'").fetchone()["payload"]
    return sent, res, payload


def test_voice_stage_makes_one_gemini_request_for_the_script_and_all_hook_lines(conn, tmp_path, monkeypatch):
    sent, res, payload = _run_voice_stage(conn, tmp_path, monkeypatch, [interactions_reply(three_part_wav())] * 3)
    assert len(sent) == 1 and res["voice"]["requests"] == 1 and res["voice"]["fallback"] is None
    assert res["voice"]["voice_id"] == "Sulafat" and res["voice"]["model"] == "gemini-3.8-flash-tts"
    assert sent[0]["generation_config"]["speech_config"] == [{"voice": "Sulafat"}]
    assert res["hooks_read"] == len(payload["hook_audio"]) and payload["voice_words"]


def test_voice_stage_records_the_fallback_in_the_job_result_when_the_quota_is_used_up(conn, tmp_path, monkeypatch):
    quota = g.GeminiTTSError("HTTP 429 RESOURCE_EXHAUSTED", 429, "RESOURCE_EXHAUSTED", retry_after=40000)
    sent, res, payload = _run_voice_stage(conn, tmp_path, monkeypatch, [quota] * 3)
    fb = res["voice"]["fallback"]
    assert fb["plugin"] == "stub_directed" and "429" in fb["reason"] and fb["requested"] == "gemini_tts"
    assert [r["http"] for r in res["voice"]["request_log"]] == [429, 429, 429]
    assert res["hooks_read"] == len(payload["hook_audio"])


def test_voice_stage_without_a_key_falls_back_with_zero_requests(conn, tmp_path, monkeypatch):
    sent, res, _ = _run_voice_stage(conn, tmp_path, monkeypatch, [], key=False)
    assert sent == [] and "GEMINI_API_KEY" in res["voice"]["fallback"]["reason"]


def test_make_video_and_engine_run_default_to_the_owners_voice_and_presenter(monkeypatch):
    import pathlib
    import sys
    sys.path.insert(0, "ci")
    for k in ("HOOKYARD_VOICE", "HOOKYARD_AVATAR", "HOOKYARD_MOTION_RENDERER"):
        monkeypatch.delenv(k, raising=False)
    import make_video as mv
    mv.env_setup(pathlib.Path("/tmp/hk-env-test"))
    import os
    assert (os.environ["HOOKYARD_VOICE"], os.environ["HOOKYARD_AVATAR"], os.environ["HOOKYARD_MOTION_RENDERER"]) == ("gemini_tts", "auto", "full")
    root = pathlib.Path(__file__).resolve().parents[1] / ".github" / "workflows"
    mk = (root / "make-video.yml").read_text()
    assert "GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}" in mk and "branches: [main, dev, quality-v2" in mk
    er = (root / "engine-run.yml").read_text()
    assert "GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}" in er and "HOOKYARD_VOICE: ${{ vars.HOOKYARD_VOICE || 'gemini_tts' }}" in er


def test_an_alignment_that_puts_a_part_before_the_end_of_the_previous_one_is_not_trusted_the_silences_cut_instead(plug, monkeypatch):
    import re
    import plugins.voice._directed as dd

    def confused(wav, spoken):            # every word 0.2 s apart, and the whole take thinks the hooks repeat the script's start
        return [{"word": w, "start": round(0.2 * i, 3), "end": round(0.2 * i + 0.15, 3)} for i, w in enumerate(spoken)] \
            if len(spoken) < 20 else [{"word": w, "start": 0.2 * (i % 9), "end": 0.2 * (i % 9) + 0.15} for i, w in enumerate(spoken)]
    monkeypatch.setattr(dd, "whisper_words", confused)
    script_posts(plug, [interactions_reply(three_part_wav())])
    base, hooks = plug.read_bundle(SCRIPT, HOOKS, "Sulafat", pronunciations=PRON, window=None)
    assert base.meta["fallback"] is None and base.meta["split"] == "longest silences"
    assert "guide_unusable" in base.meta["split_info"] and len(plug.calls) == 1 and set(hooks) == {"11", "12"}
