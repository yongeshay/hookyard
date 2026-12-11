"""M8 integration pieces: footage chunks, Modal sub-cap, costs booked on failure, heartbeat, engine tick sweep, guards."""
import io
import json
import math
import re
import shutil
import struct
import subprocess
import sys
import wave
from pathlib import Path

import pytest

from gpu import budget
from hookyard_engine import approvals, queue
from hookyard_engine.agents import HANDLERS, handler
from hookyard_engine.config import load_settings
from hookyard_engine.db import create_profile
from hookyard_engine.media import footage as fm
from hookyard_engine.platforms import guard, simstats
from hookyard_engine.platforms.errors import ApprovalRequired
from hookyard_engine.registry import PluginSet, get_plugin
from hookyard_engine.worker import run_once, run_until_idle
from hookyard_engine import departments  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]


def _wav(seconds: float, rate: int = 24000) -> bytes:
    n = int(seconds * rate)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(i / 20))) for i in range(n)))
    return buf.getvalue()


SHOTS = [{"beat": "hook", "line": "Is your lamp too bright?"},
         {"beat": "situation", "line": "You read late and your roommate sleeps. The big light wakes everyone up."},
         {"beat": "point", "line": "This one clips onto the bed frame."},
         {"beat": "point", "line": "It folds flat for a bag."},
         {"beat": "cta", "line": "Tap the link to see it clipped onto a bed frame."}]


def _words(shots, wps=3.0, gap=0.4):
    t, out = 0.3, []
    for s in shots:
        for w in s["line"].split():
            out.append({"word": w.strip(".?,"), "start": round(t, 3), "end": round(t + 0.9 / wps * 3 / 3, 3)})
            t += 1 / wps
        t += gap
    return out, t


def test_chunks_cut_between_beats_on_the_frame_grid():
    words, total = _words(SHOTS)
    chunks = fm.plan_chunks(SHOTS, words, total, [])
    assert chunks[0].beats == ("hook",)                     # the hook is always its own chunk
    assert chunks[0].start == 0 and abs(chunks[-1].end - total) < 0.05
    for a, b in zip(chunks, chunks[1:]):
        assert a.end == b.start
        assert abs(a.end * 25 - round(a.end * 25)) < 1e-6   # on the 25 fps grid
    assert all(c.end - c.start <= fm.MAX_CHUNK_S + 1e-6 for c in chunks)
    hook_end_word = words[len(SHOTS[0]["line"].split()) - 1]["end"]
    next_word = words[len(SHOTS[0]["line"].split())]["start"]
    assert hook_end_word <= chunks[0].end <= next_word      # the cut is inside the pause


def test_long_beat_is_split_and_no_timings_fall_back_to_even_chunks():
    long = [{"beat": "hook", "line": "Hi there."}, {"beat": "situation", "line": " ".join(["word"] * 60)}]
    words, total = _words(long)
    chunks = fm.plan_chunks(long, words, total, [])
    assert len(chunks) >= 3 and all(c.end - c.start <= fm.MAX_CHUNK_S + 1e-6 for c in chunks)
    even = fm.plan_chunks(long, [], 20.0, [])
    assert len(even) == 3 and even[-1].end == 20.0


def test_slice_wav_is_sample_exact_and_padded():
    data = _wav(5.0)
    part = fm.slice_wav(data, 1.0, 2.0)
    ch, sw, rate, n = fm.wav_info(part)
    assert (ch, sw, rate) == (1, 2, 24000) and n == 24000 + fm.PAD_SAMPLES
    assert int(n / rate * 25) == 25                        # MuseTalk's frame count for this chunk is exact


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_join_clips_keeps_total_length(tmp_path):
    clips = []
    for i, d in enumerate((1.0, 1.6)):
        p = tmp_path / f"c{i}.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=gray:s=360x640:r=25:d={d}", "-c:v", "libx264", str(p)], check=True)
        clips.append(p)
    voice = tmp_path / "v.wav"
    voice.write_bytes(_wav(2.6))
    dur = fm.join_clips(clips, voice, tmp_path / "out.mp4")
    assert abs(dur - 2.6) < 0.1


