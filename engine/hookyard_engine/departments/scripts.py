"""Scripts and Hooks: 1 brand brief -> 50 hooks across named angles -> one short script per angle group.

Every hook and script goes through the two-stage claims check (regex, then an LLM review) with one rewrite
attempt; a failure after that is dropped and its reasons are kept. A real, attributed review from the brand
kit is added as a quote hook, word for word, never rewritten.
"""
import re
from dataclasses import replace

from psycopg.types.json import Jsonb

from ..agents import handler
from ..angles import ALL_ANGLES, ANGLES, REVIEW_ANGLE, angles_for
from ..checking import Item, check_items, check_with_one_rewrite, filler_opener
from ..claims import Review, check_claims, parse_reviews, quote_hook_text

HOOK_CHUNK = 25                 # one generation call returns at most this many hooks
SPOKEN_WORDS_PER_SECOND = 2.6   # a presenter at a relaxed pace
SCRIPT_WORDS = (55, 80)         # accepted spoken words for hook + body + cta; the writer aims for 60 to 75 (about 25 s)
SCRIPT_AIM = 70
MAX_HOOK_WORDS = 13             # the writer is asked for 5 to 9; beyond this a hook is dropped
MAX_QUOTE_HOOKS = 3
BEATS_REQUIRED = ("hook", "situation", "point", "cta")
GENERIC_CTAS = ("follow for more", "check the details", "learn more", "check it out", "link in bio", "click here",
                "see more", "check out the link")
MIN_CTA_WORDS = 8


def _words(text: str) -> list[re.Match]:
    return list(re.finditer(r"\S+", text))


def first_3s_end(text: str) -> int:
    """Character offset where about 3 spoken seconds end (the first-3-seconds mark)."""
    ws = _words(text)
    n = round(3 * SPOKEN_WORDS_PER_SECOND)
    return len(text) if len(ws) <= n else ws[n - 1].end()


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", text.lower()).strip()


def _similar(a: str, b: str) -> bool:
    wa, wb = set(_norm(a).split()), set(_norm(b).split())
    return bool(wa and wb) and len(wa & wb) / len(wa | wb) >= 0.85


def _angle(raw: str) -> str | None:
    a = raw.strip().lower().replace(" ", "-").replace("_", "-")
    if a in ANGLES:
        return a
    return next((k for k in ANGLES if a.startswith(k) or k.startswith(a) and len(a) >= 4), None)


def _copies_claim(text: str, allowed: list[str]) -> bool:
    """A hook that is just an allowed claim read out is a feature label, not a hook."""
    t = set(_norm(text).split())
    return any(a and (c := set(_norm(a).split())) and len(t & c) / len(t | c) >= 0.7 for a in allowed)


def clean_hooks(raw: list[dict], existing: list[str] = (), allowed: list[str] = ()) -> tuple[list[dict], dict]:
    """Keep hooks with a known angle, distinct text, no filler opener and a sane length.
    Returns (kept, {"duplicates", "bad_angle", "filler_opener", "too_long"} counts)."""
    kept, seen = [], list(existing)
    stats = {"duplicates": 0, "bad_angle": 0, "filler_opener": 0, "too_long": 0, "claim_copy": 0}
    for h in raw:
        angle, text = _angle(str(h.get("angle", ""))), str(h.get("text", "")).strip()
        if not text or angle is None:
            stats["bad_angle"] += 1
        elif filler_opener(text):
            stats["filler_opener"] += 1
        elif len(_words(text)) > MAX_HOOK_WORDS:
            stats["too_long"] += 1
        elif _copies_claim(text, allowed):
            stats["claim_copy"] += 1
        elif any(_similar(text, s) for s in seen):
            stats["duplicates"] += 1
        else:
            kept.append({**h, "text": text, "angle": angle})
            seen.append(text)
    return kept, stats


