"""Run trends then scripts on the real brain for a fictional demo brand and write two small JSON files.

Usage: python ci/pipeline_smoke.py <smoke.json> <sample.json>
       python ci/pipeline_smoke.py --trends-only <trends.json>     (trend scan into a throwaway demo profile; no LLM call)
       python ci/pipeline_smoke.py --trends-live <trends.json>     (the DAILY scan: every real profile on the live database)
Env: DATABASE_URL (migrations already applied), GEMINI_API_KEY. Uses HOOKYARD_BRAIN=gemini and HOOKYARD_TRENDS=auto.
The smoke file holds counts and error class names only (plus the reviewer-consistency numbers). The sample file holds
generated demo marketing copy for a made-up brand, so it is safe to publish.
"""
import json
import os
import pathlib
import sys
import time
from datetime import datetime, timezone

os.environ.setdefault("HOOKYARD_BRAIN", "gemini")
os.environ.setdefault("HOOKYARD_TRENDS", "auto")
sys.path[:0] = ["engine", "."]

from hookyard_engine import departments  # noqa: E402,F401
from hookyard_engine.angles import ALL_ANGLES  # noqa: E402
from hookyard_engine.brandkit import create_brand_kit, load_brief  # noqa: E402
from hookyard_engine.db import connect, create_profile  # noqa: E402
from hookyard_engine.pipeline import start_brief  # noqa: E402
from hookyard_engine.registry import PluginSet  # noqa: E402
from hookyard_engine.worker import run_once  # noqa: E402

# A made-up brand. No health claims. The two reviews are labelled fixtures, not real customers.
DEMO = {
    "slug": "fernwick-demo", "name": "Fernwick Lamp Co (DEMO, fictional)",
    "allowed_claims": ["Rechargeable over USB-C", "Clips onto desks, shelves and bed frames", "Three brightness levels",
                       "Warm and cool light modes", "Folds flat to fit in a bag", "Priced under $30"],
    "kit": dict(
        product_name="Fernwick Clip Lamp", category="clip-on reading lamps",
        description="A small rechargeable clip-on lamp for desks, shelves and bed frames.",
        audience="students and night-time readers who share a room",
        voice_notes="Friendly, plain and a little dry. Short sentences. No hype.", price_note="under $30",
        # The label is honest and stays in the stored data and on screen; it is not given to the LLM reviewer.
        reviews=[
            {"quote": "Clips onto my bed frame and folds flat in my bag.", "author": "Sample Reviewer A",
             "source": "Example Shop", "label": "demo fixture, not a real review"},
            {"quote": "I charge it over USB-C and it clips onto my desk.", "author": "Sample Reviewer B",
             "source": "Example Shop", "label": "demo fixture, not a real review"}],
    ),
}
TYPES = ["trends.scan", "scripts.hooks", "scripts.scripts"]


LINES_FILE = pathlib.Path(__file__).with_name("reviewer_lines.json")


def score_reviewer(lines: list[dict], runs: list[dict[int, bool | None]]) -> dict:
    """Agreement between repeated runs of the same lines, and accuracy against the labels (ok -> True, reject -> False).
    A line with no verdict counts as a disagreement and as wrong."""
    first, second = runs[0], runs[1]
    agree = [x for x in lines if first.get(x["id"]) is not None and first.get(x["id"]) == second.get(x["id"])]
    right = sum(1 for r in runs for x in lines if r.get(x["id"]) is not None and r[x["id"]] == (x["label"] == "ok"))
    false_reject = sorted({x["id"] for r in runs for x in lines if x["label"] == "ok" and r.get(x["id"]) is False})
    false_pass = sorted({x["id"] for r in runs for x in lines if x["label"] == "reject" and r.get(x["id"]) is True})
    return {"lines": len(lines), "runs": len(runs), "agreement": round(len(agree) / len(lines), 3),
            "accuracy": round(right / (len(lines) * len(runs)), 3),
            "disagreed_ids": sorted(x["id"] for x in lines if x not in agree),
            "false_reject_ids": false_reject, "false_pass_ids": false_pass}


