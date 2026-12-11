"""Money limits that are checked BEFORE anything that can cost money runs.

Two limits, both read from the database ledger (`cost_ledger`) for the current calendar month (UTC):

1. Cash cap, `HOOKYARD_COST_CAP_USD` (default 0): every live action that can spend real money counts its MAXIMUM
   possible spend against it before it is allowed, and books that maximum on the ledger (slot `ads`, `reserved` in
   the note) so later checks see it. Covered: a Meta ad test (sum of daily budgets x test hours) and a budget increase
   (extra daily budget x remaining days of the test, at least one day). With the cap at 0 nothing that spends money
   can run, whatever the sandbox switch and the approvals say.

2. Modal credit budget, `HOOKYARD_MODAL_MONTHLY_USD` (default `HOOKYARD_MODAL_FREE_CREDIT_USD`, the measured free
   credit of $5 a month): checked before every Modal call. Modal's own meter ran about 3x our estimates in M8
   (`HOOKYARD_MODAL_METER_FACTOR`, default 3.0), so both the month's ledger and the new estimate are multiplied by that
   factor before the comparison. Spending above the free credit would be cash, so the Modal budget can never exceed
   free credit + the cash cap. When Modal itself answers "spend limit reached", `mark_modal_exhausted` parks all
   Modal work until the first day of next month (global setting `modal_budget`).
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from typing import Mapping

import psycopg
from psycopg.types.json import Jsonb

from . import clock
from .safety import CostCapExceeded

MODAL_PLUGINS = ("modal_presenter", "dev_mix", "modal_kokoro", "modal_volume")
DEFAULT_MODAL_FREE_CREDIT_USD = 5.0     # Modal Starter plan without a card, measured 2026-12 (M8 notes)
DEFAULT_MODAL_METER_FACTOR = 3.0        # Modal's meter vs our ledger in M8: at least ~3x
MODAL_KEY = "modal_budget"
WAITING_FOR_GPU = "waiting_for_gpu_budget"


class ModalBudgetExhausted(CostCapExceeded):
    """The Modal call would pass this month's Modal credit budget (or Modal said the spend limit is reached)."""


def _f(env: Mapping[str, str], name: str, default: float) -> float:
    try:
        v = float(env.get(name) or default)
    except ValueError:
        return 0.0                  # unparseable: fail closed
    return v if v > 0 else 0.0


def month_start(now: datetime | None = None) -> datetime:
    return clock.to_utc(now or clock.now()).replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def next_month_start(now: datetime | None = None) -> datetime:
    m = month_start(now)
    return m.replace(year=m.year + 1, month=1) if m.month == 12 else m.replace(month=m.month + 1)


# ---- cash -----------------------------------------------------------------------------------------------------------
def cash_spent_this_month(conn: psycopg.Connection, now: datetime | None = None) -> float:
    """Cash committed this month: every ledger row except Modal credit rows."""
    row = conn.execute("select coalesce(sum(amount_usd), 0)::float as s from cost_ledger where ts >= %s "
                       "and not (plugin = any(%s))", (month_start(now), list(MODAL_PLUGINS))).fetchone()
    return float(row["s"])


def require_cash(conn: psycopg.Connection, cap_usd: float, max_usd: float, what: str, now: datetime | None = None) -> float:
    """Refuse unless this month's committed cash + `max_usd` fits under the cap. Returns the month's total so far."""
    if max_usd < 0:
        raise ValueError("max_usd must be >= 0")
    if cap_usd <= 0:
        raise CostCapExceeded(f"{what}: can spend up to ${max_usd:.2f} and HOOKYARD_COST_CAP_USD is 0")
    spent = cash_spent_this_month(conn, now)
    if spent + max_usd > cap_usd + 1e-9:
        raise CostCapExceeded(f"{what}: ${spent:.2f} committed this month + up to ${max_usd:.2f} would pass the "
                              f"${cap_usd:.2f} cap")
    return spent


def book_cash(conn: psycopg.Connection, profile_id: int | None, slot: str, plugin: str, max_usd: float, note: str,
              is_demo: bool = False) -> None:
    """Book the maximum possible spend of a live action (over-counts, never under-counts)."""
    conn.execute("insert into cost_ledger(profile_id, slot, plugin, amount_usd, note, is_demo) values (%s,%s,%s,%s,%s,%s)",
                 (profile_id, slot, plugin, round(max_usd, 2), f"reserved maximum: {note}"[:500], is_demo))


