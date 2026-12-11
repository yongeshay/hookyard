"""Deterministic simulated ad stats, for running the whole loop with no ad account.

Every row it makes carries is_simulated = True. For one test (a group of variant keys) a few variants are true winners
(hold rate about 1.4x the field), a few are duds (about 0.65x), the rest sit near the field with a small spread. Stats are
cumulative over simulated hours and consistent: the 24 h numbers are the first 24 hourly draws of the 48 h numbers.
"""
from __future__ import annotations

import hashlib
import math
import random
from dataclasses import dataclass


@dataclass(frozen=True)
class SimConfig:
    seed: int = 1
    base_hold: float = 0.30          # 3-second plays per impression
    base_ctr: float = 0.012          # link clicks per impression
    cpm_usd: float = 9.0
    winner_share: float = 0.15       # 3 of 20
    dud_share: float = 0.15
    winner_lift: float = 1.40
    dud_lift: float = 0.65
    spread: float = 0.06             # relative spread of ordinary variants


def _h(*parts) -> int:
    return int(hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:12], 16)


def truth(keys: list, cfg: SimConfig = SimConfig(), group: str = "") -> dict:
    """{key: {"kind": winner|dud|average, "hold": true rate, "ctr": true ctr}} for one test."""
    ranked = sorted(keys, key=lambda k: _h(cfg.seed, group, "rank", k))
    # small tests (the M8 rehearsal makes 3 real variants): one true winner from 3 keys, one dud from 5
    n_win = max(1, round(cfg.winner_share * len(keys))) if len(keys) >= 3 else 0
    n_dud = max(1, round(cfg.dud_share * len(keys))) if len(keys) >= 5 else 0
    out = {}
    for i, k in enumerate(ranked):
        rng = random.Random(_h(cfg.seed, group, "rate", k))
        if i < n_win:
            kind, mult = "winner", cfg.winner_lift * (1 + 0.05 * rng.uniform(-1, 1))
        elif i >= len(ranked) - n_dud:
            kind, mult = "dud", cfg.dud_lift * (1 + 0.05 * rng.uniform(-1, 1))
        else:
            kind, mult = "average", 1 + cfg.spread * rng.uniform(-1, 1)
        out[k] = {"kind": kind, "hold": min(0.9, cfg.base_hold * mult), "ctr": cfg.base_ctr * mult}
    return out


def read(keys_budgets: dict, hours: float, cfg: SimConfig = SimConfig(), group: str = "") -> dict:
    """keys_budgets: {key: daily_budget_usd}. Returns {key: {impressions, views_3s, clicks, spend_usd, hold_3s, ctr,
    is_simulated: True, true_kind}} after `hours` whole simulated hours."""
    tr = truth(list(keys_budgets), cfg, group)
    out = {}
    for key, budget in keys_budgets.items():
        rng = random.Random(_h(cfg.seed, group, "draw", key))
        imps = views = clicks = 0
        spend = 0.0
        for _ in range(int(hours)):
            cpm = max(2.0, cfg.cpm_usd * (1 + 0.12 * rng.gauss(0, 1)))
            hour_budget = budget / 24.0 * max(0.0, 1 + 0.2 * rng.gauss(0, 1))
            n = int(hour_budget / cpm * 1000)
            spend += n * cpm / 1000
            v = _binom(rng, n, tr[key]["hold"])
            c = _binom(rng, n, tr[key]["ctr"])
            imps, views, clicks = imps + n, views + v, clicks + c
        out[key] = {"impressions": imps, "views_3s": views, "clicks": clicks, "spend_usd": round(spend, 2),
                    "hold_3s": round(views / imps, 4) if imps else None, "ctr": round(clicks / imps, 4) if imps else None,
                    "is_simulated": True, "true_kind": tr[key]["kind"]}
    return out


def _binom(rng: random.Random, n: int, p: float) -> int:
    """Normal approximation, clipped; exact enough at these sizes and fast."""
    if n <= 0:
        return 0
    return max(0, min(n, int(round(rng.gauss(n * p, math.sqrt(n * p * (1 - p)))))))
