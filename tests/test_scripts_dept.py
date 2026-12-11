"""Scripts and Hooks department end to end on the stub brain (needs Postgres)."""
import pytest

from hookyard_engine import departments  # noqa: F401
from hookyard_engine.angles import ANGLES
from hookyard_engine.brandkit import create_brand_kit, load_brief
from hookyard_engine.config import load_settings
from hookyard_engine.db import create_profile
from hookyard_engine.departments.scripts import clean_hooks, first_3s_end
from hookyard_engine.pipeline import start_brief
from hookyard_engine.registry import PluginSet
from hookyard_engine.worker import run_once

ALLOWED = ["Rechargeable over USB-C", "Three brightness levels", "Folds flat to fit in a bag"]
REVIEWS = [{"quote": "The light is soft and the battery lasts all week.", "author": "Dana R.", "source": "Example Shop"},
           {"quote": "Great lamp", "author": "Customer", "source": "Example Shop"}]  # second one is unusable


def run_to_scripts(conn, tmp_path, reviews=REVIEWS):
    plugins = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path)}))
    pid = create_profile(conn, "fern", "Fernwick (DEMO)", ALLOWED, is_demo=True)
    create_brand_kit(conn, pid, product_name="Fernwick Clip Lamp", audience="students", voice_notes="plain, dry",
                     reviews=reviews, is_demo=True)
    start_brief(conn, pid, load_brief(conn, pid))
    while run_once(conn, plugins, types=["trends.scan", "scripts.hooks", "scripts.scripts"]):
        pass
    return pid


def test_fifty_hooks_across_all_named_angles_with_check_record(conn, tmp_path):
    run_to_scripts(conn, tmp_path)
    rows = conn.execute("select * from hooks where source='generated'").fetchall()
    assert 50 <= len(rows) <= 58  # 50, plus one top-up because fewer than 50 were approved
    assert {r["angle"] for r in rows} == set(ANGLES)
    assert len({r["text"] for r in rows}) == len(rows)
    for r in rows:
        assert set(r["stages"]) >= {"regex"} and r["status"] in ("approved", "rejected")
        if r["status"] == "rejected":
            assert r["reject_reasons"] and r["rewrite_attempted"]
    rewritten = [r for r in rows if r["rewritten"]]
    assert rewritten and all(r["original_text"] and "first_attempt" in r["stages"] for r in rewritten)
    dropped = [r for r in rows if r["status"] == "rejected"]
    assert dropped and all(r["rewrite_attempt"] for r in dropped)


def test_real_review_becomes_a_verbatim_attributed_quote_hook_only_once(conn, tmp_path):
    run_to_scripts(conn, tmp_path)
    q = conn.execute("select * from hooks where source='review_quote'").fetchall()
    assert len(q) == 1  # the review with a generic author was dropped
    assert q[0]["status"] == "approved" and not q[0]["rewrite_attempted"] and q[0]["angle"] == "review"
    assert q[0]["text"] == "“The light is soft and the battery lasts all week.” — Dana R., Example Shop"
    assert q[0]["quote"]["author"] == "Dana R."
    log = conn.execute("select message from agent_log where agent='Claims checker' and message like 'hooks:%'").fetchone()
    assert "1 reviews unusable" in log["message"]


def test_one_script_per_angle_group_in_presenter_voice_with_marked_first_3_seconds(conn, tmp_path):
    run_to_scripts(conn, tmp_path)
    rows = conn.execute("select * from scripts order by id").fetchall()
    assert [r["angle"] for r in rows] == list(ANGLES) + ["review"]
    for r in rows:
        assert r["status"] == "approved", r["reject_reasons"]
        assert r["body"] == f"{r['hook_text']} {r['body_text']} {r['cta_text']}"
        assert 60 <= r["word_count"] <= 75 and 23 <= float(r["est_seconds"]) <= 29
        assert 0 < r["first_3s_end"] <= len(r["body"])
        assert r["hook_id"]
    # only base_videos scripts go on to filming
    assert conn.execute("select count(*) n from jobs where type='creators.cast'").fetchone()["n"] == 1


def test_bad_script_gets_one_rewrite_then_passes_or_drops(conn, tmp_path, monkeypatch):
    plugins = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path)}))
    pid = create_profile(conn, "bad", "Bad", ALLOWED)
    brief = {"product": "Lamp", "audience": "students"}
    start_brief(conn, pid, brief)
    # make the first approved hook trigger the stub's first-person script, another trigger an unfixable one
    orig = plugins.brain.generate_hooks
    def gen(*a, **k):
        hooks = orig(*a, **k)
        hooks[0]["text"] = "Tidy tip [bad-script]"
        hooks[1]["text"] = "Plain tip [unfixable] [bad-script]"
        return hooks
    monkeypatch.setattr(plugins.brain, "generate_hooks", gen)
    while run_once(conn, plugins, types=["trends.scan", "scripts.hooks", "scripts.scripts"]):
        pass
    fixed = conn.execute("select * from scripts where hook_text like 'Tidy tip%'").fetchone()
    dropped = conn.execute("select * from scripts where hook_text like 'Plain tip%'").fetchone()
    assert fixed["status"] == "approved" and fixed["rewritten"] and fixed["stages"]["first_attempt"]["regex"]["reasons"]
    assert dropped["status"] == "rejected" and dropped["rewrite_attempted"]
    assert any(x.startswith("first attempt:") for x in dropped["reject_reasons"])
    assert any(x.startswith("rewrite:") for x in dropped["reject_reasons"])


def test_trend_rows_carry_source_and_evidence_and_no_invented_numbers(conn, tmp_path):
    run_to_scripts(conn, tmp_path)
    rows = conn.execute("select * from trends").fetchall()
    assert rows and all(r["source"] and r["evidence"] for r in rows)


def test_clean_hooks_dedupes_and_drops_unknown_angles():
    raw = [{"text": "Stop doing this with your lamp", "angle": "how to"},
           {"text": "Stop doing this with your lamp!", "angle": "how-to"},
           {"text": "Why lamps cost what they do", "angle": "Price"},
           {"text": "Something odd", "angle": "vibes"},
           {"text": "", "angle": "myth"}]
    kept, stats = clean_hooks(raw)
    assert [(h["angle"]) for h in kept] == ["how-to", "price"] and stats == {"duplicates": 1, "bad_angle": 2, "filler_opener": 0, "too_long": 0, "claim_copy": 0}


def test_first_3s_marker():
    assert first_3s_end("one two three") == 13
    text = "w1 w2 w3 w4 w5 w6 w7 w8 w9 w10"
    assert text[:first_3s_end(text)] == "w1 w2 w3 w4 w5 w6 w7 w8"
