"""One clock, UTC everywhere: the day/month logic must not depend on the process time zone, the database session time
zone, or the real date. Every test freezes the engine clock (hookyard_engine.clock) just before and just after UTC
midnight, with the process zone at UTC-05:00 and UTC+13:00 (and the Postgres session set to the same zone)."""
import json
from datetime import datetime, timedelta, timezone

import pytest

from hookyard_engine import budgets, clock, departments, queue  # noqa: F401
from hookyard_engine.brandkit import create_brand_kit
from hookyard_engine.config import load_settings
from hookyard_engine.db import create_profile
from hookyard_engine.platforms import scheduler
from hookyard_engine.registry import PluginSet
from hookyard_engine.trend_scan import scan_all
from hookyard_engine.worker import run_until_idle

ZONES = [pytest.param("Etc/GMT+5", id="utc-05:00"), pytest.param("Etc/GMT-13", id="utc+13:00")]
INSTANTS = [pytest.param("2026-12-10T23:59:30+00:00", id="23:59:30Z"), pytest.param("2026-12-11T00:00:30+00:00", id="00:00:30Z")]


@pytest.fixture(params=ZONES)
def tz(request, process_tz, conn):
    with process_tz(request.param):
        conn.execute(f"set time zone '{request.param}'")      # the database session follows the same non-UTC zone
        yield request.param


def brand(conn, slug="real"):
    pid = create_profile(conn, slug, "Real brand", ["Fits standard cup holders"])
    create_brand_kit(conn, pid, product_name="Trail Flask", audience="hikers", voice_notes="plain")
    return pid


def click(conn, pid):
    return queue.enqueue(conn, "pipeline.start_brief", {"profile_id": pid}, profile_id=pid,
                         idempotency_key=f"start_brief:{pid}:{clock.day_key()}")


def test_clock_is_aware_utc_whatever_the_process_zone(tz, frozen_clock):
    with frozen_clock("2026-12-10T23:59:30+00:00"):
        assert clock.now().utcoffset() == timedelta(0)
        assert clock.today().isoformat() == "2026-12-10" and clock.day_key() == "2026-12-10"
    assert clock.now().utcoffset() == timedelta(0)
    assert clock.parse("2026-12-10T23:59:30").tzinfo is not None            # naive input is read as UTC
    assert clock.parse("2026-12-10T23:59:30") == datetime(2026, 12, 10, 23, 59, 30, tzinfo=timezone.utc)


@pytest.mark.parametrize("start", INSTANTS)
def test_start_brief_runs_once_per_profile_per_utc_day(conn, tmp_path, tz, frozen_clock, start):
    pid = brand(conn)
    plugins = PluginSet(load_settings({"HOOKYARD_STORAGE_DIR": str(tmp_path)}))
    t0 = clock.parse(start)
    with frozen_clock(t0):
        day = clock.day_key()
        a, b = click(conn, pid), click(conn, pid)
        assert a == b
        run_until_idle(conn, plugins, types=["pipeline.start_brief", "trends.scan"])
        res = conn.execute("select result from jobs where id=%s", (a,)).fetchone()["result"]
        assert res["started"] is True and res["day"] == day == t0.date().isoformat()   # handler and key agree
    with frozen_clock(t0 + timedelta(seconds=10)):          # same UTC day only when it does not cross midnight
        same_day = clock.day_key() == day
        assert (click(conn, pid) == a) is same_day
    with frozen_clock(t0 + timedelta(days=1)):
        assert click(conn, pid) != a
        run_until_idle(conn, plugins, types=["pipeline.start_brief", "trends.scan"])
    assert conn.execute("select count(distinct payload->>'batch_key') n from jobs where type='trends.scan'").fetchone()["n"] == 2


@pytest.mark.parametrize("start", INSTANTS)
def test_trend_scan_once_per_utc_day(conn, tz, frozen_clock, start):
    pid = brand(conn)
    plugins = PluginSet(load_settings({}))
    t0 = clock.parse(start)
    with frozen_clock(t0):
        assert scan_all(conn, plugins)["added"] == 40
        again = scan_all(conn, plugins)
        assert again["added"] == 0 and again["skipped_existing"] == 40
    with frozen_clock(t0 + timedelta(seconds=10)):
        crossed = clock.day_key() != t0.date().isoformat()
        r = scan_all(conn, plugins)
        assert (r["added"], r["skipped_existing"]) == ((40, 0) if crossed else (0, 40))
    with frozen_clock(t0 + timedelta(days=1)):
        assert scan_all(conn, plugins)["added"] == 40            # a new day is a new scan
    assert conn.execute("select count(*) n from trends where profile_id=%s", (pid,)).fetchone()["n"] >= 80


