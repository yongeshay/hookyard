"""The free presenter route (local_musetalk, auto), storage without Modal (repo_samples), spec-test notices and
typographic cards in the edit, and the make-video plan maths. No model weights needed."""
import json
import os
import sys
from pathlib import Path

import pytest

from hookyard_engine.config import load_settings
from hookyard_engine.media import broll, captions as cap, safe
from hookyard_engine.registry import get_plugin

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ci"))


# ---- repo_samples storage ---------------------------------------------------------------------------------------------
@pytest.fixture
def samples_env(tmp_path, monkeypatch):
    monkeypatch.setenv("HOOKYARD_STORAGE_DIR", str(tmp_path / "store"))
    monkeypatch.setenv("HOOKYARD_SAMPLES_DIR", str(tmp_path / "samples"))
    monkeypatch.setenv("HOOKYARD_SAMPLES_FOLDER", "real/sample-spec-test")
    return tmp_path


def test_repo_samples_keeps_files_and_publishes_finished_videos_only(samples_env):
    st = get_plugin("storage", "repo_samples", settings=load_settings({}))
    u = st.put("profiles/3/voice/7.wav", b"RIFF")
    assert u == "repo-samples://profiles/3/voice/7.wav" and st.read_uri(u) == b"RIFF" and st.exists("profiles/3/voice/7.wav")
    assert st.media_key("profiles/3/voice/7.wav") == "profiles/3/voice/7.wav"
    assert not (samples_env / "samples").exists()
    v = st.put("profiles/3/videos/12.mp4", b"\x00" * 1000)
    st.put("profiles/3/variants/5-A.mp4", b"\x00" * 900)
    assert not v.startswith("http")                       # rows get no media_url
    assert st.media_key("profiles/3/videos/12.mp4") == "samples:real/sample-spec-test/video-12.mp4"
    assert st.media_key("profiles/3/variants/5-A.mp4") == "samples:real/sample-spec-test/variant-5-A.mp4"
    out = samples_env / "samples" / "real" / "sample-spec-test"
    assert sorted(p.name for p in out.iterdir()) == ["variant-5-A.mp4", "video-12.mp4"]


def test_repo_samples_refuses_a_finished_video_over_8_mb_and_bad_keys(samples_env):
    from plugins.storage.repo_samples import TooBigForSamples
    st = get_plugin("storage", "repo_samples", settings=load_settings({}))
    with pytest.raises(TooBigForSamples):
        st.put("profiles/3/videos/1.mp4", b"\x00" * 8_000_001)
    st.put("profiles/3/footage/1.mp4", b"\x00" * 8_000_001)     # intermediate files may be big
    with pytest.raises(ValueError):
        st.put("../escape.mp4", b"x")


# ---- presenters ---------------------------------------------------------------------------------------------------------
def test_presenter_gallery_is_synthetic_adults_with_a_record_of_how_they_were_made():
    meta = json.loads((ROOT / "assets" / "presenters" / "h01.json").read_text())
    assert meta["synthetic"] and meta["adult"] and not meta["real_person"] and meta["ai_generated_presenter"]
    g = meta["generation"]
    assert "minor" in g["negative"] and "celebrity" in g["negative"] and "stable-diffusion-xl-base-1.0" in meta["model"]
    for word in ("celebrity", "famous", "in the style of"):
        assert word not in g["prompt"]


def test_still_is_cropped_to_exact_9_by_16(tmp_path):
    cv2 = pytest.importorskip("cv2")
    np = pytest.importorskip("numpy")
    from plugins.avatar.local_musetalk import still_916
    for w, h in ((704, 1248), (768, 1344), (1080, 1080), (720, 1600)):
        p = tmp_path / f"{w}x{h}.png"
        cv2.imwrite(str(p), np.zeros((h, w, 3), np.uint8))
        s = still_916(p)
        hh, ww = s.shape[:2]
        assert ww % 2 == 0 and hh % 2 == 0 and abs(ww / hh - 9 / 16) < 0.01


