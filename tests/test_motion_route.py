"""The free presenter route with head motion (local_motion), its place in `auto`, seamless chunk timelines and the
make-video plumbing. No model weights needed (the engine is stubbed); the real engine is exercised by presenter-ab.yml."""
import json
import sys
from pathlib import Path

import pytest

from hookyard_engine.config import load_settings
from hookyard_engine.registry import get_plugin

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ci"))


def test_motion_route_is_free_and_names_its_renderer(monkeypatch):
    monkeypatch.setenv("HOOKYARD_MOTION_RENDERER", "realtime")
    av = get_plugin("avatar", "local_motion", settings=load_settings({}))
    assert av.paid is False and av.renders_mp4 and av.estimate_usd([20.0]) == 0.0
    assert av.engine() == "talkinghead-local-realtime"
    monkeypatch.setenv("HOOKYARD_MOTION_RENDERER", "full")
    assert av.engine() == "talkinghead-local-full"
    monkeypatch.setenv("HOOKYARD_LOCAL_S_PER_S", "100")
    monkeypatch.setenv("HOOKYARD_LOCAL_LOAD_S", "30")
    assert av.estimate_runner_minutes([30.0]) == round((30 + 100 * 30) / 60, 1)


def test_auto_prefers_the_motion_route_and_falls_back_to_musetalk(monkeypatch):
    import plugins.avatar.local_motion as lmo
    monkeypatch.delenv("MODAL_TOKEN_ID", raising=False)
    monkeypatch.delenv("HOOKYARD_AVATAR_FREE", raising=False)
    av = get_plugin("avatar", "auto", settings=load_settings({}))
    monkeypatch.setattr(lmo, "available", lambda: (True, "present"))
    assert av.choose_route(None, 0.0, "h01").name == "local_motion" and av.paid is False
    monkeypatch.setattr(lmo, "available", lambda: (False, "weights missing"))
    assert av.choose_route(None, 0.0, "h01").name == "local_musetalk" and "weights missing" in av.route_reason
    monkeypatch.setattr(lmo, "available", lambda: (True, "present"))
    monkeypatch.setenv("HOOKYARD_AVATAR_FREE", "musetalk")
    assert av.choose_route(None, 0.0, "h01").name == "local_musetalk"
    monkeypatch.setenv("HOOKYARD_AVATAR_FREE", "motion")
    monkeypatch.setattr(lmo, "available", lambda: (False, "x"))
    assert av.choose_route(None, 0.0, "h01").name == "local_motion"


def test_motion_unavailable_without_weights(monkeypatch, tmp_path):
    from plugins.avatar.local_motion import available
    monkeypatch.setenv("HOOKYARD_MOTION_WEIGHTS", str(tmp_path))
    monkeypatch.delenv("HOOKYARD_MOTION_DOWNLOAD", raising=False)
    ok, why = available()
    assert ok is False


def test_timeline_frames_are_pieces_of_one_track():
    np = pytest.importorskip("numpy")
    from gpu.motion_local import Timeline, frame_count
    kps = [(np.zeros((1, 21, 3), np.float32), np.full((1, 21, 3), i, np.float32)) for i in range(200)]
    tl = Timeline(kps, 8.0, "k", 0.1)
    a, b = tl.frames(0.0, frame_count(4.0 + 12 / 24000)), tl.frames(4.0, frame_count(4.0 + 12 / 24000))
    assert len(a) == len(b) == 100
    assert [int(x[1][0, 0, 0]) for x in a + b] == list(range(200))       # joined pieces = the whole timeline, no jump
    tail = tl.frames(7.96, 3)                                             # past the end: the last pose is held
    assert [int(x[1][0, 0, 0]) for x in tail] == [199, 199, 199]


class FakeEngine:
    def __init__(self):
        self.calls = []
        self.load_s = 1.0

    def plan(self, frame, voice, seed):
        self.calls.append(("plan", Path(voice).name, seed))
        return type("TL", (), {"motion_s": 0.5})()

    def render(self, frame, wav, out, meta=None, seed=7, timeline=None, start_s=0.0):
        self.calls.append(("render", timeline is not None, start_s))
        Path(out).write_bytes(b"mp4")
        return {"frames": 10, "duration_s": 0.4, "timings": {"render_s": 1.0}}


def test_render_many_films_body_chunks_on_the_whole_voice_timeline(monkeypatch):
    from hookyard_engine.slots import Media
    av = get_plugin("avatar", "local_motion", settings=load_settings({}))
    eng = FakeEngine()
    monkeypatch.setattr(av, "_engine", lambda: eng)
    monkeypatch.setattr(av, "still", lambda pid: "frame")
    av.set_timeline(b"RIFFvoice", {"c0": (0.0, 3.0), "c1": (3.0, 7.2)})
    jobs = [(k, Media(b"RIFF", 0.4, "audio/wav"), "t") for k in ("c0", "c1", "h9")]
    out = av.render_many("h01", jobs)
    assert set(out) == {"c0", "c1", "h9"} and all(m.meta["ai_generated_presenter"] for m in out.values())
    renders = [c for c in eng.calls if c[0] == "render"]
    assert renders == [("render", True, 0.0), ("render", True, 3.0), ("render", False, 0.0)]
    assert out["c1"].meta["timeline"] and not out["h9"].meta["timeline"]
    u = av.usage()[-1]
    assert u["usd"] == 0.0 and "local_motion" in u["what"] and u["clips"] == 3


