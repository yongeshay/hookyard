"""M2b: script length and shape, shot notes, hook craft filters, top-up cap, demo-label handling for review quotes."""
import json

from hookyard_engine import departments  # noqa: F401
from hookyard_engine.brandkit import create_brand_kit, load_brief
from hookyard_engine.checking import FILLER_OPENERS, Item, filler_opener
from hookyard_engine.config import load_settings
from hookyard_engine.db import create_profile
from hookyard_engine.departments.scripts import (MAX_HOOK_WORDS, SCRIPT_WORDS, _shape_problems, clean_hooks)
from hookyard_engine.pipeline import start_brief
from hookyard_engine.registry import PluginSet
from hookyard_engine.worker import run_once
from plugins.brain._llm import LLMBrain

ALLOWED = ["Rechargeable over USB-C", "Three brightness levels", "Folds flat to fit in a bag"]
LABEL = "demo fixture, not a real review"
REVIEWS = [{"quote": "The light is soft and the battery lasts all week.", "author": "Sample Reviewer A",
            "source": "Example Shop", "label": LABEL}]
TYPES = ["trends.scan", "scripts.hooks", "scripts.scripts"]


def run(conn, tmp_path, reviews=REVIEWS, tweak=None):
    plugins = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path)}))
    seen = []
    orig = plugins.brain.review_claims
    plugins.brain.review_claims = lambda items, brief, allowed: (seen.append(json.loads(json.dumps(items))), orig(items, brief, allowed))[1]
    if tweak:
        tweak(plugins.brain)
    pid = create_profile(conn, "fern", "Fernwick (DEMO)", ALLOWED, is_demo=True)
    create_brand_kit(conn, pid, product_name="Fernwick Clip Lamp", audience="students", voice_notes="plain, dry",
                     reviews=reviews, is_demo=True)
    start_brief(conn, pid, load_brief(conn, pid))
    while run_once(conn, plugins, types=TYPES):
        pass
    return plugins, seen


def test_every_script_has_60_to_75_words_and_shot_notes_for_each_beat(conn, tmp_path):
    run(conn, tmp_path)
    for r in conn.execute("select * from scripts").fetchall():
        assert r["status"] == "approved", r["reject_reasons"]
        assert 60 <= r["word_count"] <= 75
        beats = [s["beat"] for s in r["shots"]]
        assert beats[0] == "hook" and beats[1] == "situation" and beats[-1] == "cta" and "point" in beats
        assert all(len(s["shot"].split()) >= 3 for s in r["shots"])


def test_demo_label_is_kept_on_screen_and_in_storage_but_not_given_to_the_reviewer(conn, tmp_path):
    _, seen = run(conn, tmp_path)
    hook = conn.execute("select * from hooks where source='review_quote'").fetchone()
    assert LABEL in hook["text"] and hook["quote"]["label"] == LABEL and hook["status"] == "approved"
    script = conn.execute("select * from scripts where angle='review'").fetchone()
    assert script["status"] == "approved", script["reject_reasons"]
    assert LABEL not in script["body"] and LABEL in script["shots"][0]["shot"]   # on screen, not spoken
    assert script["stages"]["review"]["label"] == LABEL
    sent = [i for batch in seen for i in batch]
    quote_items = [i for i in sent if i.get("verified_review_quote")]
    assert len(quote_items) >= 2                                          # the hook and the script
    assert "demo fixture" not in json.dumps(sent) and "not a real review" not in json.dumps(sent)
    for i in quote_items:                                                 # quote and attribution as separate fields
        assert i["review"] == {"quote": REVIEWS[0]["quote"], "author": "Sample Reviewer A", "source": "Example Shop"}