def test_local_route_is_free_and_names_its_decoder(monkeypatch):
    monkeypatch.setenv("HOOKYARD_MUSETALK_DECODER", "taesd")
    av = get_plugin("avatar", "local_musetalk", settings=load_settings({}))
    assert av.paid is False and av.renders_mp4 and av.estimate_usd([20.0]) == 0.0
    assert av.engine() == "musetalk-local-taesd"
    monkeypatch.setenv("HOOKYARD_LOCAL_S_PER_S", "80")
    monkeypatch.setenv("HOOKYARD_LOCAL_LOAD_S", "60")
    assert av.estimate_runner_minutes([30.0]) == round((60 + 80 * 30) / 60, 1)


def test_auto_route_uses_the_cpu_when_modal_is_not_configured_or_out_of_budget(conn, monkeypatch):
    from hookyard_engine import budgets
    av = get_plugin("avatar", "auto", settings=load_settings({}))
    monkeypatch.delenv("MODAL_TOKEN_ID", raising=False)
    monkeypatch.delenv("MODAL_TOKEN_SECRET", raising=False)
    assert av.choose_route(conn, 0.0, "p01").name == "local_musetalk" and "not configured" in av.route_reason
    assert av.paid is False
    monkeypatch.setenv("MODAL_TOKEN_ID", "x")
    monkeypatch.setenv("MODAL_TOKEN_SECRET", "y")
    monkeypatch.delenv("HOOKYARD_MODAL_PAUSED_UNTIL", raising=False)
    assert av.choose_route(conn, 0.0, "p01").name == "modal_presenter" and av.paid is True
    assert av.choose_route(conn, 0.0, "h01").name == "local_musetalk"          # no Modal portrait for a CPU presenter
    budgets.mark_modal_exhausted(conn, "spend limit reached")
    assert av.choose_route(conn, 0.0, "p01").name == "local_musetalk" and "paused" in av.route_reason
    assert av.choose_route(None, 0.0, "p01").name == "local_musetalk"
    monkeypatch.setenv("HOOKYARD_AVATAR_AUTO", "local")
    assert av.choose_route(conn, 0.0, "p01").name == "local_musetalk"


def test_presenter_job_with_auto_does_not_park_when_modal_is_out(conn, tmp_path, monkeypatch):
    """Before: no Modal budget -> waiting_for_gpu_budget. With HOOKYARD_AVATAR=auto the job is filmed on the runner."""
    from hookyard_engine import budgets, departments  # noqa: F401
    from hookyard_engine.db import create_profile
    from hookyard_engine.departments import creators
    from hookyard_engine.slots import Media
    monkeypatch.delenv("MODAL_TOKEN_ID", raising=False)
    budgets.mark_modal_exhausted(conn, "spend limit reached")
    filmed = []

    class FakeLocal:
        name, renders_mp4, paid = "local_musetalk", True, False

        def engine(self):
            return "musetalk-local-taesd"

        def usage(self):
            return [{"seconds": 120.0, "usd": 0.0, "runner_minutes": 2.0, "what": "local_musetalk x1", "footage_s": 1.5}]

    av = get_plugin("avatar", "auto", settings=load_settings({}))
    monkeypatch.setattr(av, "_get", lambda name: filmed.append(name) or FakeLocal())

    class Ctx:
        conn_ = conn

        def __init__(self):
            self.conn, self.logs, self.costs = conn, [], []
            self.plugins = type("P", (), {"avatar": av, "settings": load_settings({})})()

        def log(self, *a):
            self.logs.append(a)

        def record_cost(self, slot, plugin, usd, note):
            self.costs.append((slot, plugin, usd, note))
    ctx = Ctx()
    route = creators.route_avatar(ctx, "h01")
    assert filmed == ["local_musetalk"] and route.paid is False
    creators._book_usage(ctx, route, 0)
    slot, plugin, usd, note = ctx.costs[0]
    assert usd == 0.0 and note.startswith("runner_minutes=2.0;") and plugin == "local_musetalk"
    _ = (create_profile, Media)


# ---- notices and cards ------------------------------------------------------------------------------------------------
def notices():
    return [{"kind": "spec_label", "text": "SPEC TEST · not affiliated with the brand"},
            {"kind": "disclaimer", "text": "Results vary. Not a medical service."}]