def _trend_hints(ctx) -> list[str]:
    rows = ctx.conn.execute(
        "select title, data from trends where profile_id=%s and kind in ('format','hook') order by id desc limit 12",
        (ctx.profile_id,)).fetchall()
    return [r["title"] + (f": {r['data']['structure']}" if (r["data"] or {}).get("structure") else "") for r in rows]


def _quote_json(r: Review) -> dict:
    return {"quote": r.quote, "author": r.author, "source": r.source, "url": r.url, "label": r.label}


def _clean_quote_hook(q: dict) -> str:
    """The quote hook as spoken and as the reviewer sees it: no demo label (the label stays on screen and in storage)."""
    return quote_hook_text(Review(q["quote"], q["author"], q["source"]), with_label=False)


def _review_view(r: Review) -> dict:
    return {"quote": r.quote, "author": r.author, "source": r.source}


def _store_hooks(ctx, batch_key, final, originals, quotes, meta) -> dict:
    counts = dict(approved=0, rejected=0, rewrite_attempted=0, rewritten=0, unreviewed_ids=[], duplicates_after_rewrite=0)
    # one approved hook per distinct text: two rewrites can land on the same words (seen in M8: "This lamp is priced
    # under $30." twice). Deduplicated here, at the source, so no later stage films or posts the same hook twice.
    taken = [r["text"] for r in ctx.conn.execute(
        "select text from hooks where profile_id=%s and batch_key=%s and status='approved'", (ctx.profile_id, batch_key))]
    for key, (it, outcome, first_o) in final.items():
        orig = originals[key]
        if outcome.ok and any(_norm(it.text) == _norm(t) or _similar(it.text, t) for t in taken):
            outcome = replace(outcome, ok=False, reasons=[f"duplicate: the same words as an approved hook ({it.text[:60]!r})"])
            counts["duplicates_after_rewrite"] += 1
        elif outcome.ok:
            taken.append(it.text)
        attempted = first_o is not None
        stages = dict(outcome.stages)
        if attempted:
            stages["first_attempt"] = first_o.stages
        if meta.get(key):
            stages["writer"] = meta[key]   # the writer's own rank and technique (rank 1 = its best for the angle)
        r = quotes.get(key)
        if outcome.unreviewed:
            stages["unreviewed"] = True    # passed the deterministic gate; no reviewer verdict: waits for the owner
        hid = ctx.insert("hooks", batch_key=batch_key, text=it.text if (outcome.ok or outcome.unreviewed) else orig.text, angle=orig.angle,
                   claims=it.claims, status="approved" if outcome.ok else "rejected",
                   reject_reasons=[] if outcome.ok else outcome.reasons,
                   source="review_quote" if r else "generated", rewrite_attempted=attempted,
                   rewritten=attempted and outcome.ok, original_text=orig.text if attempted else None,
                   rewrite_attempt=it.text if attempted and not outcome.ok else None, stages=stages,
                   quote=_quote_json(r) if r else None)
        if outcome.unreviewed:
            counts["unreviewed_ids"].append(hid)
        counts["approved" if outcome.ok else "rejected"] += 1
        counts["rewrite_attempted"] += attempted
        counts["rewritten"] += attempted and outcome.ok
    return counts


