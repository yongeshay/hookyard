"""Render tests: real ffmpeg and whisper.cpp work. Skipped unless HOOKYARD_RENDER_TESTS=1 (the m4-render workflow sets it)."""
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from hookyard_engine.media import captions as cap, safe, segment, timeline as tl
from hookyard_engine.media.ffmpeg import decode_audio, ffmpeg, probe, video_timing

pytestmark = pytest.mark.render
ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "render" / "demo" / "assets"


@pytest.fixture(scope="module")
def synthetic(tmp_path_factory):
    """A 6 s 9:16 test pattern and a speech-like signal: 1 s tone, 0.5 s pause, repeated."""
    d = tmp_path_factory.mktemp("synthetic")
    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=720x1280:r=30:d=6", "-c:v", "libx264", "-pix_fmt", "yuv420p", d / "presenter.mp4")
    ffmpeg("-f", "lavfi", "-i", "sine=f=300:d=6,volume='if(lt(mod(t,1.5),1.0),0.3,0)':eval=frame", "-ar", 48000, "-ac", 1, d / "voice.wav")
    return d


def test_segments_join_frame_exact_with_a_silent_cut(synthetic, tmp_path):
    kept = [(0.0, 6.0)]
    cuts = [0.0, 1.2, 6.0]                       # cut at 1.2 s: inside the 0.5 s pause that starts at 1.0 s
    parts = []
    for name, lo, hi in (("hook", 0.0, 1.2), ("body", 1.2, 6.0)):
        spec = segment.SegmentSpec(name, str(synthetic / "presenter.mp4"), tl.make_pieces(kept, cuts, lo, hi), str(synthetic / "voice.wav"),
                                   lo, hi - lo, [], [], None, None)
        parts.append(segment.render_segment(spec, tmp_path / name, tmp_path))
    out = segment.assemble(parts, tmp_path / "out.mp4", workdir=tmp_path)
    timing = video_timing(out)
    assert timing["frames"] == 180 and timing["fps"] == 30.0 and timing["constant"]          # no frame lost or doubled at the join
    info = probe(out)
    assert (info.width, info.height) == (1080, 1920) and info.has_audio and info.video_codec == "h264" and info.audio_codec == "aac"
    x = decode_audio(out, rate=48000, start=1.1, dur=0.2)
    assert abs(x).max() < 0.02                   # the cut falls in the pause: nothing audible, no click


def test_body_segment_is_copied_not_re_encoded(synthetic, tmp_path):
    kept, cuts = [(0.0, 6.0)], [0.0, 1.2, 6.0]
    mk = lambda name, lo, hi: segment.render_segment(segment.SegmentSpec(  # noqa: E731
        name, str(synthetic / "presenter.mp4"), tl.make_pieces(kept, cuts, lo, hi), str(synthetic / "voice.wav"), lo, hi - lo, [], [], None, None),
        tmp_path / name, tmp_path)
    body, hook_a = mk("body", 1.2, 6.0), mk("hook_a", 0.0, 1.2)
    hook_b = segment.render_segment(segment.SegmentSpec("hook_b", str(synthetic / "presenter.mp4"), tl.make_pieces(kept, cuts, 2.0, 3.5), str(synthetic / "voice.wav"),
                                                         2.0, 1.5, [], [], None, None), tmp_path / "hook_b", tmp_path)
    a = segment.assemble([hook_a, body], tmp_path / "a.mp4", workdir=tmp_path)
    b = segment.assemble([hook_b, body], tmp_path / "b.mp4", workdir=tmp_path)
    n = len(segment.packet_hashes(body[0], "v"))
    assert segment.packet_hashes(a, "v")[-n:] == segment.packet_hashes(b, "v")[-n:]          # same body bytes under two different hooks


def test_caption_pixels_stay_inside_the_safe_area(tmp_path):
    font = cap.find_font()
    measure = cap.pil_measure(font)
    words = [cap.CapWord(w, i * 0.35, (i + 1) * 0.35) for i, w in enumerate(
        "Extraordinary lukewarm dishwasher-safe cup holders keep drinks cold for twenty four hours".split())]
    ds = cap.caption_dialogues(words, measure) + [cap.label_dialogue(4.0, "top-left", measure)]
    ext = segment.caption_extents(ds, 4.0, tmp_path)
    assert safe.Box(*ext["caption"]).inside() and safe.Box(*ext["label"]).inside()
    assert not safe.Box(*ext["caption"]).overlaps(safe.Box(*ext["label"]))
    plan = [d.box for d in ds if d.kind == "caption"]          # the layout estimate must cover what was really drawn (12 px slack)
    x0, y0, x1, y1 = min(b.x0 for b in plan), min(b.y0 for b in plan), max(b.x1 for b in plan), max(b.y1 for b in plan)
    c = ext["caption"]
    assert x0 - 12 <= c[0] and c[2] <= x1 + 12 and y0 - 12 <= c[1] and c[3] <= y1 + 12


def test_whisper_hears_the_demo_hook(tmp_path):
    from hookyard_engine.media import whisper

    words = whisper.transcribe(ASSETS / "hook_A.flac", tmp_path)
    text = " ".join(w.text.lower() for w in words)
    assert "bottle" in text and words[0].start < 0.6 and words[-1].end < 4