def test_notice_geometry_is_inside_the_safe_area_and_clear_of_captions_label_and_cards():
    m = cap.rough_measure
    ds = cap.notice_dialogues(10.0, notices(), m)
    assert [d.kind for d in ds] == ["spec_label", "disclaimer"]
    label = cap.label_dialogue(10.0, "top-left", m)
    two_lines = safe.caption_box([cap.CAPTION_MAX_W, cap.CAPTION_MAX_W], cap.LINE_HEIGHT)
    for d in ds:
        assert d.box.inside(safe.SAFE_BOX), d
        assert not d.box.overlaps(two_lines) and not d.box.overlaps(label.box)
        assert not d.box.overlaps(broll.product_box("card"))
    assert not ds[0].box.overlaps(ds[1].box)
    assert "\\an2" in ds[1].text and "Notice" in cap.build_ass(ds)
    assert cap.notice_dialogues(5.0, [{"kind": "other", "text": "x"}, {"kind": "disclaimer", "text": " "}], m) == []


def test_notice_checks_find_missing_or_overlapping_notices():
    from hookyard_engine.departments.edit import notice_checks
    ok = notice_checks({"caption": [200, 1090, 880, 1270], "label": [86, 246, 560, 306],
                        "spec_label": [86, 320, 780, 376], "disclaimer": [250, 1470, 830, 1526]}, ["spec_label", "disclaimer"])
    assert ok["ok"], ok
    bad = notice_checks({"caption": [200, 1090, 880, 1500], "label": [86, 246, 560, 306], "spec_label": None,
                         "disclaimer": [250, 1470, 830, 1526]}, ["spec_label", "disclaimer"])
    assert not bad["ok"] and "spec_label not drawn" in bad["problems"] and "disclaimer overlaps the captions" in bad["problems"]
    from hookyard_engine.media import gates
    g = gates.evaluate({"notices": bad})
    assert "notices" in g["failed"]
    assert "notices" not in gates.evaluate({"notices": {"required": []}})["gates"]


def test_spec_notices_follow_the_kit():
    from hookyard_engine.departments.edit import spec_notices
    assert [n["kind"] for n in spec_notices({"spec_test": True, "required_on_screen_disclaimer": "Results vary."})] == ["spec_label", "disclaimer"]
    assert spec_notices({"required_on_screen_disclaimer": "Results vary."}) == [{"kind": "disclaimer", "text": "Results vary."}]
    assert spec_notices({}) == []


def test_cards_are_neutral_typographic_and_inside_the_card_box(tmp_path):
    pytest.importorskip("PIL")
    try:
        cap.find_font()
    except FileNotFoundError:
        pytest.skip("no font")
    from PIL import Image

    from hookyard_engine.media import cards
    allowed = ["The guide covers more than 40 skin checkpoints", "You get an updated guide each year"]
    items = cards.cards_from_kit(["40+ skin checkpoints", "Personalised routine", "Guide within 14 days"], allowed, tmp_path)
    assert [i["kind"] for i in items] == ["card"] * 3
    assert sorted(items[0]["tags"]) == ["checkpoints", "skin"]          # own words only: never "guide"
    im = Image.open(items[0]["path"]).convert("RGB")
    assert im.size == (safe.W, safe.H)
    x0, y0, x1, y1 = broll.CARD_BOX
    import numpy as np
    a = np.asarray(im).astype(int)
    bright = np.argwhere(a.max(axis=2) > 200)                      # the text and nothing else is bright
    assert bright.size and bright[:, 0].min() >= y0 - 80 and bright[:, 0].max() <= y1
    assert bright[:, 1].min() >= x0 and bright[:, 1].max() <= x1
    size, lines = cards.layout("A much longer card line that has to wrap over a few lines")
    assert len(lines) <= 3 and size >= cards.MIN_SIZE


