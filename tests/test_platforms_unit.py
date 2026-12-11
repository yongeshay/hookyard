"""M6 unit tests that need no database: error mapping, retry, winner statistics, simulator, chunks, redaction."""
import random

import pytest

from hookyard_engine.platforms import errors, hookstats, simstats
from hookyard_engine.platforms.credentials import NoneCredentials, get_credentials
from hookyard_engine.platforms.errors import NotConnected, PlatformError
from hookyard_engine.platforms.http import FileBody, HttpRequest, LiveSender, SandboxSender, redact_url
from hookyard_engine.platforms.retry import backoff_s, call_with_retries
from plugins.publish.tiktok import chunk_plan
from plugins.publish.youtube import shorts_title


# ---- error mapping -------------------------------------------------------------------------------------------
@pytest.mark.parametrize("status,body,state,code", [
    (403, {"error": {"code": "unaudited_client_can_only_post_to_private_accounts", "message": "x"}}, "needs_audit", None),
    (403, {"error": {"code": "spam_risk_too_many_posts"}}, "rate_limited", None),
    (429, {"error": {"code": "rate_limit_exceeded"}}, "rate_limited", None),
    (429, {}, "rate_limited", None),
    (401, {"error": {"code": "access_token_invalid"}}, "auth_expired", None),
    (401, {"error": {"code": "scope_not_authorized"}}, "auth_expired", None),
    (400, {"error": {"code": "invalid_param"}}, "rejected", None),
    (403, {"error": {"code": "url_ownership_unverified"}}, "rejected", None),
    (403, {"error": {"code": "privacy_level_option_mismatch"}}, "rejected", None),
    (500, {"error": {"code": "internal_error"}}, None, None),
    (503, None, None, None),
])
def test_tiktok_error_mapping(status, body, state, code):
    e = errors.map_tiktok_error(status, body)
    assert e.state == state and (e.transient == (state is None))


@pytest.mark.parametrize("status,err,state", [
    (400, {"code": 190, "message": "expired"}, "auth_expired"),
    (400, {"code": 200, "message": "permission"}, "auth_expired"),
    (403, {"code": 4, "message": "app limit"}, "rate_limited"),
    (400, {"code": 9, "error_subcode": 2207042, "message": "limit"}, "rate_limited"),
    (400, {"code": 100, "error_subcode": 2207026, "message": "bad format"}, "rejected"),
    (400, {"code": 2207, "error_subcode": 2207001, "message": "server"}, None),
    (500, {"code": 1}, None),
])
def test_meta_error_mapping(status, err, state):
    assert errors.map_meta_error(status, {"error": err}).state == state


@pytest.mark.parametrize("status,reason,state", [
    (403, "quotaExceeded", "rate_limited"), (403, "uploadLimitExceeded", "rate_limited"),
    (401, "authError", "auth_expired"), (403, "insufficientPermissions", "auth_expired"),
    (400, "invalidVideoMetadata", "rejected"), (503, "backendError", None)])
def test_youtube_error_mapping(status, reason, state):
    body = {"error": {"code": status, "message": "m", "errors": [{"reason": reason}]}}
    assert errors.map_youtube_error(status, body).state == state


def test_retry_after_header_is_read():
    assert errors.map_tiktok_error(429, {}, {"Retry-After": "12"}).retry_after_s == 12


# ---- retry ---------------------------------------------------------------------------------------------------
def test_retry_transient_then_success_and_backoff_grows():
    calls, slept = [], []

    def fn():
        calls.append(1)
        if len(calls) < 3:
            raise PlatformError(None, "http_503")
        return "ok"

    assert call_with_retries(fn, attempts=4, sleep=slept.append) == "ok" and len(calls) == 3
    assert len(slept) == 2 and slept[1] > slept[0]
    assert backoff_s(1, jitter=0) == 2 and backoff_s(3, jitter=0) == 8 and backoff_s(20, jitter=0) == 60


def test_retry_never_retries_a_real_answer_and_gives_up():
    n = []
    with pytest.raises(PlatformError):
        call_with_retries(lambda: n.append(1) or (_ for _ in ()).throw(PlatformError("rejected", "invalid_param")),
                          sleep=lambda s: None)
    assert len(n) == 1
    with pytest.raises(PlatformError):
        call_with_retries(lambda: (_ for _ in ()).throw(PlatformError(None, "http_500")), attempts=3, sleep=lambda s: None)


def test_retry_obeys_retry_after():
    slept, n = [], []

    def fn():
        n.append(1)
        if len(n) == 1:
            raise PlatformError(None, "x", retry_after_s=7)
        return 1

    call_with_retries(fn, sleep=slept.append)
    assert slept == [7]


# ---- winner statistics ---------------------------------------------------------------------------------------
def arms(rates, imps):
    return {i: (int(r * imps), imps) for i, r in enumerate(rates)}


def test_clear_winner_and_dud_with_enough_evidence():
    rates = [0.30] * 17 + [0.45, 0.20, 0.30]
    v = hookstats.evaluate(arms(rates, 2000), 48)
    assert v[17].state == "winner" and v[18].state == "paused"
    assert all(v[i].state == "testing" for i in range(17))
    assert v[17].ci_low < v[17].rate < v[17].ci_high


