"""Read director and the directed-voice assembly. No model, no network: the stub_directed plug-in makes tones."""
import wave
import io

import pytest

from hookyard_engine import direction
from hookyard_engine.config import load_settings
from hookyard_engine.registry import get_plugin

SCRIPT = {"shots": [
    {"beat": "hook", "line": "Not sure where to start with your skincare routine?"},
    {"beat": "situation", "line": "Most advice online is pretty generic. You want something that fits your own habits."},
    {"beat": "point", "line": "At Lumavale, you share your routine and upload a few photos. Within 14 days, you get a personalized guide. It covers more than 40 skin checkpoints."},
    {"beat": "point", "line": "Membership is yearly, and you can cancel anytime. You even get an updated guide each year."},
    {"beat": "cta", "line": "See how the guide works at lumavale.example"}]}


def test_sentences_are_units_with_short_gaps_inside_a_beat_and_real_pauses_between_beats():
    r = direction.direct(SCRIPT)
    assert len(r.units) == 9
    assert r.units[0].pause_before_ms == 0
    same_beat = [u.pause_before_ms for u in r.units if not u.first_in_beat]
    new_beat = [u.pause_before_ms for u in r.units[1:] if u.first_in_beat]
    assert set(same_beat) == {direction.SENTENCE_GAP_MS}
    assert min(new_beat) >= 3 * direction.SENTENCE_GAP_MS
    assert r.units[1].pause_before_ms == direction.AFTER_HOOK_GAP_MS and r.units[-1].pause_before_ms == direction.BEFORE_CTA_GAP_MS


def test_hook_is_brighter_and_faster_and_the_call_to_action_clearer_and_slower():
    r = direction.direct(SCRIPT)
    hook, cta, mid = r.units[0], r.units[-1], r.units[2]
    assert hook.energy > mid.energy > cta.energy - 0.2 and hook.energy > cta.energy
    assert hook.pace > 1.0 > cta.pace
    assert hook.emphasis and hook.emphasis.lower() in hook.raw.lower()
    assert all(u.emphasis is None for u in r.units[1:])


def test_brand_pronunciation_and_web_address_are_spoken_forms():
    r = direction.direct(SCRIPT, pronunciations={"Lumavale": "Loo-ma-vale"}, product_name="Lumavale Skin Studio Personal Guide")
    assert r.units[-1].text == "See how the guide works at Loo ma vale dot example."
    assert r.units[-1].raw.endswith("lumavale.example.")                    # the captions keep the script's own spelling
    # the kit can say otherwise
    r2 = direction.direct(SCRIPT, pronunciations={"lumavale": "loom a vale"})
    assert "loom a vale dot example" in r2.units[-1].text
    # no kit entry and an all-capitals brand word: read as a word, and the address is still read out
    r3 = direction.direct({"shots": [{"beat": "cta", "line": "LUMAVALE explains. See lumavale.example"}]}, product_name="LUMAVALE Report")
    assert r3.units[0].text.startswith("Lumavale explains.") and r3.units[1].text == "See lumavale dot example."


def test_spoken_forms_contractions_numbers_hyphens():
    f = direction.spoken_forms
    assert f("You do not need it, it is easy and you are ready.") == "You don't need it, it's easy and you're ready."
    assert f("Over 160+ checks in 28 days") == "Over more than one hundred and sixty checks in twenty eight days"
    assert f("before-and-after views") == "before and after views"
    assert f("Cannot wait") == "Can't wait"
    assert f("Visit https://www.Example.com/shop now") == "Visit Example dot com slash shop now"
    assert direction.number_words(105) == "one hundred and five" and direction.number_words(2024) == "two thousand twenty four"


def test_key_word_prefers_an_explicit_choice_then_a_late_long_content_word():
    assert direction.key_word("Review your grooming routine against your facial structure.", "grooming") == "grooming"
    assert direction.key_word("Review your grooming routine against your facial structure.") == "structure"
    assert direction.key_word("Stop now.") is None


def test_a_script_without_beats_is_read_as_one_hook_beat():
    r = direction.direct({"body": "One thing. Another thing."})
    assert [u.beat for u in r.units] == ["hook", "hook"] and r.units[1].pause_before_ms == direction.SENTENCE_GAP_MS


def test_fit_pauses_scales_only_the_pauses_and_within_limits():
    r = direction.direct(SCRIPT)
    pauses = sum(u.pause_before_ms for u in r.units) / 1000
    assert direction.fit_pauses(r, 20.0, (24.0, 27.5)) == pytest.approx(min(1.5, (24.0 - 20.0) / pauses))
    assert direction.fit_pauses(r, 30.0, (24.0, 27.5)) == 0.6
    assert direction.fit_pauses(r, 22.0, (24.0, 27.5)) == 1.0           # 22 s of speech plus the pauses is inside the window