def test_cards_are_placed_on_point_beats_and_keep_captions_in_place():
    from hookyard_engine.media.timeline import OutBeat
    beats = [OutBeat(0, "hook", "", 0, 3), OutBeat(1, "situation", "", 3, 8), OutBeat(2, "point", "the 40 skin checkpoints", 8, 12),
             OutBeat(3, "point", "personalised routine letter", 12, 16), OutBeat(4, "cta", "", 16, 20)]
    items = broll.load_items([{"path": "a.png", "kind": "card", "tags": ["40", "skin", "checkpoints"]},
                              {"path": "b.png", "kind": "card", "tags": ["routine", "letter"]}])
    plan = broll.plan_broll(beats, items)
    assert [(p.mode, p.item) for p in plan] == [("card", 0), ("card", 1)]
    words = [cap.CapWord(w, 8.6 + i * 0.3, 8.8 + i * 0.3) for i, w in enumerate("it covers more than 40 skin checkpoints".split())]
    avoid = [(p.start, p.end, broll.product_box(p.mode)) for p in plan]
    ds = cap.caption_dialogues(words, cap.rough_measure, avoid=avoid)
    assert ds and all(f"\\pos({safe.W // 2},{safe.CAPTION_CENTER_Y})" in d.text for d in ds)


def test_card_segment_graph_overlays_the_full_frame_with_fades():
    from hookyard_engine.media import segment
    from hookyard_engine.media.timeline import Piece
    spec = segment.SegmentSpec("body", "p.mp4", [Piece(0.0, 4.0, 0, 1.0)], "v.wav", 0.0, 4.0, [],
                               [(broll.Placement(0, "card", 1.0, 3.0), broll.BrollItem("c.png", "card"))])
    inputs, graph = segment.video_graph(spec, None)
    assert "-loop" in inputs and "fade=t=in" in graph and "overlay=0:0" in graph and "boxblur" not in graph


# ---- voice and make-video maths ---------------------------------------------------------------------------------------
def test_kit_pronunciations_and_web_addresses_are_spoken_as_words():
    from hookyard_engine.departments.voice import speakable
    t = speakable("Lumavale maps it. See how the guide works at lumavale.example", "", {"Lumavale": "Loo-ma-vale"})
    assert t == "Loo-ma-vale maps it. See how the guide works at lumavale dot example"
    assert speakable("ACME maps it", "ACME Widgets") == "ACME maps it"      # nothing brand-specific: the kit decides
    assert speakable("Try USB-C", "Lamp") == "Try USB-C"
    assert speakable("Say gif", "", {"gif": "jif"}) == "Say jif"


def test_shard_plan_and_estimate():
    import make_video as mv
    clips = [{"key": f"c{i}", "duration_s": d} for i, d in enumerate([5.0, 4.0, 6.0, 3.0, 2.8, 3.1])]
    shards = mv.shard_plan(clips, 80.0, 10.0, 8)
    assert sorted(k for s in shards for k in s) == sorted(c["key"] for c in clips)
    assert len(shards) == 4                                     # 23.9 s x 80 s/s = 31.9 min -> 4 shards of about 8 min
    loads = [sum(next(c["duration_s"] for c in clips if c["key"] == k) for k in s) for s in shards]
    assert max(loads) - min(loads) <= 6.0
    est = mv.estimate(clips, shards, 80.0, 45.0)
    assert est["total_runner_min"] == est["film_min_billed"] + mv.PREP_MIN + mv.FINISH_MIN
    assert len(mv.shard_plan(clips, 80.0, 1000.0, 8)) == 1


def test_make_video_scrubs_secrets():
    import make_video as mv
    assert "postgres" not in mv.scrub("failed postgresql://u:p@host/db and AIzaSyABC")
    assert "[redacted]" in mv.scrub("x AIzaSyABC-123")
    _ = os