@handler("scripts.hooks", "scripts")
def write_hooks(ctx, payload):
    brief, batch_key, n = payload["brief"], payload["batch_key"], payload.get("n_hooks", 50)
    brain, allowed = ctx.plugins.brain, ctx.allowed_claims
    reviews, review_problems = parse_reviews(brief.get("reviews"))
    hints = _trend_hints(ctx)

    hooks, stats = clean_hooks(brain.generate_hooks(brief, n, allowed, angles=angles_for(brief), trend_hints=hints), allowed=allowed)
    hooks = hooks[:n]
    ctx.log("Hook writer", f"{len(hooks)} hooks written across {len({h['angle'] for h in hooks})} angles")

    items = [Item(i, h["text"], "hook", h["angle"], list(h.get("claims", []))) for i, h in enumerate(hooks)]
    meta = {i: {"rank": h.get("rank"), "technique": h.get("technique")} for i, h in enumerate(hooks)}
    quotes = {}
    for r in reviews[:MAX_QUOTE_HOOKS]:
        k = len(items)
        quotes[k] = r
        # shown with its honest label; the reviewer gets the quoted words and the attribution as separate fields
        items.append(Item(k, quote_hook_text(r), "hook", REVIEW_ANGLE, [], verified_quote=True, rewritable=False,
                          review_text=quote_hook_text(r, with_label=False), review=_review_view(r)))

    def rewrite(failed):
        res = brain.rewrite_hooks([{"id": it.key, "angle": it.angle, "text": it.text, "reasons": o.reasons}
                                   for it, o in failed], brief, allowed)
        return {it.key: replace(it, text=res[it.key]["text"], claims=list(res[it.key].get("claims", [])))
                for it, _ in failed if it.key in res}

    first, final = check_with_one_rewrite(brain, items, brief, allowed, reviews, rewrite)
    originals = {it.key: it for it in items}
    counts = _store_hooks(ctx, batch_key, final, originals, quotes, meta)
    approved_generated = sum(1 for k, (_, o, _) in final.items() if o.ok and k not in quotes)
    llm = [o.stages["llm"] for _, o, _ in final.values() if o.stages.get("llm")]
    never_answered = bool(llm) and all(st.get("answered") is False for st in llm)

    topped_up = 0
    if approved_generated < n and not never_answered:  # ONE extra generation call (and one review call), no loop
        need = n - approved_generated
        known = [h["text"] for h in hooks]
        more, s2 = clean_hooks(brain.generate_hooks(brief, min(HOOK_CHUNK, need + max(4, round(need * 0.6))), allowed,
                                                    angles=angles_for(brief), avoid=known, trend_hints=hints), known, allowed)
        base = len(items)
        extra = [Item(base + i, h["text"], "hook", h["angle"], list(h.get("claims", []))) for i, h in enumerate(more)]
        outcomes = check_items(brain, extra, brief, allowed, reviews) if extra else {}
        final2 = {it.key: (it, outcomes[it.key], None) for it in extra}
        c2 = _store_hooks(ctx, batch_key, final2, {it.key: it for it in extra}, {},
                          {base + i: {"rank": h.get("rank"), "technique": h.get("technique"), "top_up": True}
                           for i, h in enumerate(more)})
        counts = {k: counts[k] + c2[k] for k in counts}   # (the unreviewed id lists are joined too)
        stats = {k: stats[k] + s2[k] for k in stats}
        topped_up = len(more)
        hooks += more
    unreviewed = counts.pop("unreviewed_ids")
    review_id = _ask_owner_to_review(ctx, batch_key, unreviewed, payload) if unreviewed else None
    if never_answered:
        why = next((r for st in llm for r in st.get("reasons", [])), "no verdict")
        ctx.log("Claims checker", f"the claims reviewer never answered ({why}): 0 hooks approved; "
                                  f"{len(unreviewed)} lines that passed the fixed rules wait for your review", "waiting_for_you")
        return {"generated": len(hooks), "quote_hooks": len(quotes), "topped_up": 0, **counts, **stats,
                "reviews_unusable": review_problems, "reviewer_never_answered": True, "reason": why,
                "claims_review_approval_id": review_id, "unreviewed": len(unreviewed)}
    ctx.log("Claims checker", f"hooks: {counts['approved']} approved, {counts['rejected']} dropped, "
                              f"{counts['rewritten']} saved by rewrite"
                              + (f"; top-up of {topped_up}" if topped_up else "")
                              + (f"; {len(review_problems)} reviews unusable" if review_problems else ""))
    ctx.next_job("scripts.scripts", {k: payload[k] for k in ("brief", "batch_key") if k in payload}
                 | {"base_videos": payload.get("base_videos", 1), "variants": payload.get("variants", 20)}
                 | ({"max_scripts": payload["max_scripts"]} if payload.get("max_scripts") else {}), batch_key)
    return {"generated": len(hooks), "quote_hooks": len(quotes), "topped_up": topped_up, **counts, **stats,
            "reviews_unusable": review_problems, "unreviewed": len(unreviewed), "claims_review_approval_id": review_id}