def test_best_ranked_hook_of_each_angle_is_the_one_scripted(conn, tmp_path):
    def tweak(brain):
        orig = brain.generate_hooks
        def gen(*a, **k):
            hooks = orig(*a, **k)
            for h in hooks:
                if h["text"].endswith("price take on Fernwick Clip Lamp, number 1"):
                    h["rank"] = 5          # first in the list, but the writer ranks it last
                if h["text"].endswith("price take on Fernwick Clip Lamp, number 8"):
                    h["rank"] = 1          # the writer's favourite
            return hooks
        brain.generate_hooks = gen
    run(conn, tmp_path, tweak=tweak)
    script = conn.execute("select * from scripts where angle='price'").fetchone()
    assert script["hook_text"].endswith("number 8")
    assert conn.execute("select stages->'writer'->>'rank' r from hooks where id=%s", (script["hook_id"],)).fetchone()["r"] == "1"


def test_top_up_fires_once_when_fewer_than_50_approved(conn, tmp_path):
    calls = []
    def tweak(brain):
        orig = brain.generate_hooks
        brain.generate_hooks = lambda brief, n, *a, **k: (calls.append(n), orig(brief, n, *a, **k))[1]
    run(conn, tmp_path, tweak=tweak)
    assert calls == [50, 8]   # one extra call, never a loop
    # the stub's seeded bad hooks leave 46 approved of the first 50, so exactly one top-up of 8 ran
    n = conn.execute("select count(*) n from hooks where source='generated' and stages->'writer'->>'top_up' = 'true'").fetchone()["n"]
    assert n == 8
    assert conn.execute("select count(*) n from hooks where source='generated' and status='approved'").fetchone()["n"] >= 50
    log = conn.execute("select message from agent_log where agent='Claims checker' and message like 'hooks:%'").fetchone()["message"]
    assert "top-up of 8" in log


def test_no_top_up_when_enough_are_approved(conn, tmp_path):
    calls = []
    def tweak(brain):
        orig = brain.generate_hooks
        def gen(brief, n, *a, **k):
            calls.append(n)
            good = [h for h in orig(brief, 80, *a, **k) if not any(b in h["text"] for b in ("swear", "Users report", "clinically", "I stopped"))]
            return good[:n]
        brain.generate_hooks = gen
    run(conn, tmp_path, tweak=tweak)
    assert calls == [50]
    assert conn.execute("select count(*) n from hooks where stages->'writer'->>'top_up' = 'true'").fetchone()["n"] == 0


def test_filler_openers_and_overlong_hooks_are_dropped():
    assert FILLER_OPENERS and filler_opener("Are you tired of dim lamps?") == "are you tired"
    assert filler_opener("“Did you know lamps clip?”") == "did you know"
    assert filler_opener("Your desk lamp is lying to you") is None
    long = " ".join(["word"] * (MAX_HOOK_WORDS + 1))
    kept, stats = clean_hooks([{"text": "Did you know your lamp clips?", "angle": "myth"},
                               {"text": long, "angle": "price"}, {"text": "Clip it where the page is", "angle": "how-to"}])
    assert [h["angle"] for h in kept] == ["how-to"] and stats["filler_opener"] == 1 and stats["too_long"] == 1


def item(words, shots=None, **extra):
    text = " ".join(["word"] * words)
    shots = shots if shots is not None else [{"beat": b, "line": "x", "shot": "a close shot of the lamp"}
                                             for b in ("hook", "situation", "point", "cta")]
    return Item(1, text, "script", "problem", extra={"body": "b", "cta": "Tap the link to see it clipped on a bed frame",
                                                     "shots": shots, **extra})


def test_length_outside_55_to_80_is_a_shape_problem_inside_is_not():
    assert any("length" in p for p in _shape_problems(item(SCRIPT_WORDS[0] - 1)))
    assert any("length" in p for p in _shape_problems(item(SCRIPT_WORDS[1] + 1)))
    assert not _shape_problems(item(SCRIPT_WORDS[0])) and not _shape_problems(item(SCRIPT_WORDS[1]))


def test_missing_or_thin_shot_notes_and_claims_in_shot_text_are_problems():
    assert any("shot notes" in p for p in _shape_problems(item(65, shots=[])))
    assert any("missing the cta beat" in p for p in _shape_problems(
        item(65, shots=[{"beat": b, "line": "x", "shot": "a close shot of the lamp"} for b in ("hook", "situation", "point")])))
    thin = [{"beat": b, "line": "x", "shot": "lamp"} for b in ("hook", "situation", "point", "cta")]
    assert any("too short" in p for p in _shape_problems(item(65, shots=thin)))
    shown = [{"beat": b, "line": "x", "shot": "text on screen: clinically proven to cure"} for b in ("hook", "situation", "point", "cta")]
    assert any("shot note" in p and "unlisted" in p for p in _shape_problems(item(65, shots=shown), ALLOWED, []))