def test_a_resumed_batch_reads_the_voice_again_when_its_files_are_not_in_this_run(conn, tmp_path):
    """make-video: files travel between the jobs of ONE run (the `state` artifact). A batch resumed in a new run has
    no voice files; film_job must regenerate them before planning the clips (run r5 failed on exactly this)."""
    import make_video as mv
    from hookyard_engine import departments  # noqa: F401
    from hookyard_engine.db import create_profile
    from hookyard_engine.pipeline import start_brief
    from hookyard_engine.registry import PluginSet
    from hookyard_engine.worker import run_until_idle
    plugins = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path / "run1")}))
    pid = create_profile(conn, "resume", "Resume", ["Fits standard cup holders"])
    start_brief(conn, pid, {"product": "Carry", "audience": "x"}, variants=2)
    run_until_idle(conn, plugins, types=["trends.scan", "scripts.hooks", "scripts.scripts", "creators.cast", "voice.synthesize"])
    sid = conn.execute("select (payload->>'script_id')::bigint s from jobs where type='creators.render'").fetchone()["s"]
    runs, st = [], {}
    first = mv.film_job(conn, plugins, pid, sid, runs, st)
    assert "voice_reread" not in st                                   # same run: files are there
    fresh = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path / "run2")}))   # a new run: empty storage
    job = mv.film_job(conn, fresh, pid, sid, runs, st)
    assert st["voice_reread"] is True and job["id"] != first["id"]
    p = job["payload"]
    for u in [p["voice_uri"]] + [h["audio_uri"] for h in p.get("hook_audio", {}).values()]:
        assert fresh.storage.exists(fresh.storage.key_from_uri(u))
    assert conn.execute("select count(*)::int n from voice_tracks where script_id=%s", (sid,)).fetchone()["n"] == 1
    assert conn.execute("select count(*)::int n from jobs where type='creators.render' and status='queued'").fetchone()["n"] == 1


def test_a_card_is_shown_only_when_it_says_what_the_beat_says():
    from hookyard_engine.media.timeline import OutBeat
    items = broll.load_items([{"path": "a.png", "kind": "card", "tags": ["40", "skin", "checkpoints"], "label": "40+ skin checkpoints"}])
    beats = [OutBeat(0, "point", "a report on a tablet", 0, 4, "The guide includes a simple routine."),
             OutBeat(1, "point", "", 4, 8, "The guide covers more than 40 skin checkpoints.")]
    assert [(p.mode, p.start) for p in broll.plan_broll(beats, items)] == [("card", 4.5)]


def test_a_second_make_video_for_a_filmed_batch_redoes_only_edit_and_variants(conn, tmp_path):
    """Re-edit with reused clips: the finished rows go, filming is reopened (not redone: the clips come back under the
    same keys), and the voice is read again in the new run so the keys can be found."""
    import make_video as mv
    from hookyard_engine import departments  # noqa: F401
    from hookyard_engine.db import create_profile
    from hookyard_engine.pipeline import start_brief
    from hookyard_engine.registry import PluginSet
    from hookyard_engine.worker import run_until_idle
    plugins = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path / "run1")}))
    pid = create_profile(conn, "reedit", "Re-edit", ["Fits standard cup holders"])
    start_brief(conn, pid, {"product": "Carry", "audience": "x"}, variants=2)
    run_until_idle(conn, plugins, types=["trends.scan", "scripts.hooks", "scripts.scripts", "creators.cast", "voice.synthesize",
                                         "creators.render", "edit.compose", "variants.make"])
    sid = conn.execute("select (payload->>'script_id')::bigint s from jobs where type='creators.render'").fetchone()["s"]
    batch = conn.execute("select payload->>'batch_key' b from jobs where type='creators.render'").fetchone()["b"]
    assert conn.execute("select count(*)::int n from videos where profile_id=%s", (pid,)).fetchone()["n"] == 1
    runs, st = [], {}
    with pytest.raises(RuntimeError):                       # the bug: nothing queued to hand over to filming
        mv.film_job(conn, plugins, pid, sid, runs, st)
    out = mv.reopen_for_reedit(conn, pid, sid, batch)
    assert out["render_jobs_reopened"] == 1 and len(out["videos_removed"]) == 1 and out["jobs_removed"] >= 2
    assert conn.execute("select count(*)::int n from videos where profile_id=%s", (pid,)).fetchone()["n"] == 0
    assert conn.execute("select count(*)::int n from variants where profile_id=%s", (pid,)).fetchone()["n"] == 0
    fresh = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path / "run2")}))
    job = mv.film_job(conn, fresh, pid, sid, runs, st)
    assert st["voice_reread"] and job["payload"]["script_id"] == sid
    run_until_idle(conn, fresh, types=["creators.render", "edit.compose", "variants.make"])
    assert conn.execute("select count(*)::int n from videos where profile_id=%s", (pid,)).fetchone()["n"] == 1