def test_no_decisions_below_minimum_impressions_even_for_huge_gaps():
    v = hookstats.evaluate(arms([0.3] * 18 + [0.9, 0.05], 400), 48)
    assert {x.state for x in v.values()} == {"testing"} and "impressions" in v[18].reason


def test_no_decisions_before_minimum_hours():
    v = hookstats.evaluate(arms([0.3] * 18 + [0.6, 0.1], 5000), 12)
    assert {x.state for x in v.values()} == {"testing"} and "needs 24" in v[18].reason


def test_small_real_difference_is_not_a_winner():
    v = hookstats.evaluate(arms([0.30] * 19 + [0.315], 1500), 48)   # +5% relative, under the 10% margin
    assert v[19].state == "testing"


def test_too_few_variants_with_data():
    v = hookstats.evaluate({0: (900, 2000), 1: (100, 2000)}, 48)
    assert {x.state for x in v.values()} == {"testing"}


def test_evaluate_is_deterministic():
    a = hookstats.evaluate(arms([0.3] * 19 + [0.42], 1200), 48, seed=5)
    b = hookstats.evaluate(arms([0.3] * 19 + [0.42], 1200), 48, seed=5)
    assert {k: (v.state, v.p_better) for k, v in a.items()} == {k: (v.state, v.p_better) for k, v in b.items()}


def test_null_experiment_makes_no_winners():
    """20 identical hooks, many runs: noise must not create winners (the rule is meant to be this strict)."""
    rng, false_winners = random.Random(7), 0
    for _ in range(25):
        data = {i: (sum(rng.random() < 0.3 for _ in range(1000)), 1000) for i in range(20)}
        v = hookstats.evaluate(data, 48, seed=rng.randrange(10**6), draws=800)
        false_winners += sum(x.state == "winner" for x in v.values())
    assert false_winners == 0


# ---- simulator -----------------------------------------------------------------------------------------------
def test_simulator_is_deterministic_flagged_and_prefix_consistent():
    budgets = {i: 5.0 for i in range(20)}
    a, b = simstats.read(budgets, 48, group="g"), simstats.read(budgets, 48, group="g")
    assert a == b and all(r["is_simulated"] is True for r in a.values())
    early = simstats.read(budgets, 24, group="g")
    assert all(early[k]["impressions"] <= a[k]["impressions"] for k in a)
    kinds = [r["true_kind"] for r in a.values()]
    assert kinds.count("winner") == 3 and kinds.count("dud") == 3
    assert simstats.read(budgets, 48, simstats.SimConfig(seed=2), group="g") != a


def test_simulated_loop_finds_the_true_winners():
    budgets = {i: 5.0 for i in range(20)}
    sim = simstats.read(budgets, 48, group="v1")
    v = hookstats.evaluate({k: (r["views_3s"], r["impressions"]) for k, r in sim.items()}, 48)
    picked = {k for k, x in v.items() if x.state == "winner"}
    assert picked == {k for k, r in sim.items() if r["true_kind"] == "winner"}


# ---- transport pieces ----------------------------------------------------------------------------------------
def test_chunk_plan_covers_the_file_exactly():
    assert chunk_plan(3_000_000) == [(0, 2_999_999)]
    plan = chunk_plan(25 * 1024 * 1024 + 5)
    assert plan[0][0] == 0 and plan[-1][1] == 25 * 1024 * 1024 + 4 and len(plan) == 2
    assert all(plan[i][1] + 1 == plan[i + 1][0] for i in range(len(plan) - 1))
    assert all(b - a + 1 >= 5 * 1024 * 1024 for a, b in plan)


def test_shorts_title():
    assert shorts_title("Hello there") == "Hello there #Shorts"
    assert shorts_title("x" * 300).endswith("#Shorts") and len(shorts_title("x" * 300)) <= 100
    assert shorts_title("already #shorts") == "already #shorts"


def test_redaction_and_sandbox_sender_sends_nothing():
    s = SandboxSender()
    r = s.call(HttpRequest("a", "POST", "https://graph.facebook.com/v24.0/1/media?access_token=SECRET&x=1",
                           headers={"Authorization": "Bearer SECRET"}, file=FileBody("stub://v", 0, 9, 10)), {"id": "c"})
    text = str(s.log)
    assert "SECRET" not in text and r.sandbox and r.json == {"id": "c"} and s.log[0]["body"]["bytes"] == 10
    assert "SECRET" not in redact_url("https://x.example/p?access_token=SECRET")


def test_live_sender_refuses_in_sandbox_and_unknown_hosts():
    with pytest.raises(errors.Refusal):
        LiveSender(object(), "t", errors.map_tiktok_error, sandbox=True)
    live = LiveSender(object(), "t", errors.map_tiktok_error, sandbox=False)
    with pytest.raises(errors.Refusal):
        live.call(HttpRequest("x", "GET", "https://evil.example/steal"))
    with pytest.raises(errors.Refusal):
        live.call(HttpRequest("x", "GET", "http://open.tiktokapis.com/insecure"))


def test_none_credentials():
    with pytest.raises(NotConnected):
        NoneCredentials().get("tiktok", 1, 2)
    with pytest.raises(NotConnected):
        get_credentials("none").get("youtube", 1, None)