def reviewer_consistency(brain, data: dict) -> tuple[dict, list[dict]]:
    """Run the same 10 labelled lines twice through the real reviewer (two LLM calls). Returns (numbers, details)."""
    lines = [x for x in data["lines"] if x.get("smoke")]
    items = [{"id": x["id"], "kind": "hook", "text": x["text"], "verified_review_quote": False} for x in lines]
    runs, verdicts = [], []
    for _ in range(2):
        v = brain.review_claims(items, data["brief"], data["allowed_claims"])
        runs.append({i: (v[i]["ok"] if i in v else None) for i in (x["id"] for x in lines)})
        verdicts.append(v)
    details = [{"id": x["id"], "text": x["text"], "label": x["label"], "runs": [r.get(x["id"]) for r in runs],
                "reasons": (verdicts[0].get(x["id"]) or {}).get("reasons", [])} for x in lines]
    return score_reviewer(lines, runs), details


def q(conn, sql, *a):
    return conn.execute(sql, a).fetchall()


def trends_live(path: str) -> None:
    """The daily trend scan on the LIVE database (DATABASE_URL secret): new trend rows for every real profile with a
    brand kit (hookyard_engine/trend_scan.py). No LLM call, no pipeline start. Counts and class names only."""
    from hookyard_engine.trend_scan import scan_all
    os.environ["HOOKYARD_BRAIN"] = "stub"
    out = {"ok": False, "ts": datetime.now(timezone.utc).isoformat(), "commit": os.environ.get("GITHUB_SHA", ""),
           "trends_plugin": os.environ["HOOKYARD_TRENDS"], "database": "live", "error_classes": []}
    if not os.environ.get("DATABASE_URL"):
        out.update(ok=True, skipped="no DATABASE_URL secret")
    else:
        try:
            res = scan_all(connect(), PluginSet(), include_demo=os.environ.get("HOOKYARD_TRENDS_INCLUDE_DEMO") == "1")
            out.update(res, ok=True)
        except Exception as exc:  # noqa: BLE001
            out["error_classes"].append(type(exc).__name__)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2, sort_keys=True)
    print(json.dumps(out, sort_keys=True))


def trends_only(path: str) -> None:
    """The daily trend scan: one profile, trends.scan only, seed library unless live keys exist. No LLM call."""
    os.environ["HOOKYARD_BRAIN"] = "stub"
    out = {"ok": False, "ts": datetime.now(timezone.utc).isoformat(), "commit": os.environ.get("GITHUB_SHA", ""),
           "trends_plugin": os.environ["HOOKYARD_TRENDS"], "error_classes": []}
    try:
        conn = connect()
        plugins = PluginSet()
        pid = create_profile(conn, DEMO["slug"], DEMO["name"], DEMO["allowed_claims"], is_demo=True)
        create_brand_kit(conn, pid, is_demo=True, **DEMO["kit"])
        start_brief(conn, pid, load_brief(conn, pid))
        while run_once(conn, plugins, types=["trends.scan"]):
            pass
        out["trends"] = q(conn, "select count(*) n from trends")[0]["n"]
        out["by_source"] = {r["source"]: r["n"] for r in q(conn, "select source, count(*) n from trends group by 1")}
        out["trend_source_status"] = plugins.trends.status()
        out["ok"] = out["trends"] > 0
    except Exception as exc:  # noqa: BLE001
        out["error_classes"].append(type(exc).__name__)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2, sort_keys=True)
    print(json.dumps(out, sort_keys=True))