def test_milestone_sub_cap_refuses_past_m8_budget():
    led = budget.empty_ledger()
    e = budget.reserve(led, workflow="m8-rehearsal", candidate="x", gpu=None, budget_gpu_s=4600, cores=8, mem_gib=24, milestone="m8")
    assert e["milestone"] == "m8" and e["usd"] < 0.9
    budget.settle(led, e["id"], gpu_s=0, calls=[{"gpu": None, "seconds": 4400, "cores": 8, "mem_gib": 24}])
    assert led["entries"][-1]["milestone"] == "m8"
    with pytest.raises(budget.BudgetRefused, match="m8"):   # 0.77 settled + 0.80 worst case > 1.50
        budget.reserve(led, workflow="m8-rehearsal", candidate="y", gpu=None, budget_gpu_s=4600, cores=8, mem_gib=24, milestone="m8")
    budget.reserve(led, workflow="m8-rehearsal", candidate="z", gpu=None, budget_gpu_s=900, cores=8, mem_gib=24, milestone="m8")
    assert budget.MILESTONE_CAPS["m8"] == 1.50 and budget.CAP_USD == 3.0


def test_small_tests_get_one_simulated_winner():
    t = simstats.truth([1, 2, 3], simstats.SimConfig(), group="g")
    assert sorted(x["kind"] for x in t.values()) == ["average", "average", "winner"]
    assert all(v["kind"] != "winner" for v in simstats.truth([1, 2]).values())


def test_storage_read_uri_for_stub_and_modal_volume(tmp_path, monkeypatch):
    st = get_plugin("storage", "stub", settings=load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path)}))
    assert st.read_uri(st.put("a/b.mp4", b"x")) == b"x"
    sys.path.insert(0, str(ROOT / "tests"))
    from test_m3_plugins import FakeVolume
    monkeypatch.setenv("HOOKYARD_STORAGE_URL", "https://example.modal.run")
    mv = get_plugin("storage", "modal_volume", settings=load_settings({}))
    mv._vol = FakeVolume()
    uri = mv.put("profiles/1/videos/2.mp4", b"video")
    assert uri.startswith("https://") and mv.read_uri(uri) == b"video"
    monkeypatch.delenv("HOOKYARD_STORAGE_URL")
    uri2 = mv.put("profiles/1/videos/3.mp4", b"v3")
    assert uri2.startswith("modal-volume://") and mv.read_uri(uri2) == b"v3"


def test_spoken_text_closes_every_beat():
    from hookyard_engine.departments.voice import spoken_text
    s = {"body": "x", "shots": [{"line": "Number one"}, {"line": "It is late."}, {"line": "Why?"}]}
    assert spoken_text(s) == "Number one. It is late. Why?"


# ------------------------------------------------------------------------------- database
def _boom_handlers():
    @handler("test.spend_then_fail", "creators")
    def spend_then_fail(ctx, payload):
        ctx.record_cost("avatar", "modal_presenter", 0.05, "Modal CPU container-seconds 300 (test)")
        ctx.log("Set dresser", "about to fail")
        raise RuntimeError("boom after spending")

    @handler("test.long", "creators", long_running=True)
    def long(ctx, payload):
        ctx.heartbeat("half way")
        res = {"ok": True}
        with ctx.finish(res):
            ctx.log("Set dresser", "long job done")
        return res


def test_costs_are_booked_even_when_the_stage_fails_and_heartbeat_is_written(conn, tmp_path):
    _boom_handlers()
    try:
        plugins = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path)}))
        pid = create_profile(conn, "m8t", "M8 test (demo)", [], is_demo=True)
        queue.enqueue(conn, "test.spend_then_fail", {}, profile_id=pid, is_demo=True)
        assert run_once(conn, plugins)
        row = conn.execute("select * from cost_ledger").fetchone()
        assert float(row["amount_usd"]) == 0.05 and row["is_demo"] and "failed" in row["note"] and row["slot"] == "avatar"
        assert conn.execute("select count(*) n from agent_log").fetchone()["n"] == 0      # the stage's own rows rolled back
        beat = conn.execute("select value from settings where key='engine_heartbeat'").fetchone()["value"]
        assert beat["state"] == "failed" and beat["job_type"] == "test.spend_then_fail"
        jid = queue.enqueue(conn, "test.long", {}, profile_id=pid, is_demo=True)
        assert run_once(conn, plugins)
        j = conn.execute("select status, result from jobs where id=%s", (jid,)).fetchone()
        assert j["status"] == "done" and j["result"] == {"ok": True}
        assert conn.execute("select count(*) n from agent_log where message='long job done'").fetchone()["n"] == 1
    finally:
        HANDLERS.pop("test.spend_then_fail", None)
        HANDLERS.pop("test.long", None)


