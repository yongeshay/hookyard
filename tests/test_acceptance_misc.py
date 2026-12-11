"""Acceptance review fix 7: duplicate hooks deduplicated at the source, captions kept off product pictures, the
budget proposal says it also pauses the losing ads, the first-person demo hook is gone, MODELS.md lists every model."""
import json
import pathlib

from hookyard_engine import departments  # noqa: F401
from hookyard_engine.claims import check_claims
from hookyard_engine.config import load_settings
from hookyard_engine.db import create_profile
from hookyard_engine.departments.edit import captions_clear_of_product
from hookyard_engine.media import broll, captions as cap, gates
from hookyard_engine.pipeline import start_brief
from hookyard_engine.registry import PluginSet
from hookyard_engine.worker import run_until_idle

ROOT = pathlib.Path(__file__).resolve().parents[1]


def words(n, start=0.0, step=0.4):
    return [cap.CapWord(f"word{i}", start + i * step, start + i * step + 0.3) for i in range(n)]


def test_captions_move_below_a_cutaway_and_never_cover_a_product_picture():
    ws = words(30)
    placements = [broll.Placement(0, "cutaway", 2.0, 5.0), broll.Placement(1, "pip", 7.0, 9.0)]
    avoid = [(p.start, p.end, broll.product_box(p.mode)) for p in placements]
    plain = cap.caption_dialogues(ws, cap.rough_measure)
    assert captions_clear_of_product(plain, placements, 0.0)["ok"] is False          # what the review saw
    moved = cap.caption_dialogues(ws, cap.rough_measure, avoid=avoid)
    res = captions_clear_of_product(moved, placements, 0.0)
    assert res["ok"] is True and res["overlaps"] == []
    during = [d for d in moved if d.start < 5.0 and d.end > 2.0]
    assert during and all(d.box.y0 >= broll.CUTAWAY_BOX[3] and f"pos(540,{cap.CUTAWAY_CAPTION_Y})" in d.text for d in during)
    assert all(d.box.inside() for d in moved)                                        # still in the safe area
    outside = [d for d in moved if d.end <= 1.5]                                 # the first group, before the cutaway
    assert outside and all(f"pos(540,{cap.CAPTION_CENTER_Y})" in d.text for d in outside)


def test_the_gate_fails_a_caption_on_a_product_picture():
    m = {"captions": {"coverage": 1.0, "in_safe": True, "clear_of_product": False, "product_overlaps": [{"mode": "cutaway"}]}}
    r = gates.evaluate(m)
    assert "captions_clear_of_product" in r["failed"]
    assert gates.retry_adjustments(r).get("caption_width") == 0.80


class SameRewrite:
    """A brain whose rewrites all land on the same sentence (seen in M8 with the real brain)."""

    def __init__(self, brain):
        self.brain = brain

    def __getattr__(self, name):
        return getattr(self.brain, name)

    def rewrite_hooks(self, items, brief, allowed):
        return {it["id"]: {"text": "This serum is gentle on sensitive skin, here is why.", "claims": []} for it in items}


def test_scripts_stage_never_approves_two_identical_hooks(conn, tmp_path):
    plugins = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path)}))
    plugins._cache["brain"] = SameRewrite(plugins.brain)
    pid = create_profile(conn, "dup", "Dup", ["Gentle on sensitive skin"])
    start_brief(conn, pid, {"product": "Demo Serum"})
    run_until_idle(conn, plugins, types=["trends.scan", "scripts.hooks"])
    rows = conn.execute("select text from hooks where status='approved'").fetchall()
    texts = [" ".join(r["text"].lower().split()) for r in rows]
    assert len(texts) == len(set(texts))
    res = conn.execute("select result from jobs where type='scripts.hooks'").fetchone()["result"]
    assert res["duplicates_after_rewrite"] >= 1
    assert conn.execute("select count(*) n from hooks where reject_reasons::text like '%%duplicate%%'").fetchone()["n"] >= 1


def test_committed_demo_hooks_pass_the_claims_gate():
    hooks = json.loads((ROOT / "render/demo/hooks.json").read_text())
    items = hooks if isinstance(hooks, list) else hooks.get("hooks", [])
    texts = [h["text"] if isinstance(h, dict) else h for h in items]
    assert texts and not any("my bag" in t.lower() for t in texts)
    for t in texts:
        r = check_claims(t, [])
        assert not any(x.startswith(("first-person", "personal")) for x in r.reasons), (t, r.reasons)


def test_models_doc_lists_every_model_in_use():
    doc = (ROOT / "docs/MODELS.md").read_text().lower()
    for name in ("gemini", "whisper.cpp", "ggml-base", "piper", "lessac", "kokoro", "musetalk", "latentsync",
                 "stable diffusion xl", "licen", "chatterbox", "qwen3-tts", "perth"):
        assert name in doc, name
