"""The path M0 left out: a real, attributed review may be quoted; nothing else may speak in the first person."""
import pytest

from hookyard_engine.claims import check_claims, parse_reviews, quote_hook_text

ALLOWED = ["Rechargeable over USB-C", "Three brightness levels"]
RAW = [{"quote": "The light is soft and the battery lasts all week.", "author": "Dana R.", "source": "Example Shop reviews"},
       {"quote": "I use it every night and it never flickers", "author": "Sam K.", "source": "Example Shop reviews",
        "url": "https://example.invalid/r/2"}]
REVIEWS, _ = parse_reviews(RAW)


def test_valid_reviews_parse_and_quote_hook_passes():
    assert len(REVIEWS) == 2
    for r in REVIEWS:
        text = quote_hook_text(r)
        assert check_claims(text, ALLOWED, reviews=REVIEWS).ok, text


def test_first_person_review_is_ok_only_as_a_quote():
    quote = quote_hook_text(REVIEWS[1])  # "I use it every night..."
    assert check_claims(quote, ALLOWED, reviews=REVIEWS).ok
    assert not check_claims(quote, ALLOWED, reviews=[]).ok  # no reviews supplied: plain first person


def test_rewriting_a_review_into_presenter_speech_is_rejected():
    assert not check_claims("I use it every night and it never flickers", ALLOWED, reviews=REVIEWS).ok


@pytest.mark.parametrize("text, why", [
    ("“I use it every night and it never flickers” — Alex T., Example Shop reviews", "invented review"),
    ("“I use it every night and it is perfect” — Sam K., Example Shop reviews", "altered quote"),
    ("“I use it every night and it never flickers”", "no attribution"),
    ("“I use it every night and it never flickers” — a happy customer", "wrong attribution"),
    ('"Best lamp ever, I love it" - Sam K., verified buyer', "invented quote with a real name"),
    ("I love how it works: “The light is soft” — Dana R.", "presenter speaks first person around a real quote"),
    ("One customer says it changed my life", "paraphrased testimonial"),
])
def test_adversarial_quotes_rejected(text, why):
    assert not check_claims(text, ALLOWED, reviews=REVIEWS).ok, why


def test_attribution_may_come_before_the_quote():
    t = "Dana R. wrote: “The light is soft and the battery lasts all week.”"
    assert check_claims(t, ALLOWED, reviews=REVIEWS).ok


def test_excerpt_with_ellipsis_is_allowed_when_pieces_are_verbatim_and_in_order():
    ok = "“The light is soft ... lasts all week” — Dana R."
    swapped = "“lasts all week ... The light is soft” — Dana R."
    assert check_claims(ok, ALLOWED, reviews=REVIEWS).ok
    assert not check_claims(swapped, ALLOWED, reviews=REVIEWS).ok


def test_claims_inside_a_real_review_still_need_to_be_allowed():
    risky, _ = parse_reviews([{"quote": "It cured my headaches and is clinically proven", "author": "Pat Q.",
                               "source": "Example Shop reviews"}])
    r = check_claims(quote_hook_text(risky[0]), ALLOWED, reviews=risky)
    assert not r.ok and any("unlisted" in x for x in r.reasons)


@pytest.mark.parametrize("raw, fragment", [
    ({"quote": "Great lamp, really", "author": "Customer", "source": "Shop"}, "author must name"),
    ({"quote": "Great lamp, really", "author": "Anonymous", "source": "Shop"}, "author must name"),
    ({"quote": "Great lamp, really", "author": "Dana R.", "source": ""}, "source"),
    ({"quote": "ok", "author": "Dana R.", "source": "Shop"}, "quote missing"),
    ({"quote": 'He said "great" lamp indeed', "author": "Dana R.", "source": "Shop"}, "double quote"),
])
def test_unusable_reviews_are_dropped_with_reason(raw, fragment):
    good, problems = parse_reviews([raw])
    assert good == [] and fragment in problems[0]


def test_existing_regex_gate_unchanged_without_reviews():
    assert not check_claims("I stopped buying toners after this", ALLOWED).ok
    assert check_claims("Three things to check before you buy a lamp", ALLOWED).ok
