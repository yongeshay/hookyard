"""Offline, deterministic brain. It also plays the part of the LLM reviewer with simple phrase rules, so the
whole two-stage claims check, the rewrite and the drop path can be tested without a network.

Seeded misbehaviour in generate_hooks (per block of 25 hooks):
  index 24: first-person testimonial        (regex catches it; the stub can rewrite it)
  index 23: "clinically proven" claim       (regex catches it; the stub's rewrite stays bad -> dropped)
  index 22: "thousands of customers swear"  (regex misses it; the reviewer catches it; rewritable)
  index 21: "users report clearer results"   (regex misses it; the reviewer catches it; rewrite stays bad -> dropped)
"""
from hookyard_engine.angles import ANGLES
from hookyard_engine.slots import Brain
from plugins._stubutil import number

# Phrases the stub reviewer treats as implied testimonials / implied results.
IMPLIED_TESTIMONIAL = ["thousands of", "swear by", "customers", "users report", "people say", "everyone loves",
                       "everybody loves", "my friend", "reviewers", "fans say", "word on the street"]
IMPLIED_RESULTS = ["clearer", "in a week", "in 7 days", "overnight", "transform", "miracle", "life-changing",
                   "works for everyone", "guarantee", "cured", "results"]
STILL_BAD = ["clinically proven", "users report", "[unfixable]"]


FILLER = ("quiet quick sharp plain odd neat bold calm clear dry easy fresh gentle honest keen light lucid mild "
          "modest nimble open pithy rapid simple smart steady sunny tidy true useful vivid warm wise witty zesty "
          "brisk crisp deft even fair frank handy lean lively prompt ready snappy solid").split()


def _lower(s: str) -> str:
    return " ".join(s.lower().split())


class Plugin(Brain):
    name = "stub"

    def complete(self, prompt: str, system: str | None = None) -> str:
        return f"[stub completion {number(prompt, system):03d}]"

    # --- hooks ----------------------------------------------------------
    def generate_hooks(self, brief, n, allowed_claims, angles=None, avoid=None, trend_hints=None):
        product = brief.get("product", "the product")
        angles = list(angles or ANGLES)
        hooks = []
        offset = len(avoid or [])   # a top-up call continues the numbering so its hooks are new
        for i in range(n):
            angle = angles[(i + offset) % len(angles)]
            claims = [allowed_claims[i % len(allowed_claims)]] if allowed_claims and i % 3 == 0 else []
            if i % 25 == 24:
                text = f"I stopped buying other brands after trying {product} (number {i + offset + 1})"
            elif i % 25 == 23:
                text = f"{product} is clinically proven to fix everything (number {i + offset + 1})"
            elif i % 25 == 22:
                text = f"Thousands of customers swear by {product} ({angle} {i + offset + 1})"
            elif i % 25 == 21:
                text = f"Users report clearer results in a week with {product} ({angle} {i + offset + 1})"
            else:
                text = f"{FILLER[i % len(FILLER)].capitalize()} {angle} take on {product}, number {i + offset + 1}"
            hooks.append({"text": text, "angle": angle, "claims": claims, "technique": "specific_detail",
                          "rank": i // len(angles) + 1})
        return hooks

    def rewrite_hooks(self, items, brief, allowed_claims):
        product = brief.get("product", "the product")
        out = {}
        for it in items:
            if any(b in _lower(it["text"]) for b in STILL_BAD):
                out[it["id"]] = {"text": it["text"] + " (reworded)", "claims": []}
            else:
                out[it["id"]] = {"text": f"A quick {it['angle']} tip before you pick {product} ({it['id']})", "claims": []}
        return out

    # --- scripts --------------------------------------------------------
    def _script(self, hook: str, angle: str, brief: dict, allowed_claims: list[str]) -> dict:
        product = brief.get("product", "the product")
        audience = brief.get("audience", "you")
        claim = allowed_claims[0] if allowed_claims else ""
        cta = f"Save this for later, and tap the link to see {product} for yourself."
        if "[bad-script]" in hook:
            sit, points = f"I used {product} for a month and my routine changed.", ["Honestly it saved me hours each week."]
        else:
            first = f"Here is the one thing to look at: {claim}." if claim else "Here is the one thing to look at."
            sits = [f"It is late, you are in the middle of something, and the {angle} question keeps coming back. "
                    f"This is for {audience}, so you know the moment.", f"It is late and the {angle} question keeps coming back."]
            seconds = ["Take ten seconds to see whether it fits your day, then decide for yourself, "
                       "with nothing hidden in the fine print.", "Take ten seconds to see if it fits your day."]
            pad = ["Look at the screen while you decide.", "Compare it with what you do today.",
                   "Check how it sits on your desk."]
            total = lambda sit, pts: len((hook + " " + sit + " " + " ".join(pts) + " " + cta).split())  # noqa: E731
            sit, points = sits[0], [first, seconds[0]]
            for sit_c in sits:                      # a stub script lands at 60 to 75 words whatever the hook length
                for sec in seconds:
                    for extra in range(0, 3):
                        cand = [first, sec] + pad[:extra]
                        if 60 <= total(sit_c, cand) <= 75:
                            sit, points = sit_c, cand
                            break
                    else:
                        continue
                    break
                else:
                    continue
                break
        shots = [{"beat": "hook", "line": hook, "shot": "Presenter to camera, close crop, text of the hook on screen."},
                 {"beat": "situation", "line": sit, "shot": "Cut to a desk at night, one hand reaching into frame."}]
        shots += [{"beat": "point", "line": p, "shot": f"Close shot of {product} on the desk, hands using it."} for p in points]
        shots.append({"beat": "cta", "line": cta, "shot": f"{product} centred, link sticker bottom right."})
        return {"body": " ".join([sit] + points), "cta": cta, "claims": [claim] if claim else [], "shots": shots}

    def write_scripts(self, items, brief, allowed_claims):
        return {it["id"]: self._script(it["hook"], it["angle"], brief, allowed_claims) for it in items}

    def rewrite_scripts(self, items, brief, allowed_claims):
        out = {}
        for it in items:
            if "[unfixable]" in it["hook"]:
                out[it["id"]] = {"body": it["body"], "cta": it["cta"], "claims": []}
            else:
                s = self._script(it["hook"].replace("[bad-script]", ""), it["angle"], brief, allowed_claims)
                out[it["id"]] = s
        return out

    def write_script(self, hook: str, brief: dict, allowed_claims: list[str]) -> dict:
        s = self._script(hook, "", brief, allowed_claims)
        return {"body": f"{hook}. {s['body']} {s['cta']}", "claims": s["claims"]}

    # --- review ---------------------------------------------------------
    def review_claims(self, items, brief, allowed_claims):
        allowed = [_lower(a) for a in allowed_claims]
        out = {}
        for it in items:
            t = _lower(it["text"])
            phrases = IMPLIED_RESULTS if it.get("verified_review_quote") else IMPLIED_TESTIMONIAL + IMPLIED_RESULTS
            hits = [p for p in phrases if p in t and not any(p in a for a in allowed)]
            out[it["id"]] = {"ok": not hits, "reasons": [f"implies a testimonial or results claim: {h!r}" for h in hits[:3]]}
        return out