def main(smoke_path: str, sample_path: str) -> None:
    t0 = time.time()
    out = {"ok": False, "commit": os.environ.get("GITHUB_SHA", ""), "ts": datetime.now(timezone.utc).isoformat(),
           "brain": os.environ["HOOKYARD_BRAIN"], "trends_plugin": os.environ["HOOKYARD_TRENDS"],
           "counts": {}, "error_classes": [], "is_demo": True}
    sample = {"is_demo": True, "note": "Generated demo marketing copy for a fictional brand. Not a real product."}
    plugins = None
    try:
        conn = connect()
        plugins = PluginSet()
        pid = create_profile(conn, DEMO["slug"], DEMO["name"], DEMO["allowed_claims"], is_demo=True)
        create_brand_kit(conn, pid, is_demo=True, **DEMO["kit"])
        start_brief(conn, pid, load_brief(conn, pid))
        for _round in range(3):  # a failed job is retried (twice at most) after a pause; its work was rolled back
            while run_once(conn, plugins, types=TYPES):
                pass
            if not q(conn, "select 1 from jobs where status='queued' and type = any(%s)", TYPES):
                break
            for r in q(conn, "select last_error from jobs where last_error is not null"):
                out["error_classes"].append(r["last_error"].split(":")[0])
            conn.execute("update jobs set run_after = now() where status='queued'")
            time.sleep(60)
        jobs = {r["type"]: r["status"] for r in q(conn, "select type, status from jobs")}
        out["jobs"] = jobs
        for r in q(conn, "select type, last_error from jobs where last_error is not null"):
            out["error_classes"].append(r["last_error"].split(":")[0])
        c = {}
        c["trends"] = q(conn, "select count(*) n from trends")[0]["n"]
        c["trends_by_source"] = {r["source"]: r["n"] for r in q(conn, "select source, count(*) n from trends group by 1")}
        g = "source='generated'"
        for name, where in (("hooks_generated", g), ("hooks_approved", g + " and status='approved'"),
                            ("hooks_rejected", g + " and status='rejected'"),
                            ("hooks_rewrite_attempted", g + " and rewrite_attempted"),
                            ("hooks_rewritten", g + " and rewritten"),
                            ("quote_hooks", "source='review_quote'")):
            c[name] = q(conn, f"select count(*) n from hooks where {where}")[0]["n"]
        c["hooks_topped_up"] = q(conn, "select count(*) n from hooks where stages->'writer'->>'top_up'='true'")[0]["n"]
        c["angles_covered"] = q(conn, f"select count(distinct angle) n from hooks where {g}")[0]["n"]
        for name, where in (("scripts", "true"), ("scripts_approved", "status='approved'"),
                            ("scripts_rejected", "status='rejected'"), ("scripts_rewritten", "rewritten")):
            c[name] = q(conn, f"select count(*) n from scripts where {where}")[0]["n"]
        w = [r["word_count"] for r in q(conn, "select word_count from scripts where word_count > 0")]
        c["scripts_words_avg"] = round(sum(w) / len(w), 1) if w else 0
        c["scripts_words_min"], c["scripts_words_max"] = (min(w), max(w)) if w else (0, 0)
        c["scripts_approved_words_avg"] = (lambda x: round(sum(x) / len(x), 1) if x else 0)(
            [r["word_count"] for r in q(conn, "select word_count from scripts where status='approved'")])
        c["scripts_with_shots"] = q(conn, "select count(*) n from scripts where status='approved' and jsonb_array_length(shots) >= 4")[0]["n"]
        c["review_quote_script_approved"] = q(conn, "select count(*) n from scripts where angle='review' and status='approved'")[0]["n"]
        out["counts"] = c
        for table in ("hooks", "scripts"):  # which stage rejected things, as counts of reason prefixes
            kinds: dict[str, int] = {}
            for r in q(conn, f"select reject_reasons from {table} where status='rejected'"):
                for reason in r["reject_reasons"]:
                    k = reason.split(": ")[0 if not reason.startswith(("first attempt", "rewrite")) else 1]
                    kinds[k] = kinds.get(k, 0) + 1
            out[f"{table}_reject_reason_stages"] = kinds
        out["trend_source_status"] = plugins.trends.status()
        sample.update(build_sample(conn))
        try:  # two calls on the real reviewer: same 10 labelled lines twice
            data = json.loads(LINES_FILE.read_text())
            out["reviewer_consistency"], details = reviewer_consistency(plugins.brain, data)
            sample["reviewer_check"] = details
            short = 2 - len(sample.get("rejected_hooks", []))
            if short > 0:  # fewer than 2 generated hooks were rejected: show what the reviewer itself rejected, labelled
                sample.setdefault("rejected_hooks", []).extend(
                    {"angle": None, "text": d["text"], "source": "reviewer_check_line", "reasons": d["reasons"] or ["rejected by reviewer"]}
                    for d in details if d["runs"][0] is False)
                sample["rejected_hooks"] = sample["rejected_hooks"][:2]
        except Exception as exc:  # noqa: BLE001
            out["error_classes"].append("reviewer_check_" + type(exc).__name__)
        rc = out.get("reviewer_consistency") or {}
        out["quality"] = {"words_avg_in_60_75": 60 <= c["scripts_words_avg"] <= 75, "scripts_approved_6_of_8": c["scripts_approved"] >= 6,
                          "review_script_approved": c["review_quote_script_approved"] >= 1,
                          "reviewer_agreement_reported": "agreement" in rc,
                          "sample_has_8_approved_hooks": len(sample.get("approved_hooks", [])) == 8}
        out["ok"] = (all(jobs.get(t) == "done" for t in TYPES) and c["hooks_generated"] >= 45
                     and c["hooks_approved"] >= 25 and all(out["quality"].values()))
    except Exception as exc:  # noqa: BLE001
        out["error_classes"].append(type(exc).__name__)
    finally:
        b = getattr(plugins, "_cache", {}).get("brain") if plugins else None
        if b is not None:
            out.update(llm_calls=getattr(b, "calls", 0), llm_retries=getattr(b, "retries", 0),
                       llm_http_errors=getattr(b, "errors", {}), model=b.settings.gemini_model,
                       json_style=getattr(b, "working_style", None),
                       models_used=sorted(getattr(b, "models_used", [])))
        out["error_classes"] = sorted(set(out["error_classes"]))
        out["elapsed_s"] = round(time.time() - t0, 1)
    for path, data in ((smoke_path, out), (sample_path, sample)):
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=2, ensure_ascii=False, sort_keys=True)
    print(json.dumps({k: out.get(k) for k in ("ok", "counts", "llm_calls", "error_classes", "jobs")}, sort_keys=True))


