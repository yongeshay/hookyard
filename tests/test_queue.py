import threading

import pytest

from hookyard_engine import queue
from hookyard_engine.db import connect


def test_enqueue_is_idempotent(conn):
    a = queue.enqueue(conn, "t", {"x": 1}, idempotency_key="k1")
    b = queue.enqueue(conn, "t", {"x": 2}, idempotency_key="k1")
    assert a == b
    assert conn.execute("select count(*) n from jobs").fetchone()["n"] == 1
    c = queue.enqueue(conn, "t")  # no key: always a new job
    d = queue.enqueue(conn, "t")
    assert len({a, c, d}) == 3


def test_claim_complete(conn):
    jid = queue.enqueue(conn, "t", {"x": 1})
    job = queue.claim(conn, "w1")
    assert job["id"] == jid and job["status"] == "running" and job["attempts"] == 1 and job["locked_by"] == "w1"
    assert queue.claim(conn, "w2") is None
    queue.complete(conn, jid, {"ok": True})
    row = conn.execute("select * from jobs where id=%s", (jid,)).fetchone()
    assert row["status"] == "done" and row["result"] == {"ok": True} and row["locked_at"] is None


def test_claim_filters_by_type_and_run_after(conn):
    queue.enqueue(conn, "a", run_after=None)
    conn.execute("insert into jobs(type, run_after) values ('later', now() + interval '1 hour')")
    assert queue.claim(conn, "w", ["b"]) is None
    assert queue.claim(conn, "w", ["later"]) is None
    assert queue.claim(conn, "w", ["a"])["type"] == "a"


def test_fail_retries_with_backoff_then_dies(conn):
    jid = queue.enqueue(conn, "t", max_attempts=2)
    queue.claim(conn, "w")
    assert queue.fail(conn, jid, "boom") == "queued"
    row = conn.execute("select *, run_after > now() as later from jobs where id=%s", (jid,)).fetchone()
    assert row["status"] == "queued" and row["later"] and row["last_error"] == "boom"
    assert queue.claim(conn, "w") is None  # backing off
    conn.execute("update jobs set run_after = now() where id=%s", (jid,))
    queue.claim(conn, "w")
    assert queue.fail(conn, jid, "boom again") == "dead"
    assert conn.execute("select status from jobs where id=%s", (jid,)).fetchone()["status"] == "dead"
    assert queue.fail(conn, jid, "x") is None  # not running any more


def test_resume_stale_locks(conn):
    fresh = queue.enqueue(conn, "t")
    stale = queue.enqueue(conn, "t")
    exhausted = queue.enqueue(conn, "t", max_attempts=1)
    for _ in range(3):
        queue.claim(conn, "w")
    conn.execute("update jobs set locked_at = now() - interval '1 hour' where id in (%s,%s)", (stale, exhausted))
    assert queue.resume_stale(conn, stale_after_s=300) == 2
    status = {r["id"]: r["status"] for r in conn.execute("select id, status from jobs")}
    assert status == {fresh: "running", stale: "queued", exhausted: "dead"}
    assert queue.claim(conn, "w2")["id"] == stale


def test_concurrent_claims_never_double_take(conn):
    url = conn.info.dsn  # same server; each worker gets its own connection
    import os
    schema = conn.execute("show search_path").fetchone()["search_path"]
    for i in range(20):
        queue.enqueue(conn, "t", {"i": i})
    taken, lock = [], threading.Lock()

    def work(n):
        c = connect(os.environ["DATABASE_URL"])
        c.execute(f"set search_path to {schema}")
        while (job := queue.claim(c, f"w{n}")) is not None:
            with lock:
                taken.append(job["id"])
        c.close()

    threads = [threading.Thread(target=work, args=(n,)) for n in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len(taken) == 20 and len(set(taken)) == 20