# ---- assembly (numpy only) -----------------------------------------------------------------------------------------
np = pytest.importorskip("numpy")


def _read(media):
    with wave.open(io.BytesIO(media.data)) as w:
        return np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype("float32") / 32768, w.getframerate()


def test_directed_plugin_reads_every_sentence_with_pauses_and_gives_word_times():
    v = get_plugin("voice", "stub_directed", settings=load_settings({}))
    m = v.read_script(SCRIPT, "tone-a", pronunciations={"Lumavale": "Loo-ma-vale"}, window=None, style="expressive")
    x, rate = _read(m)
    assert m.mime == "audio/wav" and abs(len(x) / rate - m.duration_s) < 0.01
    units = m.meta["units"]
    assert len(units) == 9 and all(b["start"] >= a["end"] for a, b in zip(units, units[1:]))
    gaps = [round(b["start"] - a["end"], 2) for a, b in zip(units, units[1:])]
    assert max(gaps) >= 0.6 and min(gaps) <= 0.2                     # beat pauses and in-beat gaps both exist in the audio
    words = m.meta["words"]
    assert [w["word"] for w in words][-3:] == ["vale", "dot", "example"]
    assert all(b["start"] >= a["start"] for a, b in zip(words, words[1:])) and m.meta["timing_source"] in ("sentence spans", "whisper.cpp")
    assert m.meta["voice_pauses"]["max_gap"] > 0.5                    # tells the edit stage to keep the beat pauses
    hook_hz, cta_hz = units[0]["params"]["hz"], units[-1]["params"]["hz"]
    assert hook_hz > cta_hz                                           # the hook was given a brighter setting than the call to action


def test_same_seed_same_audio_and_pauses_fit_the_window_without_resynthesis():
    v = get_plugin("voice", "stub_directed", settings=load_settings({}))
    a = v.read_script(SCRIPT, "tone-a", window=None, seed=3)
    b = v.read_script(SCRIPT, "tone-a", window=None, seed=3)
    assert a.data == b.data
    assert v.read_script(SCRIPT, "tone-a", window=None, seed=4).data != a.data
    speech = a.duration_s - sum(u.pause_before_ms for u in direction.direct(SCRIPT).units) / 1000
    w = v.read_script(SCRIPT, "tone-a", window=(speech + 4.0, speech + 4.5), seed=3)
    assert w.meta["pause_scale"] != 1.0 and speech + 3.9 < w.duration_s < speech + 4.6


def test_a_line_read_is_one_hook_beat_and_the_plain_interface_still_works():
    v = get_plugin("voice", "stub_directed", settings=load_settings({}))
    m = v.read_line("Message the care team from your dashboard", "tone-b", pronunciations={})
    assert len(m.meta["units"]) == 1 and m.duration_s > 0.5
    assert v.synthesize("Hello there.").meta["engine"] == "stub_directed"


def test_trim_level_fade_and_crossfade_helpers():
    from plugins.voice import _directed as d
    x = np.concatenate([np.zeros(2000), 0.5 * np.sin(np.arange(8000) * 0.1), np.zeros(2000)]).astype("float32")
    t = d.trim_edges(x, 16000)
    assert 8000 < len(t) < 8000 + 2 * int(d.KEEP_EDGE_S * 16000) + 5
    y = d.level(t, 0.55)
    assert abs(20 * np.log10(np.sqrt(np.mean(y ** 2))) - d.LEVEL_TARGET_DBFS) < 0.2
    z = d.fade(y, 16000)
    assert abs(z[0]) < 1e-6 and abs(z[-1]) < 1e-6
    pcm, spans = d.assemble([z, z], [0, 20], 16000)                   # 20 ms gap: crossfaded, so shorter than back to back
    assert len(pcm) < 2 * len(z) and spans[1][0] < spans[0][1]
    pcm2, spans2 = d.assemble([z, z], [0, 500], 16000)
    assert abs((spans2[1][0] - spans2[0][1]) - 0.5) < 0.001