# ---- Modal ----------------------------------------------------------------------------------------------------------
def modal_budget_usd(cost_cap_usd: float, env: Mapping[str, str] | None = None) -> float:
    env = os.environ if env is None else env
    free = _f(env, "HOOKYARD_MODAL_FREE_CREDIT_USD", DEFAULT_MODAL_FREE_CREDIT_USD)
    monthly = _f(env, "HOOKYARD_MODAL_MONTHLY_USD", free)
    return round(min(monthly, free + max(cost_cap_usd, 0.0)), 6)


def meter_factor(env: Mapping[str, str] | None = None) -> float:
    env = os.environ if env is None else env
    return max(1.0, _f(env, "HOOKYARD_MODAL_METER_FACTOR", DEFAULT_MODAL_METER_FACTOR))


def modal_spent_this_month(conn: psycopg.Connection, now: datetime | None = None) -> float:
    row = conn.execute("select coalesce(sum(amount_usd), 0)::float as s from cost_ledger where ts >= %s "
                       "and plugin = any(%s)", (month_start(now), list(MODAL_PLUGINS))).fetchone()
    return float(row["s"])


def _paused_env(env: Mapping[str, str] | None) -> datetime | None:
    """HOOKYARD_MODAL_PAUSED_UNTIL=YYYY-MM-DD: no Modal call before that day (set by the owner or a workflow, e.g.
    while Modal's own billing-cycle limit is reached). Unparseable = paused (fail closed)."""
    env = os.environ if env is None else env
    raw = (env.get("HOOKYARD_MODAL_PAUSED_UNTIL") or "").strip()
    if not raw:
        return None
    try:
        d = datetime.fromisoformat(raw)
    except ValueError:
        return datetime.max.replace(tzinfo=timezone.utc)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def modal_exhausted_until(conn: psycopg.Connection, now: datetime | None = None,
                          env: Mapping[str, str] | None = None) -> datetime | None:
    now = clock.to_utc(now or clock.now())
    row = conn.execute("select value from settings where profile_id is null and key=%s", (MODAL_KEY,)).fetchone()
    raw = ((row or {}).get("value") or {}).get("exhausted_until")
    dates = [d for d in (clock.parse(raw) if raw else None, _paused_env(env)) if d is not None and d > now]
    return max(dates) if dates else None


def mark_modal_exhausted(conn: psycopg.Connection, reason: str, now: datetime | None = None) -> datetime:
    until = next_month_start(now)
    conn.execute("insert into settings(profile_id, key, value) values (null, %s, %s) "
                 "on conflict (key) where profile_id is null do update set value = excluded.value, updated_at = now()",
                 (MODAL_KEY, Jsonb({"exhausted_until": until.isoformat(), "reason": reason[:200],
                                    "at": clock.to_utc(now or clock.now()).isoformat()})))
    return until


def modal_status(conn: psycopg.Connection, cost_cap_usd: float, env: Mapping[str, str] | None = None,
                 now: datetime | None = None) -> dict:
    budget, factor = modal_budget_usd(cost_cap_usd, env), meter_factor(env)
    spent = modal_spent_this_month(conn, now)
    until = modal_exhausted_until(conn, now, env)
    left = max(budget - spent * factor, 0.0) / factor
    return {"budget_usd": budget, "ledger_usd": round(spent, 4), "meter_factor": factor,
            "left_ledger_usd": round(left, 4) if until is None else 0.0,
            "exhausted_until": until.isoformat() if until else None}


def check_modal(conn: psycopg.Connection | None, cost_cap_usd: float, estimate_usd: float, what: str,
                env: Mapping[str, str] | None = None, now: datetime | None = None) -> None:
    """Raise ModalBudgetExhausted unless (month ledger + estimate) x meter factor fits the Modal budget."""
    if conn is None:
        raise ModalBudgetExhausted(f"{what}: no database ledger to check the Modal budget against")
    until = modal_exhausted_until(conn, now, env)
    if until is not None:
        raise ModalBudgetExhausted(f"{what}: Modal is paused (spend limit reached or paused by setting) until "
                                   f"{until.date() if until.year < 9999 else 'further notice'}")
    budget, factor = modal_budget_usd(cost_cap_usd, env), meter_factor(env)
    spent = modal_spent_this_month(conn, now)
    if budget <= 0 or (spent + max(estimate_usd, 0.0)) * factor > budget + 1e-9:
        raise ModalBudgetExhausted(
            f"{what}: Modal ledger ${spent:.2f} + estimate ${estimate_usd:.2f}, x{factor:g} for Modal's meter, would pass "
            f"this month's Modal budget ${budget:.2f}")


def is_modal_spend_limit_error(exc: BaseException) -> bool:
    text = f"{type(exc).__name__} {exc}".lower()
    return "spend limit" in text or "billing cycle" in text