def test_claim_can_be_limited_to_one_profile(conn):
    a = create_profile(conn, "pa", "A", [])
    b = create_profile(conn, "pb", "B", [])
    queue.enqueue(conn, "x.y", {}, profile_id=a)
    assert queue.claim(conn, "w", profile_id=b) is None
    assert queue.claim(conn, "w", profile_id=a)["profile_id"] == a


def test_sandbox_only_approval_never_allows_a_live_send(conn, monkeypatch):
    pid = create_profile(conn, "g", "G", [], is_demo=True)
    aid = conn.execute("insert into approvals(profile_id, kind, payload, state) values (%s,'post_batch',%s,'approved') returning id",
                       (pid, json.dumps({"video_id": 1, "sandbox_only": True}))).fetchone()["id"]
    monkeypatch.setenv("HOOKYARD_SANDBOX", "1")
    assert guard.require_approval(conn, aid, guard.POST_KIND, pid, 1)["id"] == aid
    monkeypatch.setenv("HOOKYARD_SANDBOX", "0")
    with pytest.raises(ApprovalRequired, match="sandbox-only"):
        guard.require_approval(conn, aid, guard.POST_KIND, pid, 1)


def test_engine_tick_sweeps_approvals_and_only_runs_safe_jobs(conn, tmp_path, monkeypatch):
    sys.path.insert(0, str(ROOT / "ci"))
    import engine_tick
    pid = create_profile(conn, "t", "T", [], is_demo=True)
    post = conn.execute("insert into approvals(profile_id, kind, payload, state, is_demo) values (%s,'post_batch',%s,'approved',true) returning id",
                        (pid, json.dumps({"video_id": 42}))).fetchone()["id"]
    conn.execute("insert into approvals(profile_id, kind, payload, state, is_demo) values (%s,'budget_move','{}','approved',true)", (pid,))
    conn.execute("insert into approvals(profile_id, kind, payload, state, is_demo) values (%s,'post_batch','{\"video_id\": 7}','pending',true)", (pid,))
    conn.execute("insert into approvals(profile_id, kind, payload, state, is_demo) values (%s,'ad_test','{\"video_id\": 42}','approved',true)", (pid,))
    assert engine_tick.sweep(conn) == {"post_approved": 1, "ad_test_approved": 1, "apply_budgets": 1, "claims_review_approved": 0}
    assert engine_tick.sweep(conn) == {"post_approved": 0, "ad_test_approved": 0, "apply_budgets": 0, "claims_review_approved": 0}        # idempotent
    assert conn.execute("select count(*) n from jobs where idempotency_key=%s", (f"publishing.post_approved:approval:{post}",)).fetchone()["n"] == 1
    queue.enqueue(conn, "creators.render", {}, profile_id=pid, is_demo=True)          # never run by the tick
    plugins = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path)}))
    run_until_idle(conn, plugins, types=engine_tick.TYPES)
    assert conn.execute("select status from jobs where type='creators.render'").fetchone()["status"] == "queued"
    assert "creators.render" not in engine_tick.TYPES and all(t.split(".")[0] in ("publishing", "testing") for t in engine_tick.TYPES)


def test_workflows_guard_modal_spend():
    reh = (ROOT / ".github/workflows/m8-rehearsal.yml").read_text()
    assert "--milestone m8" in reh and 'HOOKYARD_MODAL_MAX_USD: "0.90"' in reh and "group: modal-ledger" in reh
    tick = (ROOT / ".github/workflows/engine-tick.yml").read_text()
    assert "MODAL_TOKEN" not in tick and "GEMINI_API_KEY" not in tick and re.search(r"cron: \"7 \*/3 \* \* \*\"", tick)


def test_variant_hooks_skip_duplicate_texts_and_the_base_hook(conn):
    from hookyard_engine.departments.variants import variant_hooks
    pid = create_profile(conn, "vh", "VH", [])
    ids = [conn.execute("insert into hooks(profile_id, batch_key, text) values (%s,'b',%s) returning id", (pid, t)).fetchone()["id"]
           for t in ("Base hook here.", "This lamp is priced under $30.", "This lamp is priced under $30", "A different hook.")]
    got = variant_hooks(conn, pid, "b", ids[0], 3)
    assert [h["id"] for h in got] == [ids[1], ids[3]]