def test_voice_stage_with_a_directed_voice_passes_the_pause_hint_on_and_reads_the_hooks(conn, tmp_path):
    import json

    from hookyard_engine import departments  # noqa: F401
    from hookyard_engine.db import create_profile
    from hookyard_engine.pipeline import start_brief
    from hookyard_engine.registry import PluginSet
    from hookyard_engine.worker import run_until_idle
    plugins = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path / "s"), "HOOKYARD_VOICE": "stub_directed"}))
    pid = create_profile(conn, "directed", "Directed", ["Fits standard cup holders"])
    start_brief(conn, pid, {"product": "Carry", "audience": "x"}, variants=2)
    run_until_idle(conn, plugins, types=["trends.scan", "scripts.hooks", "scripts.scripts", "creators.cast", "voice.synthesize"])
    job = conn.execute("select payload from jobs where type='creators.render'").fetchone()
    p = job["payload"]
    assert p["voice_pauses"]["max_gap"] > 0.5 and p["voice_mime"] == "audio/wav" and p["voice_words"]
    assert p["hook_audio"] and all(h["mime"] == "audio/wav" for h in p["hook_audio"].values())
    assert json.dumps(p)           # serialisable


@pytest.mark.parametrize("name", ["kokoro_directed", "chatterbox", "chatterbox_turbo", "qwen3tts", "stub_directed"])
def test_every_directed_plugin_loads_without_its_model_and_casts_by_group(name):
    """Importing a plug-in must not import torch or the model package; casting is the engine's own deterministic caster."""
    v = get_plugin("voice", name, settings=load_settings({}))
    assert v.directed and v.list_voices() and not v.supports_speed
    for grp in ("woman", "man"):
        pick = v.cast_voice("h01", grp)
        assert pick in v.list_voices()
    assert {"neutral", "expressive"} <= set(v.STYLES)


def test_kokoro_directed_offers_only_livelier_english_stock_voices_and_the_old_plugin_is_unchanged():
    d = get_plugin("voice", "kokoro_directed", settings=load_settings({}))
    ids = [v["id"] for v in d.list_voices()]
    assert ids[0] == "af_bella" and set(ids) <= {v["id"] for v in get_plugin("voice", "kokoro", settings=load_settings({})).list_voices()}
    assert load_settings({}).plugin_name("voice") == "stub"                              # default unchanged
    k = get_plugin("voice", "kokoro", settings=load_settings({}))
    assert not getattr(k, "directed", False) and k.supports_speed


def test_edit_keeps_a_directed_voices_beat_pauses_on_the_first_attempt_only():
    from hookyard_engine.departments.edit import Adjust, EditInputs, initial_adjust
    plain = EditInputs("p.mp4", "v.wav", [])
    assert initial_adjust(plain) == Adjust()                                      # today's 0.35 s / 0.20 s
    directed = EditInputs("p.mp4", "v.wav", [], voice_pauses={"max_gap": 0.85, "keep_gap": 0.5, "other": 1})
    a = initial_adjust(directed)
    assert (a.max_gap, a.keep_gap) == (0.85, 0.5)
    from hookyard_engine.media.timeline import trim_silences
    kept = trim_silences([(3.0, 3.6)], 10.0, max_gap=a.max_gap, keep_gap=a.keep_gap)     # a 0.6 s beat pause survives
    assert sum(b - a_ for a_, b in kept) > 9.5
    squeezed = trim_silences([(3.0, 3.6)], 10.0, max_gap=0.35, keep_gap=0.2)
    assert sum(b - a_ for a_, b in squeezed) < sum(b - a_ for a_, b in kept) - 0.3     # today's settings would have cut it to 0.2 s


def test_round_two_plugins_load_without_their_models():
    cf = get_plugin("voice", "chatterbox_female", settings=load_settings({}))
    assert cf.directed and set(cf.STYLES) == {"calm", "lively"} and cf.list_voices()[0]["group"] == "woman" and cf.group_by_beat
    kd = get_plugin("voice", "kokoro_directed", settings=load_settings({}))
    assert "natural" in kd.STYLES and kd.unit_params(type("U", (), {"beat": "hook", "emphasis": "x"})(), "natural") == {"speed": 0.92, "stress": False}


def test_grouping_by_beat_joins_the_sentences_of_a_beat_into_one_text():
    r = direction.direct(SCRIPT, pronunciations={"Lumavale": "Loo-ma-vale"})
    kd = get_plugin("voice", "kokoro_directed", settings=load_settings({}))
    plain = kd.groups(r, "expressive")
    grouped = kd.groups(r, "natural")
    assert len(plain) == len(r.units) == 9 and len(grouped) == sum(u.first_in_beat for u in r.units) < len(plain)
    assert sum(len(g.text) for g in grouped) >= sum(len(u.text) for u in r.units)
    assert all(g.index == i for i, g in enumerate(grouped)) and r.units[2].text not in r.units[0].text