def _ledger(conn, ts, usd, plugin="gemini"):
    conn.execute("insert into cost_ledger(ts, slot, plugin, amount_usd, note) values (%s,'brain',%s,%s,'t')", (ts, plugin, usd))


def test_monthly_budget_window_flips_at_utc_month_boundary(conn, tz, frozen_clock):
    _ledger(conn, datetime(2026, 11, 30, 23, 59, 50, tzinfo=timezone.utc), 100)             # November: never counts
    _ledger(conn, datetime(2026, 12, 31, 23, 59, 0, tzinfo=timezone.utc), 3)
    _ledger(conn, datetime(2026, 12, 31, 23, 59, 10, tzinfo=timezone.utc), 1, plugin="modal_presenter")
    _ledger(conn, datetime(2027, 1, 1, 0, 0, 10, tzinfo=timezone.utc), 5)
    _ledger(conn, datetime(2027, 1, 1, 0, 0, 20, tzinfo=timezone.utc), 2, plugin="modal_presenter")
    with frozen_clock("2026-12-31T23:59:30+00:00"):
        assert budgets.month_start() == datetime(2026, 12, 1, tzinfo=timezone.utc)
        assert budgets.next_month_start() == datetime(2027, 1, 1, tzinfo=timezone.utc)
        assert budgets.cash_spent_this_month(conn) == 3 + 5            # the window is [Dec 1, open end): both December and later rows
        assert budgets.modal_spent_this_month(conn) == 1 + 2
    with frozen_clock("2027-01-01T00:00:30+00:00"):
        assert budgets.month_start() == datetime(2027, 1, 1, tzinfo=timezone.utc)
        assert budgets.cash_spent_this_month(conn) == 5                 # the December rows no longer count
        assert budgets.modal_spent_this_month(conn) == 2
        until = budgets.mark_modal_exhausted(conn, "test")
        assert until == datetime(2027, 2, 1, tzinfo=timezone.utc)
        assert budgets.modal_exhausted_until(conn, env={}) == until


@pytest.mark.parametrize("start", INSTANTS)
def test_daily_post_limit_counts_utc_days_by_default_and_the_account_zone_when_set(tz, frozen_clock, start):
    t0 = clock.parse(start)
    cap = 2
    acct = {"id": 3, "timezone": "UTC", "organic_daily_cap": cap}
    with frozen_clock(t0):
        taken: list = []
        for _ in range(cap * 2 + 1):
            slot = scheduler.next_free_slot(taken, acct, "tiktok", clock.now())
            taken.append(slot)
        days = [s.date() for s in taken]                          # slots are UTC
        first_day = days[0]
        assert days.count(first_day) == cap and len(set(days)) == 3
        assert all(d >= t0.date() for d in days)
        assert first_day >= t0.date()
        # naive `now` is UTC, not the process zone
        assert scheduler.next_free_slot([], acct, "tiktok", t0.replace(tzinfo=None)) == scheduler.next_free_slot([], acct, "tiktok", t0)
        # an account in another zone counts its OWN local days (explicit, independent of the process zone)
        akl = {"id": 3, "timezone": "Pacific/Auckland", "organic_daily_cap": cap}
        local = [scheduler.next_free_slot([], akl, "tiktok", clock.now())]
        local.append(scheduler.next_free_slot(local, akl, "tiktok", clock.now()))
        local.append(scheduler.next_free_slot(local, akl, "tiktok", clock.now()))
        from zoneinfo import ZoneInfo
        ldays = [s.astimezone(ZoneInfo("Pacific/Auckland")).date() for s in local]
        assert ldays == sorted(ldays) and all(ldays.count(d) <= cap for d in ldays) and ldays[2] > ldays[0]
        assert ldays[0] >= t0.astimezone(ZoneInfo("Pacific/Auckland")).date()


def test_sandbox_off_since_without_offset_is_read_as_utc(conn, tz):
    from hookyard_engine import sandbox_state
    conn.execute("delete from settings where profile_id is null and key='sandbox_state'")
    conn.execute("insert into settings(profile_id, key, value) values (null, 'sandbox_state', %s::jsonb)",
                 (json.dumps({"on": False, "off_since": "2026-12-10T23:59:30"}),))
    st = sandbox_state.get(conn)
    assert st.off_since == datetime(2026, 12, 10, 23, 59, 30, tzinfo=timezone.utc)
