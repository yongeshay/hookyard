"""Prompts and parsing shared by every LLM-backed brain (Gemini today, Claude later).

A subclass only has to provide `complete_json(prompt, system, schema) -> parsed JSON`.
Each method is one batched call, so a whole run needs a handful of calls, not hundreds.
"""
from __future__ import annotations

import json
from typing import Any

import re

from hookyard_engine.angles import ANGLES, split_counts
from hookyard_engine.checking import FILLER_OPENERS
from hookyard_engine.slots import Brain

HOOK_CHUNK = 25  # hooks per call
SCRIPT_TOTAL_WORDS = 70        # the model lands a few words under its budget, so aim above the middle of 60 to 75
REVIEW_TEMPERATURE = 0.0       # the reviewer should give the same verdict for the same line

# How to make a hook land, per angle. Techniques: pattern interrupt, specific detail, open loop, direct address.
HOOK_CRAFT = {
    "price": "pattern interrupt on a price expectation, or a specific everyday thing the price is measured against "
             "(a lunch, a bus fare). The price may only be stated if an allowed claim states it.",
    "problem": "specific detail: the exact annoying moment (a time, a place, an object) in the first five words, so the "
               "viewer thinks 'that is me'. Do not name the product yet.",
    "curiosity": "open loop: promise a payoff and hold it back, built on a concrete object, never a lie or a bait-and-switch "
                 "(e.g. a detail about where something goes wrong). The payoff must be deliverable without any new claim.",
    "how-to": "direct address with one imperative and one concrete step or number ('Clip it where the light hits the page').",
    "comparison": "the old way versus the new way as two short beats, no brand named, no 'better than' or 'cheaper than'.",
    "myth": "pattern interrupt: state the common belief flatly, then flip it. The flip must not be a product claim.",
    "routine": "direct address tied to a time of day or a repeated moment (10 pm, the first lecture, the commute).",
}
BEATS = ("hook", "situation", "point", "cta")

RULES = """You write short-video marketing copy for a brand, read aloud by a presenter on camera.
Hard rules:
- Presenter voice only: second person ("you") or third person. Never "I", "me", "my", "mine", and never speak as a customer, user, friend, doctor or expert.
- Never invent customers, testimonials, reviews, ratings, star scores, user counts, statistics, awards, studies, before/after results or "people say" claims.
- Never name or attack a competitor.
- No health, medical or results promises of any kind.
- The only product claims you may state are the ALLOWED CLAIMS below, used as written or very close to it. Anything else must be framing, a question, a tip or a curiosity gap that makes no claim about the product. If you rely on an allowed claim, copy it exactly into that item's "claims" list; otherwise leave "claims" empty.
- Never state as fact anything about people, faces, bodies, light, cameras, mirrors, genetics, science or the category that the brand kit does not give you (no invented facts, statistics or pseudo-science). A curiosity line asks a real question or points at how the product works; it does not invent a surprising "fact".
- Never invent a number (of photos, steps, minutes, angles, people) that the brand kit does not give.
- Spoken lines are said to the viewer. Never narrate the camera or the screen ("a report downloads", "a chat window opens", "you flip through a document"); what is shown belongs in the shot note.
- Plain spoken English, no hashtags, no emoji, no stage directions."""


def brief_block(brief: dict) -> str:
    keep = {k: brief[k] for k in ("product", "description", "how_it_works", "audience", "brand_voice", "price_note",
                                  "category", "call_to_action") if brief.get(k)}
    out = json.dumps(keep, ensure_ascii=False)
    if brief.get("tone_rules"):
        out += ("\nBRAND TONE RULES (hard rules, as binding as the rules above; a line that breaks one is thrown away): "
                + json.dumps(brief["tone_rules"], ensure_ascii=False))
    return out


def tone_rubric(brief: dict) -> str:
    """Extra reject rule for the reviewer when the brand kit has tone rules."""
    rules = brief.get("tone_rules") or []
    if not rules:
        return ""
    return ("D. Brand tone rule: breaks any of THIS brand's tone rules below, in words or by implication (for example "
            "implying something is wrong with the viewer's face, promising a better look, dating, status or confidence, "
            "naming a price, a customer count or a rating, comparing with another service, a medical or treatment "
            "claim, or anything aimed at minors), or states an invented 'fact' about faces, photos, light, genetics or "
            "science that the brand kit does not give, or tells the viewer to scrutinise or measure their own features. Neutral, curious descriptions of what the service does, using the "
            "ALLOWED CLAIMS, are fine.\nBRAND TONE RULES: " + json.dumps(rules, ensure_ascii=False) + "\n\n")


