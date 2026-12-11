"""Winner statistics for hook tests. Pure Python (no numpy), deterministic for a given seed.

Metric: 3-second hold rate = 3-second video plays / impressions, per variant. Each variant is a Beta-Binomial arm with a
uniform Beta(1,1) prior, so its posterior is Beta(1 + views, 1 + impressions - views).

Why this and not a plain z-test: with 20 variants a "p < 0.05 against the average" rule produces about one false winner
per test by luck. A posterior probability against a margin is simple to read ("97.5% sure this hook beats the field by
at least 10%"), needs no tables, and behaves sensibly at small counts.

Rule, per variant i, with the baseline b = pooled hold rate of all the OTHER variants (its own posterior sampled too):
  * not enough evidence: impressions_i < MIN_IMPRESSIONS, or fewer than MIN_HOURS since the test started, or fewer than
    MIN_ARMS variants have data -> state `testing`, never a winner and never paused (this is what keeps noise from
    deciding anything);
  * `winner`  if P(p_i > b * (1 + LIFT)) >= WIN_PROB;
  * `paused`  if P(p_i < b * (1 - LIFT)) >= PAUSE_PROB;
  * otherwise `testing`.
Defaults: MIN_IMPRESSIONS 1000 (standard error of a 30% rate is about 1.4 points there), MIN_HOURS 24 (so every hour of
the day has been served at least once; delivery varies by time of day), LIFT 10%, WIN_PROB = PAUSE_PROB = 0.975. The
lift margin means a variant must be better by a size that matters, not only different; 0.975 with 20 variants keeps the
expected number of false winners well under one per test (checked by a null simulation in the tests).
CTR is stored and shown but does not decide: the hook only changes the first 3 seconds, and clicks come later in the
video and from the same call to action in every variant, so they are far noisier as a signal for the hook.
"""
from __future__ import annotations

import random
from dataclasses import dataclass

MIN_IMPRESSIONS = 1000
MIN_HOURS = 24.0
MIN_ARMS = 3
LIFT = 0.10
WIN_PROB = 0.975
PAUSE_PROB = 0.975
DRAWS = 4000


@dataclass
class Verdict:
    key: object
    state: str                  # winner | testing | paused
    rate: float                 # observed hold rate
    ci_low: float
    ci_high: float              # 95% credible interval of the hold rate
    baseline: float             # pooled rate of the other variants
    p_better: float             # P(p_i > baseline * (1 + LIFT))
    p_worse: float              # P(p_i < baseline * (1 - LIFT))
    impressions: int
    reason: str


def _pct(sorted_vals: list[float], q: float) -> float:
    return sorted_vals[min(len(sorted_vals) - 1, max(0, int(q * len(sorted_vals))))]


def evaluate(arms: dict, hours: float, *, seed: int = 1, min_impressions: int = MIN_IMPRESSIONS,
             min_hours: float = MIN_HOURS, min_arms: int = MIN_ARMS, lift: float = LIFT, win_prob: float = WIN_PROB,
             pause_prob: float = PAUSE_PROB, draws: int = DRAWS) -> dict:
    """arms: {key: (views_3s, impressions)} -> {key: Verdict}."""
    rng = random.Random(seed)
    total_v = sum(v for v, _ in arms.values())
    total_n = sum(n for _, n in arms.values())
    with_data = sum(1 for _, n in arms.values() if n > 0)
    out = {}
    for key in sorted(arms, key=str):
        v, n = arms[key]
        v = max(0, min(v, n))
        ov, on = total_v - v, total_n - arms[key][1]
        rate = v / n if n else 0.0
        base_rate = ov / on if on else 0.0
        if n == 0 or on == 0:
            out[key] = Verdict(key, "testing", rate, 0.0, 1.0, base_rate, 0.0, 0.0, n, "no data yet")
            continue
        a, b = 1 + v, 1 + n - v
        ba, bb = 1 + ov, 1 + on - ov
        better = worse = 0
        samples = []
        for _ in range(draws):
            p = rng.betavariate(a, b)
            base = rng.betavariate(ba, bb)
            samples.append(p)
            better += p > base * (1 + lift)
            worse += p < base * (1 - lift)
        samples.sort()
        pb, pw = better / draws, worse / draws
        lo, hi = _pct(samples, 0.025), _pct(samples, 0.975)
        if n < min_impressions:
            state, why = "testing", f"{n} impressions, needs {min_impressions}"
        elif hours < min_hours:
            state, why = "testing", f"{hours:.0f} h run, needs {min_hours:.0f} h"
        elif with_data < min_arms:
            state, why = "testing", "too few variants with data"
        elif pb >= win_prob:
            state, why = "winner", f"P(better than field by {lift:.0%}) = {pb:.3f}"
        elif pw >= pause_prob:
            state, why = "paused", f"P(worse than field by {lift:.0%}) = {pw:.3f}"
        else:
            state, why = "testing", f"not clear: P(better) {pb:.2f}, P(worse) {pw:.2f}"
        out[key] = Verdict(key, state, rate, lo, hi, base_rate, pb, pw, n, why)
    return out
