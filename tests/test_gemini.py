import json

import pytest

from hookyard_engine.config import load_settings
from hookyard_engine.registry import get_plugin
from plugins.brain.gemini import GeminiError, LlmCallCapExceeded


def ok(text):
    return {"candidates": [{"content": {"parts": [{"text": text}]}}]}


@pytest.fixture
def brain(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-test")
    monkeypatch.setenv("HOOKYARD_LLM_MIN_INTERVAL_S", "0")
    monkeypatch.delenv("HOOKYARD_GEMINI_JSON_STYLE", raising=False)
    b = get_plugin("brain", "gemini", settings=load_settings({"HOOKYARD_GEMINI_MODEL": "m1"}))
    b.sleeps = []
    b._sleep = b.sleeps.append
    return b


def test_retries_429_using_server_delay_then_succeeds(brain):
    seq = [GeminiError("HTTP 429", 429, "RESOURCE_EXHAUSTED", 12.0), GeminiError("HTTP 503", 503), ok('{"a": 1}')]
    def post(url, body, key):
        r = seq.pop(0)
        if isinstance(r, Exception):
            raise r
        return r
    brain._post = post
    assert brain.complete_json("p") == {"a": 1}
    assert brain.calls == 3 and brain.retries == 2 and brain.sleeps == [13.0, 16]
    assert brain.errors == {"HTTP429": 1, "HTTP503": 1}


def test_falls_back_to_next_model_after_repeated_503_and_remembers(brain):
    brain.models = ["m1", "m2"]
    urls = []
    def post(url, body, key):
        urls.append(url)
        if "/m1:" in url:
            raise GeminiError("HTTP 503", 503, "UNAVAILABLE")
        return ok('{"a": 1}')
    brain._post = post
    assert brain.complete_json("p") == {"a": 1}
    assert [u.split("/models/")[1].split(":")[0] for u in urls] == ["m1"] * 6 + ["m2"]
    brain.complete_json("q")
    assert urls[-1].endswith("/m2:generateContent") and brain.models_used == {"m1", "m2"}


def test_exhausted_quota_switches_model_without_waiting(brain):
    brain.models = ["m1", "m2"]
    def post(url, body, key):
        if "/m1:" in url:
            raise GeminiError("HTTP 429", 429, "RESOURCE_EXHAUSTED", 63650.0)
        return ok("{}")
    brain._post = post
    brain.complete("x")
    assert brain.calls == 2 and brain.sleeps == []


def test_non_retryable_error_is_raised_with_no_key_in_it(brain):
    def post(url, body, key):
        raise GeminiError("HTTP 403 PERMISSION_DENIED", 403, "PERMISSION_DENIED")
    brain._post = post
    with pytest.raises(GeminiError) as e:
        brain.complete("hi")
    assert "fake-key-for-test" not in str(e.value) and brain.calls == 1


def test_call_cap_is_enforced(brain):
    brain.max_calls = 2
    brain._post = lambda *a: ok("x")
    brain.complete("a"); brain.complete("b")
    with pytest.raises(LlmCallCapExceeded):
        brain.complete("c")
    assert brain.calls == 2


def test_json_style_falls_back_on_400_and_remembers(brain):
    bodies = []
    def post(url, body, key):
        bodies.append(body)
        if "responseMimeType" in body["generationConfig"] or "responseFormat" in body["generationConfig"]:
            raise GeminiError("HTTP 400 INVALID_ARGUMENT", 400, "INVALID_ARGUMENT")
        return ok('{"x": true}')
    brain._post = post
    assert brain.complete_json("p") == {"x": True}
    assert brain.working_style == "prompt" and len(bodies) == 3
    brain.complete_json("q")
    assert len(bodies) == 4  # remembered: goes straight to the working style
    assert "JSON only" in bodies[-1]["contents"][0]["parts"][0]["text"]


def test_request_shape_and_model_in_url(brain):
    seen = {}
    def post(url, body, key):
        seen.update(url=url, body=body, key=key)
        return ok("hello")
    brain._post = post
    brain.complete("hi", system="sys")
    assert seen["url"].endswith("/v1beta/models/m1:generateContent")
    assert seen["body"]["systemInstruction"]["parts"][0]["text"] == "sys"


def test_invalid_json_gets_one_repair_call_then_fails(brain):
    brain._post = lambda *a: ok("not json")
    with pytest.raises(GeminiError):
        brain.complete_json("p")
    assert brain.calls == 2


def test_thought_parts_are_ignored(brain):
    brain._post = lambda *a: {"candidates": [{"content": {"parts": [{"text": "secret thinking", "thought": True},
                                                                    {"text": '{"k": 1}'}]}}]}
    assert brain.complete_json("p") == {"k": 1}


def test_generate_hooks_chunks_of_25_and_avoids_repeats(brain):
    prompts = []
    def post(url, body, key):
        prompts.append(body["contents"][0]["parts"][0]["text"])
        n = len(prompts)
        return ok(json.dumps({"hooks": [{"text": f"hook {n}-{i}", "angle": "price", "claims": []} for i in range(25)]}))
    brain._post = post
    hooks = brain.generate_hooks({"product": "p"}, 50, ["claim a"])
    assert len(hooks) == 50 and brain.calls == 2
    assert "hook 1-0" in prompts[1] and "hook 1-0" not in prompts[0]


def test_review_and_rewrite_parse(brain):
    brain._post = lambda *a: ok(json.dumps({"verdicts": [{"id": 3, "ok": False, "reasons": ["implied testimonial"]},
                                                          {"id": 4, "ok": True}]}))
    v = brain.review_claims([{"id": 3, "text": "x"}, {"id": 4, "text": "y"}], {}, [])
    assert v == {3: {"ok": False, "reasons": ["implied testimonial"]}, 4: {"ok": True, "reasons": []}}


def test_reviewer_statement_mapping_is_verified_in_code_not_trusted(brain):
    allowed = ["Rechargeable over USB-C", "Three brightness levels"]
    brain._post = lambda *a: ok(json.dumps({"verdicts": [
        # the model says ok, but one product statement maps to nothing on the list
        {"id": 1, "ok": True, "reasons": [], "statements": [
            {"text": "charges over USB-C", "allowed_claim": "rechargeable over  usb-c"},
            {"text": "holds firmly without leaving marks", "allowed_claim": ""}]},
        # the model invents a claim string that is not on the list
        {"id": 2, "ok": True, "reasons": [], "statements": [{"text": "waterproof", "allowed_claim": "Waterproof"}]},
        {"id": 3, "ok": True, "reasons": [], "statements": [{"text": "three levels", "allowed_claim": "Three brightness levels"}]}]}))
    v = brain.review_claims([{"id": i, "text": "t"} for i in (1, 2, 3)], {}, allowed)
    assert not v[1]["ok"] and "leaving marks" in v[1]["reasons"][0]
    assert not v[2]["ok"] and v[3]["ok"]