def test_compose_and_variants_through_the_job_queue(conn, tmp_path):
    """The real handlers on real files: one video row with gates and the AI flag, then variants with letters, then a resume."""
    from hookyard_engine import queue
    from hookyard_engine.config import load_settings
    from hookyard_engine.db import create_profile
    from hookyard_engine.registry import PluginSet
    from hookyard_engine.worker import run_until_idle
    from hookyard_engine import departments  # noqa: F401
    import sys

    sys.path.insert(0, str(ROOT / "render" / "demo"))
    import placeholder

    settings = load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path / "st"), "HOOKYARD_RENDER": "ffmpeg"})
    plugins = PluginSet(settings)
    store = plugins.storage
    script = json.loads((ROOT / "render/demo/script.json").read_text())
    hook_texts = json.loads((ROOT / "render/demo/hooks.json").read_text())
    pid = create_profile(conn, "demo", "Demo Brand (demo)", ["cold for 24 hours"], is_demo=True)
    media = placeholder.make_products(str(tmp_path / "prod"))
    media = [{**m, "path": store.put(f"profiles/{pid}/media/{Path(m['path']).name}", Path(m["path"]).read_bytes())} for m in media]
    conn.execute("insert into brand_kits(profile_id, product_name, extra, is_demo) values (%s,%s,%s,true)",
                 (pid, "Fernlight Trail Flask", json.dumps({"media": media})))
    hook_ids = [conn.execute("insert into hooks(profile_id, batch_key, text, is_demo) values (%s,'b1',%s,true) returning id", (pid, t)).fetchone()["id"]
                for t in hook_texts[:4]]
    sid = conn.execute("insert into scripts(profile_id, hook_id, body, shots, is_demo) values (%s,%s,%s,%s,true) returning id",
                       (pid, hook_ids[0], "x", json.dumps(script["shots"]))).fetchone()["id"]
    avatar = conn.execute("insert into avatars(profile_id, external_id, name, is_demo) values (%s,'p','Placeholder',true) returning id", (pid,)).fetchone()["id"]
    vt = conn.execute("insert into voice_tracks(profile_id, script_id, is_demo) values (%s,%s,true) returning id", (pid, sid)).fetchone()["id"]
    pres = tmp_path / "presenter.mp4"
    placeholder.make_presenter(str(ASSETS / "voice.flac"), str(pres))
    clips = {}
    for i, hid in enumerate(hook_ids[1:], start=1):
        v = tmp_path / f"h{i}.mp4"
        placeholder.make_presenter(str(ASSETS / f"hook_{chr(65 + i)}.flac"), str(v), hue=i * 9)
        clips[str(hid)] = {"video_uri": store.put(f"clips/{hid}.mp4", v.read_bytes()),
                           "audio_uri": store.put(f"clips/{hid}.wav", (ASSETS / f"hook_{chr(65 + i)}.flac").read_bytes())}
    payload = {"script_id": sid, "footage_uri": store.put("f.mp4", pres.read_bytes()), "footage_s": 24.9,
               "voice_uri": store.put("v.wav", (ASSETS / "voice.flac").read_bytes()), "voice_s": 24.9, "avatar_id": avatar,
               "voice_track_id": vt, "batch_key": "b1", "variants": 3, "hook_clips": clips, "ai_label": False}   # asking for no label is ignored
    queue.enqueue(conn, "edit.compose", payload, profile_id=pid, is_demo=True, idempotency_key="compose")
    run_until_idle(conn, plugins)

    v = conn.execute("select * from videos").fetchone()
    assert v["gates_ok"] is True and v["gates"]["ok"] and v["state"] == "made"
    assert v["ai_label"] is True and v["meta"]["ai_label"] is True            # the label cannot be turned off for an AI presenter
    assert set(v["gates"]["gates"]) >= {"duration", "audio_present", "audio_not_clipping", "captions_coverage", "captions_in_safe_area", "resolution_fps", "file_ok"}
    assert 20 <= float(v["duration_s"]) <= 32 and v["meta"]["wer"] < 0.2
    rows = conn.execute("select * from variants order by letter").fetchall()
    assert [r["letter"] for r in rows] == ["A", "B", "C"] and [r["label"] for r in rows] == ["Hook A", "Hook B", "Hook C"]
    assert all(r["state"] == "done" and r["gates_ok"] and r["ai_label"] and r["hook_id"] in hook_ids[1:] for r in rows)
    assert all(r["meta"]["join"]["body"]["video_identical"] for r in rows)
    assert all(store.exists(r["storage_uri"].removeprefix("stub://")) for r in rows)

    # resume: variant B failed earlier. A re-run redoes only B.
    ids = {r["letter"]: r["id"] for r in rows}
    conn.execute("update variants set state='failed', error='simulated', storage_uri=null where letter='B'")
    queue.enqueue(conn, "variants.make", {"video_id": v["id"], "batch_key": "b1", "variants": 3, "hook_clips": clips, "avatar_id": avatar},
                  profile_id=pid, is_demo=True, idempotency_key="again")
    run_until_idle(conn, plugins)
    again = {r["letter"]: r for r in conn.execute("select * from variants").fetchall()}
    assert again["A"]["id"] == ids["A"] and again["C"]["id"] == ids["C"]           # finished ones were not touched
    assert again["B"]["state"] == "done" and again["B"]["storage_uri"]