def _rank(h) -> tuple:
    w = (h["stages"] or {}).get("writer") or {}
    return (w.get("rank") if isinstance(w.get("rank"), int) else 99, h["id"])


def build_sample(conn) -> dict:
    approved = q(conn, "select * from hooks where status='approved' order by id")
    best = {}
    for h in sorted(approved, key=_rank):   # the writer's best approved hook per angle
        best.setdefault(h["angle"], h)
    picks = [best[a] for a in ALL_ANGLES if a in best]
    rejected = q(conn, "select * from hooks where status='rejected' order by id")[:2]
    hook = lambda h: {"angle": h["angle"], "text": h["text"], "source": h["source"], "claims": h["claims"],  # noqa: E731
                      "writer": (h["stages"] or {}).get("writer"), "rewritten": h["rewritten"],
                      "original_text": h["original_text"], "stages": h["stages"]}
    saved = [{"angle": h["angle"], "first_attempt": h["original_text"], "first_attempt_reasons":
              (h["stages"].get("first_attempt", {}).get("llm") or h["stages"].get("first_attempt", {}).get("regex") or {}).get("reasons"),
              "after_rewrite": h["text"]} for h in approved if h["rewritten"]][:2]
    script = lambda r: {"angle": r["angle"], "hook": r["hook_text"], "body": r["body_text"], "cta": r["cta_text"],  # noqa: E731
                        "full_text": r["body"], "first_3_seconds": r["body"][:r["first_3s_end"]], "words": r["word_count"],
                        "est_seconds": float(r["est_seconds"]), "shots": r["shots"], "claims": r["claims"],
                        "rewritten": r["rewritten"], "stages": r["stages"]}
    ok = q(conn, "select * from scripts where status='approved' order by id")
    chosen = [r for r in ok if r["angle"] == "review"][:1] + [r for r in ok if r["angle"] == "problem"][:1]
    chosen += [r for r in ok if r not in chosen][:2 - len(chosen)]
    rejected_scripts = q(conn, "select * from scripts where status='rejected' order by id")[:2]
    return {
        "approved_hooks": [hook(h) for h in picks],
        "rejected_hooks": [{**hook(h), "reasons": h["reject_reasons"], "rewrite_attempt": h["rewrite_attempt"]} for h in rejected],
        "scripts": [script(r) for r in chosen[:2]],
        "rewrite_saved_hooks": saved,
        "rejected_scripts": [{"angle": r["angle"], "hook": r["hook_text"], "body": r["body_text"], "cta": r["cta_text"],
                              "words": r["word_count"], "reasons": r["reject_reasons"]} for r in rejected_scripts],
    }


if __name__ == "__main__":
    if sys.argv[1] == "--trends-only":
        trends_only(sys.argv[2])
    elif sys.argv[1] == "--trends-live":
        trends_live(sys.argv[2])
    else:
        main(sys.argv[1], sys.argv[2])