def _ask_owner_to_review(ctx, batch_key: str, hook_ids: list[int], payload: dict) -> int:
    """Lines that passed the fixed rules but got no reviewer verdict are not approved. The owner sees them on a
    `claims_review` approval; approving it (scripts.claims_review_approved) approves exactly those lines."""
    rows = ctx.conn.execute("select id, text from hooks where id = any(%s) order by id", (hook_ids,)).fetchall()
    return ctx.insert("approvals", kind="claims_review", payload={
        "batch_key": batch_key, "hook_ids": [r["id"] for r in rows], "lines": [r["text"] for r in rows],
        "reason": "the claims reviewer gave no verdict for these lines; they passed the fixed rules",
        "summary": f"{len(rows)} hook lines need your claims check before they can be used",
        "next": {k: payload[k] for k in ("brief", "base_videos", "variants", "max_scripts") if k in payload}})


@handler("scripts.claims_review_approved", "scripts")
def claims_review_approved(ctx, payload):
    """The owner checked the lines on a claims_review approval. Approved (and payload.decision not a rejection):
    exactly those hooks become approved and the batch goes on to scripts. Anything else: they stay rejected."""
    a = ctx.conn.execute("select * from approvals where id=%s and kind='claims_review'", (payload["approval_id"],)).fetchone()
    if a is None or a["state"] != "approved":
        return {"applied": 0, "reason": "not approved"}
    p = a["payload"] or {}
    if str(p.get("decision", "approve")).lower() in ("reject", "rejected", "not_yet", "no", "drop"):
        ctx.log("Claims checker", f"{len(p.get('hook_ids', []))} lines kept out after your review")
        return {"applied": 0, "decision": p.get("decision")}
    n = ctx.conn.execute(
        "update hooks set status='approved', reject_reasons='[]'::jsonb, stages = stages || %s "
        "where id = any(%s) and profile_id=%s and status='rejected' and (stages->>'unreviewed')::boolean",
        (Jsonb({"owner_reviewed": True, "claims_review_approval_id": a["id"]}), p.get("hook_ids", []), ctx.profile_id)).rowcount
    ctx.log("Claims checker", f"{n} lines approved by you after your claims check")
    nxt = p.get("next") or {}
    if n and nxt.get("brief"):
        ctx.next_job("scripts.scripts", {"brief": nxt["brief"], "batch_key": p["batch_key"],
                                         "base_videos": nxt.get("base_videos", 1), "variants": nxt.get("variants", 20),
                                         **({"max_scripts": nxt["max_scripts"]} if nxt.get("max_scripts") else {})},
                     f"{p['batch_key']}:review{a['id']}")
    return {"applied": n}


