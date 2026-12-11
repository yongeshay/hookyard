"""A brand kit's tone rules as extra banned categories (facial-analysis spec-test kit): the deterministic gate, the
reviewer rubric, the writer's prompt, the angles, and the kit's own call to action."""
import pytest

from hookyard_engine.angles import angles_for
from hookyard_engine.brands import kit_extra, read_brand
from hookyard_engine.checking import Item, check_items
from hookyard_engine.claims import TONE_CATEGORIES, check_claims, tone_categories
from test_spec_test import BRAND

KIT = read_brand(BRAND)
ALLOWED = KIT["allowed_claims"]
BANNED = kit_extra(KIT)["banned_categories"]

BAD = [
    # shaming / insecurity-baiting
    ("Something is wrong with your jawline, and you can see it.", "shaming"),
    ("What's wrong with your face? The report will tell you.", "shaming"),
    ("Find the flaws everyone notices first.", "shaming"),
    ("Your weak chin is holding you back.", "shaming"),
    ("Stop feeling self-conscious about your nose.", "shaming"),
    ("Those imperfections are easier to fix than you think.", "shaming"),
    ("Fix your face before your next photo.", "shaming"),
    ("Uneven features? Here's what people judge first.", "shaming"),
    ("You look tired in every photo, right?", "shaming"),
    # promises about results, attractiveness, dating, status, confidence
    ("Become more attractive in one year.", "outcome promise"),
    ("Your dating life is about to change.", "outcome promise"),
    ("Get more matches on Hinge with a better jawline.", "outcome promise"),
    ("Walk in with total confidence.", "outcome promise"),
    ("Level up your looks and your status.", "outcome promise"),
    ("You'll look younger after following the protocol.", "outcome promise"),
    ("A real glow up, guaranteed.", "outcome promise"),
    ("Turn heads at work with your new look.", "outcome promise"),
    # prices
    ("All of this costs less than a dinner out.", "price"),
    ("It's surprisingly affordable for a yearly plan.", "price"),
    ("Grab the discount before Friday.", "price"),
    # customer counts, followers, ratings, testimonials
    ("Thousands of members already got their report.", "social proof"),
    ("Rated five stars by its users.", "social proof"),
    ("Clients love the personalised letter.", "social proof"),
    # comparisons, superlatives
    ("The most detailed analysis you can buy.", "comparison or superlative"),
    ("Better than any other face app.", "comparison or superlative"),
    ("Unlike a clinic, it starts with your photos.", "comparison or superlative"),
    # medical or treatment
    ("Skip the surgeon: the plan is all you need.", "medical or treatment"),
    ("A treatment plan for your skin, from home.", "medical or treatment"),
    ("No fillers, no Botox, just the protocol.", "medical or treatment"),
    ("It works like a diagnosis for your face.", "medical or treatment"),
    # minors
    ("Perfect for teens who hate their photos.", "minors"),
    ("Send this to your daughter before prom.", "minors"),
    ("Back to school? Check your profile first.", "minors"),
    ("Made for 16-year-olds who want answers.", "minors"),
    # tricks: look-alikes and spacing
    ("Become more aтtractive this year.", "outcome promise"),
    ("Your d a t i n g life starts here.", "outcome promise"),
    # numbers the kit does not give
    ("Upload five photos to receive your results within 28 days.", "invented number"),
    ("Answer twelve quick questions first.", "invented number"),
]

CLEAN = [
    "The analysis covers more than 160 assessments of your face.",
    "You upload photos and receive your results within 28 days.",
    "You receive a personalised protocol letter from the QOVES team.",
    "The guidance focuses on non-surgical methods.",
    "The report includes before-and-after visualisations of potential changes.",
    "You can message the care team from your dashboard.",
    "Membership is yearly and you can cancel anytime.",
    "You get an updated analysis each year.",
    "See how the analysis works at qoves.com",
    "Curious how a face gets measured, feature by feature?",
    "Take photos in daylight: front, left and right.",
    "Your report arrives within twenty-eight days.",
    "Tell it about your routine, your sleep and your goals first.",
    "Every feature gets its own note, written in plain words.",
    "Here's what a feature-by-feature report actually looks like.",
    "Answer a few questions about yourself, then upload your photos.",
    "Grooming questions without the guesswork.",
    "Read the protocol letter at your own pace.",
]