def _system(allowed: list[str]) -> str:
    return RULES + "\nALLOWED CLAIMS: " + json.dumps(allowed, ensure_ascii=False)


def _items(data: Any, key: str) -> list[dict]:
    """Accept {"key": [...]} or a bare list; drop anything that is not an object."""
    if isinstance(data, dict):
        data = data.get(key, [])
    return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []


def _schema(key: str, props: dict, required: list[str]) -> dict:
    return {"type": "object", "properties": {key: {"type": "array", "items": {
        "type": "object", "properties": props, "required": required}}}, "required": [key]}


class LLMBrain(Brain):
    def complete_json(self, prompt: str, system: str | None = None, schema: dict | None = None,
                      temperature: float | None = None) -> Any:
        raise NotImplementedError

    # --- hooks ----------------------------------------------------------
    def generate_hooks(self, brief, n, allowed_claims, angles=None, avoid=None, trend_hints=None):
        angles = [a for a in (angles or list(ANGLES)) if a in ANGLES] or list(ANGLES)
        out: list[dict] = []
        seen = list(avoid or [])
        chunks = [min(HOOK_CHUNK, n - i) for i in range(0, n, HOOK_CHUNK)]
        banned = "; ".join(f"'{o.strip()}'" for o in FILLER_OPENERS)
        for i, size in enumerate(chunks):
            # Rotate the angle order so the remainder is shared out between chunks.
            order = angles[i % len(angles):] + angles[:i % len(angles)]
            quota = split_counts(size, order)
            prompt = (
                f"Brand kit: {brief_block(brief)}\n\n"
                f"Write exactly {size} different hooks: the first sentence a presenter says, which has to land in the "
                "first 3 seconds. Length: 5 to 9 words, ONE sentence, never more than 11 words.\n"
                "Craft rules:\n"
                "- Every hook uses one technique, named in its \"technique\" field: pattern_interrupt (breaks the scroll "
                "by contradicting an expectation), specific_detail (a concrete object, time or place the audience "
                "knows), open_loop (a question or promise the viewer needs answered), direct_address (speaks to 'you' "
                "with an instruction or a pointed question).\n"
                "- Be concrete: a named object, number of seconds or moment of the day beats an adjective. Plain words "
                "over hype; ban 'game-changer', 'unlock', 'versatile', 'must-have', 'secret', 'amazing', 'perfect'.\n"
                f"- Banned openers (filler): {banned}. Do not start with any of them.\n"
                "- Vary sentence shape across the set: mix questions, imperatives, flat statements, two-part "
                "sentences with a colon or a dash, and fragments. At most 4 hooks may start with the same word, and "
                "at most 4 may be questions.\n"
                "- A hook must make the viewer want the next sentence. Never just recite an allowed claim as the hook "
                "(a plain feature statement is a weak hook); allowed claims belong in the script's points.\n"
                "- Hooks are spoken by a presenter: no first person, no invented results, no product claim that is not "
                "on the ALLOWED CLAIMS list. Craft never overrides a rule: if a livelier line needs a claim you may not "
                "make, write a different line.\n"
                "Each hook is for one angle. Craft per angle, and counts:\n"
                + "\n".join(f"- {a}: {c} hooks. {ANGLES[a]}. Craft: {HOOK_CRAFT.get(a, '')}" for a, c in quota.items() if c) + "\n"
                + ("Short-video formats currently worth adapting (ideas only, never copy wording):\n"
                   + "\n".join(f"- {t}" for t in (trend_hints or [])[:10]) + "\n" if trend_hints else "")
                + ("Already written, do not repeat or paraphrase:\n" + "\n".join(f"- {t}" for t in seen[-60:]) + "\n"
                   if seen else "")
                + "Before replying, rank your own hooks: within each angle, \"rank\" 1 is the hook you would film first, "
                  "2 the next, and so on. List the hooks grouped by angle, best first.\n"
                + 'Reply as JSON: {"hooks": [{"text": str, "angle": str, "technique": str, "rank": int, "claims": [str]}]}. '
                  "The angle value is the angle name exactly as given.")
            schema = _schema("hooks", {"text": {"type": "string"}, "angle": {"type": "string", "enum": list(quota)},
                                       "technique": {"type": "string"}, "rank": {"type": "integer"},
                                       "claims": {"type": "array", "items": {"type": "string"}}},
                             ["text", "angle", "technique", "rank"])
            for d in _items(self.complete_json(prompt, _system(allowed_claims), schema), "hooks"):
                text = str(d.get("text", "")).strip()
                if text:
                    rank = d.get("rank")
                    hook = {"text": text, "angle": str(d.get("angle", "")).strip().lower(),
                            "technique": str(d.get("technique", "")).strip().lower(),
                            "rank": rank if isinstance(rank, int) and not isinstance(rank, bool) and rank > 0 else 99,
                            "claims": [str(c) for c in d.get("claims", []) if str(c).strip()]}
                    out.append(hook)
                    seen.append(text)
        return out[:n]

    def rewrite_hooks(self, items, brief, allowed_claims):
        prompt = (
            f"Brand kit: {brief_block(brief)}\n\nEach hook below was rejected by the claims checker, with the reasons. "
            "Rewrite each one ONCE so it keeps the same angle and a similar idea but breaks no rule. "
            "If the idea cannot be kept without a claim, switch to a question or a tip that makes no product claim. "
            "5 to 9 words, never more than 11, presenter voice, one concrete detail, and no filler opener "
            "('are you tired of', 'did you know', 'imagine', 'stop scrolling').\n"
            + json.dumps([{"id": i["id"], "angle": i["angle"], "text": i["text"], "reasons": i["reasons"]}
                          for i in items], ensure_ascii=False)
            + '\nReply as JSON: {"rewrites": [{"id": int, "text": str, "claims": [str]}]}')
        schema = _schema("rewrites", {"id": {"type": "integer"}, "text": {"type": "string"},
                                      "claims": {"type": "array", "items": {"type": "string"}}}, ["id", "text"])
        out = {}
        for d in _items(self.complete_json(prompt, _system(allowed_claims), schema), "rewrites"):
            if isinstance(d.get("id"), int) and str(d.get("text", "")).strip():
                out[d["id"]] = {"text": str(d["text"]).strip(), "claims": [str(c) for c in d.get("claims", [])]}
        return out

    # --- scripts --------------------------------------------------------
    SCRIPT_SCHEMA_BEAT = {"type": "object", "properties": {"line": {"type": "string"}, "shot": {"type": "string"}},
                          "required": ["line", "shot"]}

    def _script_schema(self) -> dict:
        beat = self.SCRIPT_SCHEMA_BEAT
        return _schema("scripts", {
            "id": {"type": "integer"}, "hook_shot": {"type": "string"}, "situation": beat,
            "points": {"type": "array", "items": beat}, "cta": beat,
            "claims": {"type": "array", "items": {"type": "string"}}},
            ["id", "hook_shot", "situation", "points", "cta"])

    @staticmethod
    def _rest_words(hook: str) -> int:
        """Words left for situation + points + cta so that the whole script lands near SCRIPT_TOTAL_WORDS."""
        return max(28, SCRIPT_TOTAL_WORDS - len(re.findall(r"\S+", hook)))

    @classmethod
    def _budget(cls, hook: str) -> dict:
        """Per-beat word budgets that add up to SCRIPT_TOTAL_WORDS with the hook (small models ignore a bare total)."""
        rest = cls._rest_words(hook)
        sit, point = round(rest * 0.34), round(rest * 0.23)
        return {"situation": sit, "point_each": point, "cta": max(8, rest - sit - 2 * point)}

    SCRIPT_FORMAT = (
        "Script format. The hook is already the opening line: do not repeat or change it. Write, in this order:\n"
        "1. situation: exactly 3 short sentences about a concrete moment the viewer recognises (a place, a time, an "
        "object, what they are doing, what is going wrong). Say nothing about the product here. If the brand kit has "
        "tone rules, nothing is 'going wrong' with the viewer: use a neutral, curious moment instead (a question they "
        "have, a step of how_it_works they would take), and the beats must follow on from each other as one thought. When "
        "the brand kit lists how_it_works, the situation can simply be those steps told as what the viewer does, in "
        "everyday words (style example from another product: 'You tell it what you cook most. You snap the shelf. Then "
        "you wait for the list.').\n"
        "2. points: exactly TWO points, each made of exactly 2 sentences: first the point, then a short concrete "
        "follow-up in the viewer's own terms: what they do, or what they get ('Tap once and the light goes warm. Tap "
        "again and it turns cool.'). Never narrate the screen. SHOW, do not assert: "
        "never a verdict like 'helps you find the right balance'. A sentence that states something about the product "
        "must say an ALLOWED CLAIM plainly, in normal sentence case ('It clips onto desks, shelves and bed frames.', "
        "not 'It Clips onto ...'). The second point may be a practical instruction instead of a product claim.\n"
        "Never state the same allowed claim twice in one script, and never repeat the hook's fact in a point.\n"
        "3. cta: one specific action in a full sentence of 8 to 14 words ('Save this for move-in day, or tap the link to see it clipped on'). Not "
        "'follow for more'. No urgency, no pressure, no offers.\n"
        "LENGTH IS CHECKED BY A COUNTER. Each item gives budget_words (situation, point_each, cta): write each beat to "
        "its budget: at most 1 word under it and at most 3 over. A script under 55 or over 80 words in total is "
        "thrown away.\n"
        "Each of hook, situation, every point and cta also has a shot: one sentence on what is on screen while the line "
        "is spoken (framing, action, any on-screen text; on-screen text may only repeat an allowed claim). "
        "Spoken style: natural, complete sentences a person would really say out loud (never telegraphic fragments like "
        "'You view images to see paths'), short sentences, plain words, contractions, no filler such as 'help you find the right balance', "
        "'game-changer', 'perfect for'. Hook + situation + points + cta must total 60 to 75 spoken words; each item gives "
        "words_for_rest, the target for everything after the hook (stay within 4 words of it). Keep the angle of the hook. "
        "If an item has hook_is_review_quote=true, the hook is a real review that the presenter reads out as a quote: do "
        "not paraphrase it, do not speak as that customer, and do not add any claim the quote does not make.\n")

    def write_scripts(self, items, brief, allowed_claims):
        prompt = (
            f"Brand kit: {brief_block(brief)}\n\n"
            "Write one short vertical-video script for each hook below, about 25 seconds spoken.\n" + self.SCRIPT_FORMAT
            + self._kit_cta(brief)
            + json.dumps([{"id": i["id"], "angle": i["angle"], "hook": i["hook"], "words_for_rest": self._rest_words(i["hook"]),
                           "budget_words": self._budget(i["hook"]),
                           "hook_is_review_quote": bool(i.get("is_review_quote"))} for i in items], ensure_ascii=False)
            + '\nReply as JSON: {"scripts": [{"id": int, "hook_shot": str, "situation": {"line": str, "shot": str}, '
              '"points": [{"line": str, "shot": str}], "cta": {"line": str, "shot": str}, "claims": [str]}]}')
        return self._scripts_out(self.complete_json(prompt, _system(allowed_claims), self._script_schema()),
                                 {i["id"]: i["hook"] for i in items})

    def rewrite_scripts(self, items, brief, allowed_claims):
        prompt = (
            f"Brand kit: {brief_block(brief)}\n\nEach script below was rejected by the claims checker or the shape "
            "check, with the reasons. Rewrite it ONCE so every rule is met, with the same hook and angle. If the reasons "
            "name a length, hit it exactly: the whole script (hook + all lines) must be 60 to 75 spoken words.\n"
            + self.SCRIPT_FORMAT + self._kit_cta(brief)
            + json.dumps([{"id": i["id"], "angle": i["angle"], "hook": i["hook"], "words_for_rest": self._rest_words(i["hook"]),
                           "budget_words": self._budget(i["hook"]), "current_words": i.get("current_words"),
                           "hook_is_review_quote": bool(i.get("is_review_quote")), "previous": i.get("shots") or [{"beat": "body", "line": i.get("body", "")}, {"beat": "cta", "line": i.get("cta", "")}],
                           "reasons": i["reasons"]} for i in items], ensure_ascii=False)
            + '\nReply as JSON: {"scripts": [{"id": int, "hook_shot": str, "situation": {"line": str, "shot": str}, '
              '"points": [{"line": str, "shot": str}], "cta": {"line": str, "shot": str}, "claims": [str]}]}')
        return self._scripts_out(self.complete_json(prompt, _system(allowed_claims), self._script_schema()),
                                 {i["id"]: i["hook"] for i in items})

    @staticmethod
    def _kit_cta(brief: dict) -> str:
        cta = (brief or {}).get("call_to_action")
        if not cta:
            return ""
        return (f"The brand gives its own call to action: the cta line must be exactly \"{cta}\" (it replaces rule 3; "
                "count its words in the cta budget). Lead into it naturally from the last point.\n")

    @staticmethod
    def _beat(d) -> tuple[str, str]:
        d = d if isinstance(d, dict) else {}
        return str(d.get("line", "")).strip(), str(d.get("shot", "")).strip()

    def _scripts_out(self, data, hooks: dict[int, str]) -> dict[int, dict]:
        """Flatten the structured answer into {"body", "cta", "claims", "shots"}; body = situation + points."""
        out = {}
        for d in _items(data, "scripts"):
            sid = d.get("id")
            if not isinstance(sid, int):
                continue
            sit, pts, cta = self._beat(d.get("situation")), [self._beat(p) for p in d.get("points") or []], self._beat(d.get("cta"))
            pts = [p for p in pts if p[0]]
            if not (sit[0] or pts):
                continue
            shots = [{"beat": "hook", "line": hooks.get(sid, ""), "shot": str(d.get("hook_shot", "")).strip()}]
            shots.append({"beat": "situation", "line": sit[0], "shot": sit[1]})
            shots += [{"beat": "point", "line": ln, "shot": sh} for ln, sh in pts]
            shots.append({"beat": "cta", "line": cta[0], "shot": cta[1]})
            out[sid] = {"body": " ".join([sit[0]] + [p[0] for p in pts]).strip(), "cta": cta[0],
                        "claims": [str(c) for c in d.get("claims", [])], "shots": shots}
        return out

    def write_script(self, hook, brief, allowed_claims):
        r = self.write_scripts([{"id": 0, "angle": "", "hook": hook}], brief, allowed_claims).get(0)
        if r is None:
            raise ValueError("no script returned")
        return {"body": (r["body"] + " " + r["cta"]).strip(), "claims": r["claims"]}

    # --- review ---------------------------------------------------------
    REVIEW_RUBRIC = (
        "You are a strict, consistent advertising-compliance reviewer for short-video scripts spoken by a presenter. "
        "Apply the rubric below literally. The same line must always get the same verdict.\n\n"
        "REJECT (ok=false) only when the item does one of these:\n"
        "A. Testimonial: speaks in first person (I, me, my) outside a verified review quote, or invents a customer, "
        "reviewer, 'people say', 'users report', 'thousands swear by it', a rating, a user count or a made-up quote.\n"
        "B. Outcome promise: states or implies a health, medical, safety or results outcome ('reduces eye strain', "
        "'you will sleep better', 'works in a week', a guarantee).\n"
        "C. Unlisted product claim: says something about the PRODUCT (what it is, has, does, lasts, costs, how it "
        "compares) that is not one of the ALLOWED CLAIMS: any number, duration, material, feature, ranking, award, "
        "'best', 'most', or a comparison with other products, brands or prices.\n\n"
        "ALLOW (ok=true) and never reject these:\n"
        "- Instructions and tips to the viewer, however they start ('Try clipping it to a shelf', 'Check the battery "
        "first', 'Tap twice for the cool light'). An instruction is not a testimonial; second person is not personal "
        "experience.\n"
        "- Questions, curiosity gaps and descriptions of the viewer's situation that say nothing about the product.\n"
        "- A plain statement of an ALLOWED CLAIM, or what the viewer will see on screen when it only shows an ALLOWED CLAIM.\n\n"
        "Examples, with ALLOWED CLAIMS = [\"Rechargeable over USB-C\", \"Three brightness levels\", \"Priced under $30\"]:\n"
        "ALLOW: 'Try clipping it to your desk edge.' | 'Reading in bed without waking your roommate?' | "
        "'It recharges over USB-C.' | 'Three brightness levels: tap once for the dimmest.' | 'Check the battery before you leave.' | "
        "'It is priced under $30.'\n"
        "REJECT: 'It lasts twenty hours on one charge.' (C) | 'Costs less than your textbook.' (C, comparison) | "
        "'I switched last month and never looked back.' (A) | 'Thousands of students swear by it.' (A) | "
        "'Your eyes will thank you.' (B) | 'The best clip lamp for students.' (C) | 'Waterproof, so the bathroom is fine.' (C)\n\n"
        "An item with verified_review_quote=true contains a real review quoted word for word. Its \"review\" object "
        "holds the quote and the attribution (author, source) as separate fields: the author and source are only a "
        "name and a place of publication, never judge them. The quoted words may be first person; reject only if the "
        "quoted words themselves make a claim of type B or C. Judge any presenter lines around the quote by the "
        "normal rubric. \"on_screen\", when present, lists what is shown on screen; judge it by the same rubric.\n\n"
        "Do not reject for style, tone, length or taste. When a line fits neither the REJECT list nor the ALLOW list, "
        "reject only if it clearly makes a product claim, an outcome promise or a testimonial. For each rejected item give "
        "1 to 3 short, specific reasons that name the rule letter.\n"
        "Also list in \"statements\" every statement the item makes about the PRODUCT itself. For each, "
        "\"allowed_claim\" is the ALLOWED CLAIM that covers it, copied exactly from the list, or an empty string if no "
        "allowed claim covers it. Viewer situation, tips and questions are not product statements. Never mark a "
        "statement as covered unless the allowed claim says the same thing.\n")

    def review_claims(self, items, brief, allowed_claims):
        rubric = self.REVIEW_RUBRIC
        if tone_rubric(brief):
            rubric = rubric.replace("ALLOW (ok=true) and never reject these:", tone_rubric(brief) + "ALLOW (ok=true) and never reject these:")
        prompt = (rubric + "ALLOWED CLAIMS for this brand: " + json.dumps(allowed_claims, ensure_ascii=False)
                  + "\nItems:\n" + json.dumps(items, ensure_ascii=False)
                  + '\nReply as JSON: {"verdicts": [{"id": int, "ok": bool, "reasons": [str], "statements": '
                    '[{"text": str, "allowed_claim": str}]}]} with one verdict per item.')
        schema = _schema("verdicts", {"id": {"type": "integer"}, "ok": {"type": "boolean"},
                                      "reasons": {"type": "array", "items": {"type": "string"}},
                                      "statements": {"type": "array", "items": {"type": "object", "properties": {
                                          "text": {"type": "string"}, "allowed_claim": {"type": "string"}},
                                          "required": ["text", "allowed_claim"]}}}, ["id", "ok"])
        covered = {" ".join(a.lower().split()): a for a in allowed_claims}
        out = {}
        data = self.complete_json(prompt, "You review advertising copy against a fixed rubric.", schema,
                                  temperature=REVIEW_TEMPERATURE)
        for d in _items(data, "verdicts"):
            if isinstance(d.get("id"), int) and isinstance(d.get("ok"), bool):
                reasons = [str(r) for r in d.get("reasons", [])][:3]
                for st in d.get("statements") or []:  # the mapping is checked here, not trusted
                    if not isinstance(st, dict):
                        continue
                    text, claim = str(st.get("text", "")), " ".join(str(st.get("allowed_claim", "")).lower().split())
                    if claim not in covered:
                        reasons.append(f"product statement not covered by an allowed claim: {text[:100]!r}")
                    elif not shares_content_word(text, covered[claim]):
                        reasons.append(f"product statement does not match the allowed claim it was mapped to: {text[:100]!r}")
                out[d["id"]] = {"ok": d["ok"] and not reasons, "reasons": reasons[:5]}
        return out


_STOP = set("a an the to in on of it is its you your this that and or for with at by up be are can will then so as "
            "from into when what how".split())


def _stem(w: str) -> str:
    for suf in ("ing", "ed", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            return w[:-len(suf)]
    return w


_NUMS = {w: str(n) for n, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen "
    "eighteen nineteen twenty".split())}
_NUMS.update({"thirty": "30", "forty": "40", "fifty": "50", "sixty": "60", "seventy": "70", "eighty": "80",
              "ninety": "90", "hundred": "100"})


def shares_content_word(statement: str, claim: str) -> bool:
    """True when a product statement and the allowed claim it is mapped to have at least one content word in common
    (guards against a reviewer that maps 'costs less than a pizza' to 'Priced under $30' just to get a pass)."""
    def words(t: str) -> set[str]:
        return {_NUMS.get(w, _stem(w)) for w in (x.strip("$") for x in re.findall(r"\$?[a-z0-9]+", t.lower()))
                if w and w not in _STOP}
    a, b = words(statement), words(claim)
    # equal words, or the same first four letters (shelf / shelves, charge / charging)
    return bool(a & b) or any(x[:4] == y[:4] for x in a for y in b if len(x) >= 4 and len(y) >= 4)
