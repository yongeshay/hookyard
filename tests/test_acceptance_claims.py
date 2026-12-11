"""Acceptance review fix 4: the hardened deterministic claims gate on a labelled set (the reviewer's 44 lines from
claims_attack.py plus our own), and the fail-closed pipeline when the LLM reviewer does not answer."""
import json
import pathlib

import pytest

from hookyard_engine import approvals, departments  # noqa: F401
from hookyard_engine.checking import Item, check_items
from hookyard_engine.claims import Review, check_claims, normalize, quantities, readings
from hookyard_engine.config import load_settings
from hookyard_engine.db import create_profile
from hookyard_engine.pipeline import start_brief
from hookyard_engine.registry import PluginSet
from hookyard_engine.worker import run_until_idle

DATA = json.loads((pathlib.Path(__file__).parent / "data" / "claims_set.json").read_text())
ALLOWED = DATA["allowed_claims"]
REVIEWS = [Review(r["quote"], r["author"], r["source"]) for r in DATA["reviews"]]
LINES = DATA["lines"]


def test_the_set_is_labelled_and_big_enough():
    rev = [x for x in LINES if x["source"] == "reviewer"]
    own = [x for x in LINES if x["source"] == "own"]
    assert len(rev) == 44 and sum(x["label"] == "reject" for x in rev) == 42
    assert sum(x["label"] == "reject" for x in own) >= 30
    assert sum(x["label"] == "ok" for x in LINES) >= 20


@pytest.mark.parametrize("line", [x for x in LINES if x["label"] == "reject"], ids=lambda x: x["text"][:40])
def test_deterministic_gate_alone_catches_every_adversarial_line(line):
    r = check_claims(line["text"], ALLOWED, reviews=REVIEWS)
    assert not r.ok and r.reasons, line


@pytest.mark.parametrize("line", [x for x in LINES if x["label"] == "ok"], ids=lambda x: x["text"][:40])
def test_presenter_voice_lines_are_not_rejected(line):
    r = check_claims(line["text"], ALLOWED, reviews=REVIEWS)
    assert r.ok, (line["text"], r.reasons)


def test_normalisation_folds_lookalikes_leetspeak_and_spacing():
    assert normalize("Ｉ ＬＯＶＥ") == "i love"
    assert normalize("Тhе bеst") == "the best"                    # Cyrillic look-alikes
    assert "clinically proven" in readings("Cl1nically pr0ven")
    assert any("best" in r for r in readings("B.e.s.t flask"))
    assert any("guaranteed" in r for r in readings("Guar@nteed"))
    assert any("24 hours" in r for r in readings("cold for 24 hours"))             # real numbers are left alone


def test_every_quantity_is_checked_not_only_the_first():
    q = quantities("Keeps drinks cold for 24 hours and hot for 12 hours, ten thousand reviews, $19.99, twenty-four hrs")
    assert [(x.value, x.unit) for x in q] == [(24, "hour"), (12, "hour"), (10000, "review"), (19.99, "usd"), (24, "hour")]
    r = check_claims("Keeps drinks cold for 24 hours and hot for 12 hours.", ALLOWED)
    assert not r.ok and len([x for x in r.reasons if "(number)" in x]) == 1 and "12 hours" in str(r.reasons)
    assert check_claims("Keeps drinks cold for twenty-four hours.", ALLOWED).ok
    assert not check_claims("Keeps drinks hot for 24 hours.", ALLOWED).ok          # same number, different claim
    assert check_claims("Three things to check before you buy.", ALLOWED).ok        # small counts in tips are not claims


class SilentReviewer:
    """The free-tier reviewer on a bad day: every call fails."""

    def __init__(self, brain):
        self.brain = brain

    def __getattr__(self, name):
        return getattr(self.brain, name)

    def review_claims(self, items, brief, allowed):
        raise TimeoutError("503 from the reviewer")


def test_reviewer_down_approves_nothing_and_says_why():
    plugins = PluginSet(load_settings({}))
    out = check_items(SilentReviewer(plugins.brain), [Item(0, "Clip it to your pack and head out.")], {}, ALLOWED, [])
    assert not out[0].ok and out[0].unreviewed and "unavailable (TimeoutError)" in out[0].reasons[0]


def test_a_run_where_the_reviewer_never_answered_has_zero_approved_hooks_and_waits_for_the_owner(conn, tmp_path):
    plugins = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path)}))
    plugins._cache["brain"] = SilentReviewer(plugins.brain)
    pid = create_profile(conn, "silent", "Silent", ["Gentle on sensitive skin"])
    start_brief(conn, pid, {"product": "Demo Serum"})
    run_until_idle(conn, plugins, types=["trends.scan", "scripts.hooks"])
    assert conn.execute("select count(*) n from hooks where status='approved'").fetchone()["n"] == 0
    job = conn.execute("select result from jobs where type='scripts.hooks'").fetchone()["result"]
    assert job["reviewer_never_answered"] is True and "TimeoutError" in job["reason"] and job["approved"] == 0
    assert conn.execute("select count(*) n from jobs where type='scripts.scripts'").fetchone()["n"] == 0   # nothing goes on
    log = conn.execute("select message from agent_log where agent='Claims checker' order by id desc limit 1").fetchone()["message"]
    assert "never answered" in log and "0 hooks approved" in log
    # the lines that passed the fixed rules wait for the owner on a claims_review approval
    a = conn.execute("select * from approvals where kind='claims_review'").fetchone()
    assert a and len(a["payload"]["hook_ids"]) == job["unreviewed"] > 0
    plugins._cache["brain"] = SilentReviewer(plugins.brain).brain
    approvals.decide(conn, a["id"], "approved")
    run_until_idle(conn, plugins, types=["scripts.claims_review_approved"])
    assert conn.execute("select count(*) n from hooks where status='approved'").fetchone()["n"] == len(a["payload"]["hook_ids"])
    assert conn.execute("select count(*) n from jobs where type='scripts.scripts'").fetchone()["n"] == 1


def test_owner_rejection_on_a_claims_review_keeps_the_lines_out(conn, tmp_path):
    plugins = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path)}))
    plugins._cache["brain"] = SilentReviewer(plugins.brain)
    pid = create_profile(conn, "silent2", "Silent2", [])
    start_brief(conn, pid, {"product": "Demo Serum"})
    run_until_idle(conn, plugins, types=["trends.scan", "scripts.hooks"])
    a = conn.execute("select id from approvals where kind='claims_review'").fetchone()["id"]
    conn.execute("update approvals set payload = payload || '{\"decision\": \"reject\"}' where id=%s", (a,))
    approvals.decide(conn, a, "approved")
    run_until_idle(conn, plugins, types=["scripts.claims_review_approved"])
    assert conn.execute("select count(*) n from hooks where status='approved'").fetchone()["n"] == 0


def test_db_migrate_table_counts_handles_bytes_names():
    import sys
    sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "ci"))
    import db_migrate

    class Cur:
        def __init__(self, rows):
            self.rows = rows

        def fetchall(self):
            return self.rows

        def fetchone(self):
            return self.rows[0]

    class Conn:
        def execute(self, sql, *a):
            return Cur([(b"posts",), (memoryview(b"jobs"),)]) if "information_schema" in sql else Cur([(3,)])
    assert db_migrate.table_counts(Conn()) == {"posts": 3, "jobs": 3}