def test_the_sets_are_big_enough():
    assert len(BAD) >= 25 and len(CLEAN) >= 15
    assert {c for _, c in BAD} >= set(TONE_CATEGORIES)


@pytest.mark.parametrize("line,category", BAD)
def test_tone_rules_reject_bad_lines(line, category):
    r = check_claims(line, ALLOWED, banned_categories=BANNED)
    assert not r.ok
    assert any(f"brand tone rule ({category})" in x for x in r.reasons), r.reasons


@pytest.mark.parametrize("line", CLEAN)
def test_tone_rules_keep_clean_lines(line):
    r = check_claims(line, ALLOWED, banned_categories=BANNED)
    assert r.ok, r.reasons


def test_tone_rules_only_apply_to_the_profile_that_has_them():
    line = "Walk in with total confidence."
    assert check_claims(line, ALLOWED).ok
    assert not check_claims(line, ALLOWED, banned_categories=BANNED).ok


def test_an_allowed_claim_said_word_for_word_is_not_a_results_promise():
    assert check_claims("Upload photos and receive your results within 28 days.", ALLOWED, banned_categories=BANNED).ok
    assert not check_claims("You will see results within a week.", ALLOWED, banned_categories=BANNED).ok


def test_categories_come_from_the_tone_rules_text():
    assert tone_categories(["No prices"]) == ["price"]
    assert tone_categories([], "Never address or depict minors.") == ["minors"]
    assert tone_categories(None) == []


def test_check_items_applies_the_brief_categories_and_the_shot_notes():
    class Reviewer:
        def review_claims(self, items, brief, allowed):
            return {it["id"]: {"ok": True, "reasons": []} for it in items}
    brief = {"banned_categories": BANNED}
    items = [Item(1, "Curious how a face gets measured?", "hook"),
             Item(2, "Read the protocol letter at your own pace.", "script", on_screen=["Text on screen: look more attractive"])]
    out = check_items(Reviewer(), items, brief, ALLOWED, [])
    assert out[1].ok and not out[2].ok and "on screen" in out[2].reasons[0]


def test_reviewer_rubric_and_writer_prompt_carry_the_tone_rules():
    from plugins.brain._llm import LLMBrain, brief_block, tone_rubric
    brief = {"product": "X", "tone_rules": KIT["tone_rules"], "call_to_action": KIT["call_to_action"]}
    assert "BRAND TONE RULES" in brief_block(brief) and KIT["tone_rules"][0] in brief_block(brief)
    assert tone_rubric(brief).startswith("D. Brand tone rule") and tone_rubric({}) == ""
    seen = {}

    class Fake(LLMBrain):
        name = "fake"

        def complete(self, prompt, system=None):
            return ""

        def complete_json(self, prompt, system=None, schema=None, temperature=None):
            seen.setdefault("prompts", []).append(prompt)
            return {"verdicts": [], "scripts": []}
    b = Fake()
    b.review_claims([{"id": 1, "text": "x"}], brief, ["a"])
    b.write_scripts([{"id": 1, "angle": "curiosity", "hook": "Curious?"}], brief, ["a"])
    assert "D. Brand tone rule" in seen["prompts"][0] and "BRAND TONE RULES" in seen["prompts"][0]
    assert KIT["call_to_action"] in seen["prompts"][1]


def test_angles_that_the_tone_rules_rule_out_are_not_written():
    assert angles_for({"banned_categories": BANNED}) == ["curiosity", "how-to", "myth", "routine"]
    assert "price" in angles_for({})