def test_a_script_outside_the_length_gets_one_rewrite_then_is_rejected(conn, tmp_path):
    def tweak(brain):
        orig_w, orig_r = brain.write_scripts, brain.rewrite_scripts
        def short(items, *a):
            out = orig_w(items, *a)
            for s in out.values():
                s["body"], s["shots"] = "Short body.", [{**x, "line": ""} if x["beat"] != "hook" else x for x in s["shots"]]
            return out
        brain.write_scripts = short
        brain.rewrite_scripts = lambda items, *a: {i["id"]: {"body": "Still short.", "cta": "Go.", "claims": [], "shots": i["shots"]}
                                                   for i in items}
    run(conn, tmp_path, tweak=tweak)
    rows = conn.execute("select * from scripts").fetchall()
    assert rows and all(r["status"] == "rejected" and r["rewrite_attempted"] for r in rows)
    assert any("length" in x for x in rows[0]["reject_reasons"]) and conn.execute(
        "select count(*) n from jobs where type='creators.cast'").fetchone()["n"] == 0


def test_prompts_carry_the_craft_rules():
    class Spy(LLMBrain):
        name = "spy"
        prompts = []
        def complete(self, *a, **k): return ""
        def complete_json(self, prompt, system=None, schema=None, temperature=None):
            self.prompts.append(prompt)
            return {}
    b = Spy(load_settings({}))
    b.generate_hooks({"product": "p"}, 25, ["claim"])
    b.write_scripts([{"id": 1, "angle": "problem", "hook": "Your desk lamp keeps falling off", "is_review_quote": False}], {"product": "p"}, ["claim"])
    hooks_prompt, script_prompt = b.prompts
    for must in ("pattern_interrupt", "open_loop", "specific_detail", "direct_address", "Banned openers", "rank", "5 to 9 words"):
        assert must in hooks_prompt, must
    for must in ("situation", "SHOW, do not assert", "shot", "60 to 75", "words_for_rest", "cta"):
        assert must in script_prompt, must


def test_hook_schema_requires_rank_and_technique():
    seen = {}
    class Spy(LLMBrain):
        name = "spy"
        def complete(self, *a, **k): return ""
        def complete_json(self, prompt, system=None, schema=None, temperature=None):
            seen["schema"] = schema
            return {}
    Spy(load_settings({})).generate_hooks({"product": "p"}, 5, [])
    assert {"text", "angle", "technique", "rank"} <= set(seen["schema"]["properties"]["hooks"]["items"]["required"])


def test_a_hook_that_is_just_an_allowed_claim_is_dropped():
    kept, stats = clean_hooks([{"text": "Three brightness levels", "angle": "curiosity"},
                               {"text": "Which of the three brightness levels do you read by?", "angle": "curiosity"}],
                              allowed=ALLOWED)
    assert [h["text"][:5] for h in kept] == ["Which"] and stats["claim_copy"] == 1


def test_script_prompt_gives_per_beat_budgets_that_add_up():
    b = LLMBrain._budget("Reading in bed without waking your roommate?")   # 7 words
    total = 7 + b["situation"] + 2 * b["point_each"] + b["cta"]
    assert 67 <= total <= 73 and b["situation"] >= 15 and b["point_each"] >= 10 and b["cta"] >= 8


def test_generic_or_thin_call_to_action_is_a_shape_problem():
    assert any("call to action" in p for p in _shape_problems(item(65, cta="Tap the link to check the details.")))
    assert any("call to action" in p for p in _shape_problems(item(65, cta="Follow for more tips like this one today")))
    assert any("call to action" in p for p in _shape_problems(item(65, cta="Tap the link.")))
    assert not _shape_problems(item(65, cta="Tap the link to see it clipped onto your bed frame."))