def _shape_problems(item: Item, allowed: list[str] | None = None, reviews: list[Review] | None = None,
                    banned: list[str] | None = None) -> list[str]:
    """Length (55 to 80 words, else one rewrite, then reject), structure and shot notes, and the claims regex on shots."""
    n = len(_words(item.text))
    problems = []
    if not item.extra.get("body", "").strip() or not item.extra.get("cta", "").strip():
        problems.append("script needs both a body and a call to action")
    if not SCRIPT_WORDS[0] <= n <= SCRIPT_WORDS[1]:
        problems.append(f"length is {n} spoken words (about {n / SPOKEN_WORDS_PER_SECOND:.0f} s); it must be "
                        f"{SCRIPT_WORDS[0]} to {SCRIPT_WORDS[1]} words, aim for 60 to 75: "
                        f"{'add' if n < SCRIPT_WORDS[0] else 'cut'} about {abs(SCRIPT_AIM - n)} words")
    cta = item.extra.get("cta", "").strip()
    if cta and not item.extra.get("kit_cta") and (len(_words(cta)) < MIN_CTA_WORDS or any(g in cta.lower() for g in GENERIC_CTAS)):
        problems.append("call to action is generic or too short: say what to do and what the viewer will see or get "
                        f"({MIN_CTA_WORDS} to 14 words, for example 'Tap the link to see it clipped onto your bed frame')")
    shots = item.extra.get("shots") or []
    beats = [x.get("beat") for x in shots]
    if not shots:
        problems.append("script needs shot notes (what is on screen) for every beat")
    else:
        for need in BEATS_REQUIRED:
            if need not in beats:
                problems.append(f"shot notes are missing the {need} beat")
        for x in shots:
            if len(_words(str(x.get("shot", "")))) < 3:
                problems.append(f"shot note for the {x.get('beat')} beat is missing or too short")
        if allowed is not None:  # what is shown on screen is held to the same claims rules as what is said
            for x in shots:
                res = check_claims(str(x.get("shot", "")), allowed, [], reviews, banned)
                problems += [f"shot note ({x.get('beat')}): {r}" for r in res.reasons]
    return problems


def _script_item(hook_id: int, angle: str, hook: str, body: str, cta: str, claims: list[str], shots: list[dict],
                 review: dict | None = None, kit_cta: str = "") -> Item:
    if kit_cta:              # the brand's own call to action, word for word, replaces whatever the writer put there
        cta = kit_cta
        shots = [dict(x, line=kit_cta) if x.get("beat") == "cta" else dict(x) for x in shots]
    text = " ".join(p.strip() for p in (hook, body, cta) if p.strip())
    # a script whose hook is a quoted real review carries that verified quote; the reviewer gets it as separate fields
    return Item(hook_id, text, "script", angle, claims, verified_quote=(angle == REVIEW_ANGLE), review=review,
                on_screen=[str(x.get("shot", "")) for x in shots if x.get("shot")],
                extra={"hook": hook, "body": body, "cta": cta, "shots": shots, "kit_cta": bool(kit_cta)})


def _beat_words(it: Item) -> dict:
    """Words per beat as written now, so a rewrite can see where it is short or long."""
    out = {"hook": len(_words(it.extra["hook"])), "cta": len(_words(it.extra["cta"])), "total": len(_words(it.text))}
    for x in it.extra.get("shots") or []:
        if x.get("beat") in ("situation", "point"):
            out.setdefault(x["beat"], []).append(len(_words(str(x.get("line", "")))))
    return out


def _rank(row) -> tuple:
    w = (row["stages"] or {}).get("writer") or {}
    return (w.get("rank") if isinstance(w.get("rank"), int) else 99, row["id"])


