"""Two-stage check on the stub brain: regex, then the (stub) LLM reviewer, then one rewrite, then drop."""
from hookyard_engine.checking import Item, check_items, check_with_one_rewrite
from hookyard_engine.claims import parse_reviews, quote_hook_text
from hookyard_engine.config import load_settings
from hookyard_engine.registry import get_plugin

ALLOWED = ["Rechargeable over USB-C", "Three brightness levels"]
BRIEF = {"product": "Fernwick Clip Lamp", "audience": "students"}


def brain():
    return get_plugin("brain", settings=load_settings({}))


def rewrite_with(b):
    def rewrite(failed):
        from dataclasses import replace
        res = b.rewrite_hooks([{"id": it.key, "angle": it.angle, "text": it.text, "reasons": o.reasons}
                               for it, o in failed], BRIEF, ALLOWED)
        return {it.key: replace(it, text=res[it.key]["text"]) for it, _ in failed if it.key in res}
    return rewrite


def test_llm_stage_catches_what_regex_misses():
    b = brain()
    # the hardened deterministic gate now catches the lines this test used to need the reviewer for
    caught = ["Thousands of students swear by this clip lamp", "Users report better focus in a week",
              "Everyone loves how it clips on", "People say it transformed their desk"]
    first = check_items(b, [Item(i, t) for i, t in enumerate(caught)], BRIEF, ALLOWED, [])
    assert all(not first[i].stages["regex"]["ok"] for i in range(len(caught)))
    sneaky = ["Feel the difference in a week", "Word on the street is it clips anywhere",
              "Your desk looks tidier overnight"]
    out = check_items(b, [Item(i, t) for i, t in enumerate(sneaky)], BRIEF, ALLOWED, [])
    for i, t in enumerate(sneaky):
        assert out[i].stages["regex"]["ok"], t           # the regex gate lets these through
        assert not out[i].ok and out[i].stages["llm"], t  # the reviewer does not


def test_regex_failures_skip_the_llm_and_keep_reason():
    out = check_items(brain(), [Item(0, "I stopped buying other lamps")], BRIEF, ALLOWED, [])
    assert not out[0].ok and out[0].stages["llm"] is None and out[0].reasons[0].startswith("regex:")


def test_clean_text_passes_both_stages():
    out = check_items(brain(), [Item(0, "Three things to check before you buy a desk lamp")], BRIEF, ALLOWED, [])
    assert out[0].ok and out[0].stages["llm"]["ok"]


def test_missing_verdict_fails_closed():
    b = brain()
    b.review_claims = lambda items, brief, allowed: {}
    out = check_items(b, [Item(0, "A perfectly fine tip")], BRIEF, ALLOWED, [])
    assert not out[0].ok and "no verdict" in out[0].reasons[0]


def test_brain_without_reviewer_cannot_approve():
    from hookyard_engine.slots import Brain

    class NoReview(Brain):
        name = "noreview"
        def complete(self, prompt, system=None): return ""
        def generate_hooks(self, *a, **k): return []
        def write_script(self, *a, **k): return {}

    # fails closed: nothing is approved, the line is marked unreviewed and the reason names the missing reviewer
    out = check_items(NoReview(settings=load_settings({})), [Item(0, "A fine tip")], BRIEF, ALLOWED, [])
    assert not out[0].ok and out[0].unreviewed and "unavailable (NotImplementedError)" in out[0].reasons[0]


def test_one_rewrite_saves_fixable_and_drops_unfixable_with_reasons():
    b = brain()
    items = [Item(0, "Thousands of customers swear by this lamp"),          # fixable
             Item(1, "Users report clearer results in a week"),              # stub rewrite stays bad
             Item(2, "I stopped buying other lamps"),                        # fixable
             Item(3, "Three things to check before you buy a lamp")]         # fine
    first, final = check_with_one_rewrite(b, items, BRIEF, ALLOWED, [], rewrite_with(b))
    assert [final[k][1].ok for k in range(4)] == [True, False, True, True]
    assert final[0][2] is not None and final[3][2] is None            # rewrite attempted only where needed
    dropped = final[1][1]
    assert any(r.startswith("first attempt:") for r in dropped.reasons) and any(r.startswith("rewrite:") for r in dropped.reasons)
    assert final[0][0].text != items[0].text                          # the saved hook carries the new text


def test_only_one_rewrite_attempt():
    b = brain()
    calls = []
    inner = rewrite_with(b)
    def counting(failed):
        calls.append(len(failed))
        return inner(failed)
    check_with_one_rewrite(b, [Item(0, "Users report clearer results in a week")], BRIEF, ALLOWED, [], counting)
    assert calls == [1]


def test_unchanged_rewrite_is_a_failure():
    b = brain()
    items = [Item(0, "I stopped buying other lamps")]
    _, final = check_with_one_rewrite(b, items, BRIEF, ALLOWED, [], lambda failed: {it.key: it for it, _ in failed})
    assert not final[0][1].ok and "rewrite: unchanged" in final[0][1].reasons
    assert final[0][1].reasons[0].startswith("first attempt: regex:")


def test_quote_hooks_are_not_rewritable_and_pass_with_attribution():
    reviews, _ = parse_reviews([{"quote": "The light is soft and the battery lasts all week.", "author": "Dana R.",
                                 "source": "Example Shop reviews"}])
    good = Item(0, quote_hook_text(reviews[0]), verified_quote=True, rewritable=False)
    forged = Item(1, "“The light is soft, I love it” — Dana R., Example Shop reviews", verified_quote=True,
                  rewritable=False)
    _, final = check_with_one_rewrite(brain(), [good, forged], BRIEF, ALLOWED, reviews, lambda f: 1 / 0)
    assert final[0][1].ok and not final[1][1].ok and final[1][2] is None


def test_real_review_making_a_results_claim_is_rejected_by_the_reviewer():
    reviews, _ = parse_reviews([{"quote": "Great lamp, guaranteed better grades in a week", "author": "Lee P.",
                                 "source": "Example Shop reviews"}])
    out = check_items(brain(), [Item(0, quote_hook_text(reviews[0]), verified_quote=True)], BRIEF, ALLOWED, reviews)
    assert not out[0].ok
