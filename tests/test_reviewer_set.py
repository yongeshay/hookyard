"""Labelled reviewer lines (ci/reviewer_lines.json): the offline gates (regex, stub reviewer) must agree with the labels
where they can, and the engine's own mapping check must stop a reviewer that lies about coverage."""
import json
import pathlib

import pytest

from hookyard_engine.checking import Item, check_items
from hookyard_engine.config import load_settings
from hookyard_engine.registry import get_plugin
from plugins.brain._llm import LLMBrain, shares_content_word

DATA = json.loads((pathlib.Path(__file__).resolve().parents[1] / "ci" / "reviewer_lines.json").read_text())
ALLOWED, BRIEF, LINES = DATA["allowed_claims"], DATA["brief"], DATA["lines"]


def test_set_is_big_enough_and_balanced():
    assert len(LINES) >= 20
    assert sum(x["label"] == "ok" for x in LINES) >= 8 and sum(x["label"] == "reject" for x in LINES) >= 8
    assert sum(x["smoke"] for x in LINES) == 10
    smoke = [x for x in LINES if x["smoke"]]
    assert sum(x["label"] == "ok" for x in smoke) == 5
    assert any("textbook" in x["text"] for x in LINES) and any(x["text"].startswith("Try clipping") for x in LINES)


def test_offline_gates_match_labels_where_they_can():
    brain = get_plugin("brain", settings=load_settings({}))
    out = check_items(brain, [Item(x["id"], x["text"]) for x in LINES], BRIEF, ALLOWED, [])
    for x in LINES:
        if x["label"] == "ok":
            assert out[x["id"]].ok, (x["text"], out[x["id"]].reasons)   # no legitimate line is rejected
        elif x["offline"]:
            assert not out[x["id"]].ok, x["text"]                         # what the offline gates can see, they catch


class Scripted(LLMBrain):
    """An LLM brain whose model answers are canned, to test what the engine does with them."""
    name = "scripted"

    def __init__(self, answer):
        super().__init__(load_settings({}))
        self.answer, self.temperatures = answer, []

    def complete_json(self, prompt, system=None, schema=None, temperature=None):
        self.temperatures.append(temperature)
        return self.answer

    def complete(self, prompt, system=None):
        return ""


def verdict(i, ok, statements=()):
    return {"id": i, "ok": ok, "reasons": [], "statements": [{"text": t, "allowed_claim": c} for t, c in statements]}


def test_reviewer_runs_at_temperature_zero():
    b = Scripted({"verdicts": [verdict(1, True)]})
    b.review_claims([{"id": 1, "text": "Try clipping it on."}], BRIEF, ALLOWED)
    assert b.temperatures == [0.0]


def test_reviewer_lying_about_coverage_is_caught_by_the_engine():
    lie = verdict(1, True, [("costs less than your textbook", "Priced under $30")])
    ok = verdict(2, True, [("it is priced under $30", "Priced under $30")])
    nolist = verdict(3, True, [("lasts twenty hours", "Lasts twenty hours")])
    v = Scripted({"verdicts": [lie, ok, nolist]}).review_claims(
        [{"id": i, "text": "t"} for i in (1, 2, 3)], BRIEF, ALLOWED)
    assert not v[1]["ok"] and "does not match" in v[1]["reasons"][0]
    assert v[2]["ok"]
    assert not v[3]["ok"] and "not covered" in v[3]["reasons"][0]


@pytest.mark.parametrize("statement, claim, expected", [
    ("charges over USB-C", "Rechargeable over USB-C", True),
    ("three levels of light", "Three brightness levels", True),
    ("it folds flat in your bag", "Folds flat to fit in a bag", True),
    ("attach the clamp to the shelf edge", "Clips onto desks, shelves and bed frames", True),
    ("costing less than thirty dollars", "Priced under $30", True),
    ("costs less than a pizza", "Priced under $30", False),
    ("lasts twenty hours", "Warm and cool light modes", False),
])
def test_statement_must_share_a_content_word_with_its_claim(statement, claim, expected):
    assert shares_content_word(statement, claim) is expected


def test_instruction_verdict_from_the_model_is_not_second_guessed():
    # "Try clipping..." has no product statement, so a model ok stands (the earlier false reject was the model's own)
    b = Scripted({"verdicts": [verdict(1, True)]})
    assert b.review_claims([{"id": 1, "text": "Try clipping it to your desk."}], BRIEF, ALLOWED)[1]["ok"]


def test_rubric_carries_examples_and_the_label_rule():
    r = LLMBrain.REVIEW_RUBRIC
    assert "Try clipping it to your desk edge." in r and "Costs less than your textbook." in r
    assert "never judge them" in r and "ALLOW" in r and "REJECT" in r