@handler("scripts.scripts", "scripts")
def write_scripts(ctx, payload):
    brief, batch_key = payload["brief"], payload["batch_key"]
    brain, allowed = ctx.plugins.brain, ctx.allowed_claims
    reviews, _ = parse_reviews(brief.get("reviews"))
    kit_cta = str(brief.get("call_to_action") or "").strip()
    rows = ctx.conn.execute(
        "select id, text, angle, quote, stages from hooks where profile_id=%s and batch_key=%s and status='approved'"
        " order by id", (ctx.profile_id, batch_key)).fetchall()
    by_angle = {}
    for r in sorted(rows, key=_rank):  # the writer's best approved hook of each angle group
        by_angle.setdefault(r["angle"], r)
    picks = [by_angle[a] for a in ALL_ANGLES if a in by_angle][:payload.get("max_scripts", 8)]
    # a quote hook is spoken without its demo label; the label goes on screen (see the hook shot note below)
    spoken = {p["id"]: (_clean_quote_hook(p["quote"]) if p["quote"] else p["text"]) for p in picks}
    labels = {p["id"]: p["quote"].get("label") for p in picks if p["quote"] and p["quote"].get("label")}
    views = {p["id"]: {k: p["quote"][k] for k in ("quote", "author", "source")} for p in picks if p["quote"]}

    written = brain.write_scripts([{"id": p["id"], "angle": p["angle"], "hook": spoken[p["id"]],
                                    "is_review_quote": bool(p["quote"])} for p in picks],
                                  brief, allowed) if picks else {}
    items, missing = [], []
    for p in picks:
        s = written.get(p["id"])
        if s is None:
            missing.append(p)
        else:
            items.append(_script_item(p["id"], p["angle"], spoken[p["id"]], s["body"], s.get("cta", ""),
                                      s.get("claims", []), s.get("shots", []), views.get(p["id"]), kit_cta))

    def rewrite(failed):
        res = brain.rewrite_scripts(
            [{"id": it.key, "angle": it.angle, "hook": it.extra["hook"], "body": it.extra["body"],
              "cta": it.extra["cta"], "shots": it.extra["shots"], "reasons": o.reasons,
              "current_words": _beat_words(it),
              "is_review_quote": it.key in views} for it, o in failed], brief, allowed)
        return {it.key: _script_item(it.key, it.angle, it.extra["hook"], res[it.key]["body"],
                                     res[it.key].get("cta", ""), res[it.key].get("claims", []),
                                     res[it.key].get("shots", []), views.get(it.key), kit_cta)
                for it, _ in failed if it.key in res}

    first, final = check_with_one_rewrite(brain, items, brief, allowed, reviews, rewrite,
                                          lambda it: _shape_problems(it, allowed, reviews, brief.get("banned_categories")))
    made, rejected, rewritten, passed_ids = 0, 0, 0, []
    for key, (it, outcome, first_o) in final.items():
        attempted = first_o is not None
        stages = dict(outcome.stages)
        if attempted:
            stages["first_attempt"] = first_o.stages
        if key in views:
            stages["review"] = {"author": views[key]["author"], "source": views[key]["source"], "label": labels.get(key)}
        shots = [dict(x) for x in it.extra.get("shots", [])]
        if key in labels and shots:  # the honest label stays visible on screen
            shots[0]["shot"] = (shots[0].get("shot", "") + f" Small on-screen caption: \u201c{labels[key]}\u201d.").strip()
        n = len(_words(it.text))
        sid = ctx.insert("scripts", hook_id=key, body=it.text, claims=it.claims, angle=it.angle,
                         hook_text=it.extra["hook"], body_text=it.extra["body"], cta_text=it.extra["cta"],
                         shots=shots, first_3s_end=first_3s_end(it.text), word_count=n,
                         est_seconds=round(n / SPOKEN_WORDS_PER_SECOND, 1), rewrite_attempted=attempted,
                         rewritten=attempted and outcome.ok, stages=stages,
                         status="approved" if outcome.ok else "rejected",
                         reject_reasons=[] if outcome.ok else outcome.reasons)
        made += outcome.ok
        rejected += not outcome.ok
        rewritten += attempted and outcome.ok
        if outcome.ok:
            passed_ids.append(sid)
    for p in missing:
        ctx.insert("scripts", hook_id=p["id"], body="", angle=p["angle"], status="rejected",
                   reject_reasons=["brain returned no script for this hook"])
        rejected += 1
    for sid in passed_ids[:payload.get("base_videos", 1)]:  # only these continue to filming
        ctx.next_job("creators.cast", {"script_id": sid, "batch_key": batch_key,
                                       "variants": payload.get("variants", 20)}, str(sid))
    ctx.log("Script writer", f"{len(picks)} scripts written, one per angle group")
    ctx.log("Claims checker", f"scripts: {made} approved, {rejected} dropped, {rewritten} saved by rewrite")
    return {"scripts": len(picks), "approved": made, "rejected": rejected, "rewritten": rewritten}
