import pytest

from hookyard_engine.claims import check_claims

ALLOWED = ["Gentle on sensitive skin", "Reduces the look of redness"]


@pytest.mark.parametrize("text", [
    "I stopped buying toners after this",
    "My dermatologist asked what I was using",
    "I've never had skin this clear",
    "Honestly it changed my life",
    "My dermatologist told me to switch",
    "As a customer I can say it works",
    "Ever since I started, no more breakouts",
    "It cured me of acne",
])
def test_rejects_testimonials_and_personal_experience(text):
    r = check_claims(text, ALLOWED)
    assert not r.ok and r.reasons


@pytest.mark.parametrize("text", [
    "Here is a three-second routine for sensitive skin",
    "Three things to check before you buy a serum",
    "Gentle on sensitive skin, and here is why",
    "Let's look at how it works",
    "Reduces the look of redness, see for yourself",
])
def test_accepts_presenter_voice_and_allowed_claims(text):
    r = check_claims(text, ALLOWED)
    assert r.ok, r.reasons


def test_rejects_unlisted_product_claims():
    for text in ["Clinically proven to clear acne", "Guaranteed results in 7 days", "Cures eczema",
                 "100% natural and dermatologist-approved"]:
        r = check_claims(text, ALLOWED)
        assert not r.ok and any("unlisted" in x for x in r.reasons), text


def test_declared_claims_must_be_on_the_list():
    assert check_claims("Gentle on sensitive skin", ALLOWED, ["gentle on sensitive skin"]).ok
    r = check_claims("A great serum", ALLOWED, ["Removes wrinkles"])
    assert not r.ok and "claim not on allowed list" in r.reasons[0]


def test_allowed_claim_does_not_unlock_other_risky_phrases():
    r = check_claims("Gentle on sensitive skin and guaranteed to work", ALLOWED)
    assert not r.ok


def test_empty_allowed_list_blocks_all_claim_phrases():
    assert not check_claims("Reduces the look of redness", []).ok
    assert check_claims("Three steps to try tonight", []).ok


@pytest.mark.parametrize("text", ["Secure it to your desk edge in one go", "Securely clip it on", "A scurrilous myth about lamps",
                                  "Precured is not a word to use here", "Reduction of clutter starts here"])
def test_risky_words_match_whole_words_only(text):
    # "secure" contains "cure" but is not a claim; found when the real brain wrote a hook with it
    assert check_claims(text, ALLOWED).ok, check_claims(text, ALLOWED).reasons


@pytest.mark.parametrize("text", ["It cured my headaches", "This cures eczema", "Healing in a week", "It heals dry hands",
                                  "Removes wrinkles fast", "It reduced my redness", "Guaranteed to work", "Treats acne"])
def test_whole_word_matching_still_catches_real_claims(text):
    assert not check_claims(text, ALLOWED).ok


@pytest.mark.parametrize("text", ["It costs less than your textbook", "Cheaper than a floor lamp", "Better than any other clip lamp",
                                  "Brighter than the rest"])
def test_product_comparisons_are_claims_that_need_to_be_allowed(text):
    # found in real output: the LLM reviewer let "costs less than your textbook" through once
    r = check_claims(text, ALLOWED)
    assert not r.ok and any("unlisted" in x for x in r.reasons)


def test_comparison_allowed_when_the_brand_lists_it():
    assert check_claims("Cheaper than a floor lamp", ["Cheaper than a floor lamp"]).ok
