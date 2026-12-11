import importlib.util
import json
import os
import pathlib

CI = pathlib.Path(__file__).resolve().parents[1] / "ci"


def load(name):
    spec = importlib.util.spec_from_file_location(name, CI / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_local_checks_report_booleans_only():
    vs = load("verify_secrets")
    env = {"GEMINI_API_KEY": "SECRET-ONE", "MODAL_TOKEN_ID": "ak-SECRET-TWO", "MODAL_TOKEN_SECRET": "wrong-SECRET-THREE"}
    out = vs.local_checks(env)
    assert out["modal_token_id_prefix_ok"] is True and out["modal_token_secret_prefix_ok"] is False
    assert all(isinstance(v, bool) for v in out.values())
    assert "SECRET" not in json.dumps(out)


def test_missing_secrets_fail_without_network(monkeypatch):
    vs = load("verify_secrets")
    monkeypatch.setattr(vs, "check_modal", lambda env: (_ for _ in ()).throw(AssertionError("no call expected")))
    monkeypatch.setattr(vs, "check_gemini", lambda env: (_ for _ in ()).throw(AssertionError("no call expected")))
    res = vs.run({})
    assert res["ok"] is False and res["errors"]["modal_auth_ok"] == "MissingSecret"
    assert res["errors"]["gemini_auth_ok"] == "MissingSecret"


def test_result_never_contains_secret_values(monkeypatch):
    vs = load("verify_secrets")
    monkeypatch.setattr(vs, "check_modal", lambda env: (True, None))
    monkeypatch.setattr(vs, "check_gemini", lambda env: (False, "HTTPError400", False, 0))
    env = {"GEMINI_API_KEY": "gem-VALUE", "MODAL_TOKEN_ID": "ak-VALUE", "MODAL_TOKEN_SECRET": "as-VALUE"}
    res = vs.run(env)
    assert "VALUE" not in json.dumps(res)
    assert res["checks"]["modal_auth_ok"] is True and res["errors"] == {"gemini_auth_ok": "HTTPError400"}
    assert res["ok"] is False


def test_summarize_junit(tmp_path):
    s = load("summarize_junit")
    x = tmp_path / "j.xml"
    x.write_text('<testsuites><testsuite tests="10" failures="1" errors="0" skipped="2"/></testsuites>')
    assert s.summarize(str(x)) == {"passed": 7, "failed": 1, "skipped": 2, "total": 10, "ok": False,
                                   "failed_tests": [], "failed_tests_more": 0}
    x.write_text('<testsuites><testsuite tests="3" failures="0" errors="0" skipped="0"/></testsuites>')
    assert s.summarize(str(x))["ok"] is True


def test_summarize_junit_names_failed_tests_max_20(tmp_path):
    s = load("summarize_junit")
    cases = "".join(f'<testcase classname="tests.test_x" name="test_{i}"><failure message="boom"/></testcase>' for i in range(25))
    cases += '<testcase classname="tests.test_x" name="test_err"><error message="e"/></testcase><testcase classname="tests.test_x" name="test_fine"/>'
    x = tmp_path / "j.xml"
    x.write_text(f'<testsuites><testsuite tests="27" failures="25" errors="1" skipped="0">{cases}</testsuite></testsuites>')
    r = s.summarize(str(x))
    assert len(r["failed_tests"]) == 20 and r["failed_tests"][0] == "tests.test_x::test_0" and r["failed_tests_more"] == 6
    assert "tests.test_x::test_fine" not in r["failed_tests"]


def test_seed_demo_writes_the_008_approval_shapes(conn, monkeypatch):
    monkeypatch.syspath_prepend(str(CI))
    import psycopg
    from datetime import datetime, timezone
    seed_demo = load("seed_demo")
    url = os.environ["DATABASE_URL"]
    schema = conn.execute("select current_schema() as s").fetchone()["s"]
    c = psycopg.connect(url, autocommit=True, options=f"-c search_path={schema}")
    try:
        now = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
        assert seed_demo.seed(c, now, False)["seed_version"] == seed_demo.SEED_VERSION >= 3
        assert seed_demo.seed(c, now, False)["already_seeded"] is True            # idempotent
        c.execute("update settings set value='2'::jsonb where key='demo_seed_version'")      # an older seed: replaced in place
        assert seed_demo.seed(c, now, False)["replaced"] is True
        rows = {}
        for kind, payload in c.execute("select kind, payload from approvals"):
            rows.setdefault(kind, []).append(payload)
        assert set(rows) == {"post_batch", "ad_test", "budget_move", "claims_review"}
        assert all("ad_test" not in p and p["spends_money"] is False for p in rows["post_batch"])
        for p in rows["ad_test"]:
            assert p["unit"] == "per_day" and p["total_daily_usd"] == 20 * p["daily_usd_each"] and p["hours"] and p["max_total_usd"]
        for p in rows["budget_move"]:
            assert p["unit"] == "per_day" and "extra_usd_per_day" in p and "max_total_usd" in p and "pauses" in p
        p = rows["claims_review"][0]
        assert p["hook_ids"] and len(p["hook_ids"]) == len(p["lines"])
        assert c.execute("select count(*) from profiles").fetchone()[0] == 1
    finally:
        c.close()


def _smoke(monkeypatch):
    monkeypatch.setenv("HOOKYARD_BRAIN", "stub")      # the module sets defaults at import; keep them out of other tests
    monkeypatch.setenv("HOOKYARD_TRENDS", "stub")
    return load("pipeline_smoke")


def test_reviewer_scoring_agreement_accuracy_and_error_ids(monkeypatch):
    ps = _smoke(monkeypatch)
    lines = [{"id": 1, "label": "ok"}, {"id": 2, "label": "ok"}, {"id": 3, "label": "reject"}, {"id": 4, "label": "reject"}]
    same = {1: True, 2: True, 3: False, 4: False}
    r = ps.score_reviewer(lines, [same, same])
    assert r["agreement"] == 1.0 and r["accuracy"] == 1.0 and r["false_reject_ids"] == [] and r["false_pass_ids"] == []
    flaky = {1: True, 2: False, 3: False, 4: True}      # 2 false reject, 4 false pass
    r = ps.score_reviewer(lines, [same, flaky])
    assert r["agreement"] == 0.5 and r["disagreed_ids"] == [2, 4]
    assert r["accuracy"] == 0.75 and r["false_reject_ids"] == [2] and r["false_pass_ids"] == [4]
    r = ps.score_reviewer(lines, [same, {1: True}])      # missing verdicts are disagreements and wrong
    assert r["agreement"] == 0.25 and r["accuracy"] == 0.625


def test_reviewer_consistency_runs_ten_lines_twice(monkeypatch):
    ps = _smoke(monkeypatch)
    data = json.loads((CI / "reviewer_lines.json").read_text())
    calls = []

    class B:
        def review_claims(self, items, brief, allowed):
            calls.append(len(items))
            return {i["id"]: {"ok": "less than" not in i["text"], "reasons": []} for i in items}

    numbers, details = ps.reviewer_consistency(B(), data)
    assert calls == [10, 10] and numbers["agreement"] == 1.0 and len(details) == 10


def test_smoke_workflow_probes_only_on_request_and_has_a_daily_schedule():
    text = (CI.parent / ".github" / "workflows" / "pipeline-smoke.yml").read_text()
    assert "cron:" in text and "trends-live" in text          # the daily scan writes to the live database
    assert "ci/smoke-trigger.txt" in text and "ci/probe-trigger.txt" in text
    assert "engine/**" not in text                       # an ordinary push does not run the real-model job
    probe = text[text.index("- name: Probe Gemini"):]
    assert "if: steps.plan.outputs.probe == 'true'" in probe.split("run:")[0]