def test_auto_passes_the_timeline_to_the_route(monkeypatch):
    av = get_plugin("avatar", "auto", settings=load_settings({}))
    got = {}

    class R:
        def set_timeline(self, v, c):
            got["v"], got["c"] = v, c
    monkeypatch.setattr(av, "_get", lambda name: R())
    av.set_timeline(b"x", {"c0": (0, 1)})
    assert got == {"v": b"x", "c": {"c0": (0, 1)}}


def test_sample_remake_input_passes_the_claims_gate():
    from hookyard_engine.brands import kit_extra, read_brand
    from hookyard_engine.claims import check_claims
    rm = json.loads((ROOT / "ci" / "remakes" / "sample-spec-test-1.json").read_text())
    assert rm["slug"] == "sample-spec-test" and rm["voice_id"] == "bf_emma"
    assert " ".join(s["line"] for s in rm["shots"]) == rm["body"]
    data = read_brand(ROOT / "brands" / "sample-spec-test.json")
    assert check_claims(rm["body"], data["allowed_claims"], [], [], kit_extra(data)["banned_categories"]).ok


def test_presenter_metrics_helpers():
    np = pytest.importorskip("numpy")
    import presenter_metrics as pm
    assert pm.blinks(np.array([0.3] * 20 + [0.05] * 3 + [0.3] * 20 + [0.05] * 30 + [0.3] * 5)) == [20]   # long close != blink
    rot = np.eye(3)
    assert pm.euler(rot) == (0.0, 0.0, 0.0)
    pts = np.random.default_rng(1).normal(size=(30, 2))
    assert pm.procrustes_rms(pts * 3 + 5, pts) < 1e-9                    # same shape, other place and size: no drift


def test_remake_prepare_plans_chunks_with_their_start_times_without_a_database(tmp_path, monkeypatch):
    """remake-prepare: no DATABASE_URL, the same voice length as the original or it stops, body chunks with start_s."""
    import io
    import shutil
    import wave
    if not shutil.which("ffmpeg"):
        pytest.skip("ffmpeg")
    import make_video
    from hookyard_engine.slots import Media
    monkeypatch.chdir(ROOT)
    monkeypatch.delenv("HOOKYARD_BRANDS_DIR", raising=False)
    monkeypatch.delenv("HOOKYARD_REMAKES_DIR", raising=False)
    rm = json.loads((ROOT / "ci" / "remakes" / "sample-spec-test-1.json").read_text())
    dur = 24.0
    rate = 24000
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x10" * int(dur * rate))
    words = [x for s in rm["shots"] for x in s["line"].split()]
    step = (dur - 1.0) / len(words)
    timed = [{"word": x, "start": 0.5 + i * step, "end": 0.5 + i * step + step * 0.8} for i, x in enumerate(words)]

    class FakeVoice:
        def synthesize(self, text, voice_id, speed=1.0):
            assert voice_id == "bf_emma"
            return Media(buf.getvalue(), dur, "audio/wav", meta={"words": timed})
    import hookyard_engine.registry as reg
    real = reg.get_plugin
    monkeypatch.setattr(reg, "get_plugin", lambda slot, name=None, **k: FakeVoice() if slot == "voice" else real(slot, name, **k))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    for k in ("HOOKYARD_STORAGE_DIR", "HOOKYARD_SAMPLES_DIR", "HOOKYARD_SAMPLES_FOLDER", "HOOKYARD_AVATAR"):
        monkeypatch.delenv(k, raising=False)
    state, matrix = tmp_path / "state", tmp_path / "m.json"
    code = make_video.main(["remake-prepare", "--remake", "sample-spec-test-1", "--state", str(state), "--matrix-out", str(matrix)])
    assert code == 0, (state / "plan" / "prepare.json").read_text()
    plan = json.loads((state / "plan" / "plan.json").read_text())
    assert plan["avatar"] == "local_motion" and plan["engine"].startswith("talkinghead-local-")
    starts = [c["start_s"] for c in plan["clips"]]
    assert starts[0] == 0.0 and starts == sorted(starts) and len(plan["clips"]) >= 3
    for a, b in zip(plan["clips"], plan["clips"][1:]):
        assert abs(a["end_s"] - b["start_s"]) < 1e-6                 # contiguous: one timeline, no gaps
    assert json.loads(matrix.read_text())["shard"] == list(range(len(plan["shards"])))
    assert sorted(k for sh in plan["shards"] for k in sh) == sorted(c["key"] for c in plan["clips"])


def test_brand_kit_and_remake_dirs_are_configurable(tmp_path, monkeypatch):
    import make_video
    (tmp_path / "acme-test.json").write_text("{}")
    monkeypatch.setenv("HOOKYARD_BRANDS_DIR", str(tmp_path))
    monkeypatch.setenv("HOOKYARD_REMAKES_DIR", str(tmp_path))
    assert make_video.brand_file("acme-test") == tmp_path / "acme-test.json"
    assert make_video.remake_file("acme-test") == tmp_path / "acme-test.json"
    with pytest.raises(FileNotFoundError):
        make_video.brand_file("missing-kit")
