"""Claims checker (content rules, plan section 7).

Rejects:
1. First-person customer testimonials or personal-experience claims by the presenter
   ("I stopped buying...", "my dermatologist asked...").
2. Product claims that are not on the profile's allowed-claims list.

Deliberately strict: presenter voice is second/third person. The one exception is a real,
attributed review from the brand kit: it may appear as a quote (curly or straight double quotes),
word for word, with the reviewer's name next to it. It is never rewritten into presenter speech and
never invented; a quoted span that is not in the supplied reviews is judged like any other text, and an
attributed quote ("..." - Name) that is not a supplied review is rejected outright.
Product claims inside a quoted review are still checked against the allowed list.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

# ---- normalisation ------------------------------------------------------------------------------------------------
# Look-alike letters (Cyrillic, Greek) that NFKC does not fold, mapped to the Latin letter they imitate.
_CONFUSABLES = str.maketrans({
    "а": "a", "е": "e", "о": "o", "р": "p", "с": "c", "у": "y", "х": "x",
    "і": "i", "ј": "j", "һ": "h", "ԁ": "d", "ԛ": "q", "ѕ": "s", "А": "a",
    "В": "b", "Е": "e", "К": "k", "М": "m", "Н": "h", "О": "o", "Р": "p",
    "С": "c", "Т": "t", "Х": "x", "І": "i", "ο": "o", "α": "a", "ε": "e",
    "ι": "i", "κ": "k", "ν": "v", "ρ": "p", "τ": "t", "υ": "u", "χ": "x",
    "Ι": "i", "Ο": "o", "Α": "a", "Β": "b", "Ε": "e", "Η": "h", "Κ": "k",
    "Μ": "m", "Ν": "n", "Ρ": "p", "Τ": "t", "Χ": "x", "ı": "i", "’": "'",
    "‘": "'", "“": '"', "”": '"', "–": "-", "—": "-", "−": "-", "·": ".",
    "т": "t", "к": "k", "в": "b", "м": "m", "п": "n", "г": "r", "ԝ": "w", "ɡ": "g",
})
_INVISIBLE = re.compile(r"[​-‏‪-‮⁠-⁤﻿­]")
_LEET = {"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "8": "b", "9": "g", "@": "a", "$": "s", "!": "i",
         "|": "l", "+": "t"}
_LEET_TOKEN = re.compile(r"[a-z0-9@$!|+]+")


def normalize(text: str) -> str:
    """Case, unicode look-alikes (fullwidth letters, Cyrillic/Greek homoglyphs), invisible characters, curly quotes."""
    t = unicodedata.normalize("NFKC", text or "")
    t = _INVISIBLE.sub("", t).translate(_CONFUSABLES)
    return re.sub(r"\s+", " ", t.lower()).strip()


def _deleet(t: str, one: str = "i") -> str:
    """'cl1nically pr0ven', 'guar@nteed' -> letters. Only tokens that mix letters with digits/symbols are touched,
    so real numbers ('24 hours', '$30', '99.9%') stay as they are."""
    def fix(m: re.Match) -> str:
        w = m.group(0)
        if not re.search(r"[a-z]", w) or not re.search(r"[0-9@$!|+]", w) or re.fullmatch(r"\d+(?:st|nd|rd|th|s|k|x|h|am|pm)", w):
            return w
        return "".join(one if c == "1" else _LEET.get(c, c) for c in w)
    return _LEET_TOKEN.sub(fix, t)


def _despace(t: str) -> str:
    """'b.e.s.t', 'g u a r a n t e e d', 'b-e-s-t' -> one word; 'leak-proof' -> 'leakproof' as a second reading."""
    t = re.sub(r"\b(?:[a-z][\s.\-_*/]+){2,}[a-z]\b", lambda m: re.sub(r"[^a-z]", "", m.group(0)), t)
    return re.sub(r"(?<=[a-z])[.\-_*'/](?=[a-z])", "", t)


def readings(text: str) -> list[str]:
    """Every reading of the line the gate checks: plain, de-leeted (1 as i and as l), de-spaced."""
    n = normalize(text)
    out = [n, _deleet(n, "i"), _deleet(n, "l"), _despace(_deleet(n, "i"))]
    return list(dict.fromkeys(out))


# ---- 1. testimony and personal experience -------------------------------------------------------------------------
TESTIMONIAL_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("first-person statement", re.compile(r"\b(?:i|i'm|i've|i'd|i'll|ive|im)\b(?!\.\w)")),
    ("first-person possessive or object", re.compile(r"\b(?:my|myself|mine|me)\b")),
    ("first-person plural", re.compile(r"\b(?:we|we're|we've|we'd|we'll|weve|our|ours|ourselves)\b|(?<!the )(?<!\. )\bus\b(?!\s*(?:-|dollars?|market|version))")),
    ("personal anecdote", re.compile(
        r"\b(?:asked|told|showed|gave|helped|made|saved|changed|cured|fixed)\s+me\b|\bhonestly\b|\btbh\b|\bngl\b|"
        r"\b(?:trust|believe)\s+me\b|\bi\s*swear\b|\b(?:speaking\s+)?as\s+(?:someone|a\s+(?:mom|dad|mum|parent|hiker|nurse|"
        r"student|runner|teacher|busy|working|real|regular|long-?time|happy|loyal))\b|\bnever\s+(?:looked|going|go)\s+back\b|"
        r"\bchanged\s+(?:everything|my\s+life|our\s+lives|the\s+game)\b|\bgame[- ]?changer\b|\bcan'?t\s+live\s+without\b|"
        r"\bobsessed\b|\bholy\s+grail\b|\bswitched\s+(?:our|my|the\s+whole)\b")),
    ("customer testimonial", re.compile(
        r"\b(?:as a|being a)\s+(?:happy |loyal |long-?time )?(?:customer|user|buyer)\b|"
        r"\b(?:our|a|one|happy|real)\s+(?:happy\s+)?(?:customers?|users?|buyers?|reviewers?)\s+(?:says?|said|tells?|told|loves?|loved|swears?|wrote)\b|"
        r"\b(?:ever since|after)\s+i\b|\bverified\s+(?:buyer|purchase|customer)\b")),
]

# ---- 2. phrases that make a product claim; each must be covered by an allowed claim -------------------------------------
_PEOPLE = (r"(?:customers?|users?|buyers?|people|hikers?|campers?|runners?|moms?|mums?|dads?|parents?|families|fans?|"
           r"shoppers?|owners?|members?|students?|readers?|travell?ers?|athletes?|nurses?|doctors?|experts?|reviewers?|"
           r"americans?|households?|homes?|kids?|everyone|everybody)")
CLAIM_PATTERNS: list[tuple[str, str]] = [
    # proof and authority
    ("proof", r"clinically|scientifically|lab[- ]?(?:tested|proven|certified)|\bproven\b|\bcertified\b|\bpatented\b|"
              r"\bstudies\s+show|\bresearch\s+shows|\btested\s+by\b|\bfda\b|dermatologist[- ]?(?:approved|recommended|tested)|"
              r"\b(?:doctors?|dentists?|experts?|dermatologists?|nutritionists?|pediatricians?|vets?|scientists?)\s+"
              r"(?:recommend|approve|agree|trust|love|say|use)|\b(?:doctor|expert|vet)[- ]?(?:approved|recommended)\b|"
              r"\brecommended\s+by\b|\bendorsed\b|\bapproved\s+by\b"),
    # invented social proof
    ("social proof", r"\b\d[\d,.]*\s*(?:k|m|\+)?\s*(?:five[- ]?star|5[- ]?star|star|reviews?|ratings?|sold|orders?|downloads?)\b|"
                     r"\bfive[- ]?star\b|\b\d(?:\.\d)?\s*(?:/|out\s+of)\s*(?:5|five|10|ten)\b|\brated\b|\btop[- ]?rated\b|"
                     r"\b(?:thousands|millions|hundreds|tons|lots|dozens)\s+of\s+" + _PEOPLE + r"|\b\d[\d,.]*\s*(?:k|m|\+)?\s+" + _PEOPLE + r"\b|"
                     r"\b(?:everyone|everybody)(?:'s|\s+is)?\s+(?:switching|buying|talking|loves?|obsessed|getting|using|raving)|"
                     r"\b(?:everyone|everybody)\s+(?:swears|agrees|needs)|\b" + _PEOPLE + r"\s+(?:rave|raving|swear|love|loves|agree|say|report)\b|"
                     r"\brave\s+(?:about|reviews)\b|\bmade\s+the\s+switch\b|\bjoin\s+(?:the\s+)?(?:\d|thousands|millions)|"
                     r"\bbest[- ]?sell(?:ing|er)\b|\bsold\s+out\b|\bwent\s+viral\b|\bviral\b|\bas\s+seen\s+on\b|\btrusted\s+by\b|"
                     r"\bloved\s+by\b|\bfavou?rite\s+of\b|\bcult\s+(?:favou?rite|following)\b|\baward\b|\baward[- ]?winning\b|"
                     r"\bwinner\s+of\b|\bfeatured\s+(?:in|on)\b|\bcan'?t\s+stop\s+talking\b|\b\w+'s\s+favou?rite\b|"
                     r"\b(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+(?:out\s+of|in)\s+(?:10|ten|5|five)\b|\bprefer(?:s|red)?\b|"
                     r"\b(?:scientists?|researchers?|studies|tests?)\s+(?:found|show|shows|prove|proves)\b"),
    # health, body and results
    ("health or results claim",
     r"\bweight\b|\bpounds?\s+(?:melt|drop|off|away|lost)|\blbs?\b|\bfat\b|\bslim(?:mer|ming)?\b|\bbelly\b|\bcalories?\b|"
     r"\bmetabolism\b|\bmelt(?:s)?\s+away\b|\bdetox\w*|\btoxins?\b|\bcleanse\w*|\bcur(?:e|es|ed|ing)\b|\bheal(?:s|ed|ing)?\b|"
     r"\btreat(?:s|ed|ing|ment)?\b|\bprevent(?:s|ed|ing|ion)?\b|\bremed(?:y|ies)\b|\brelie(?:f|ve|ves)\b|\bpain\b|"
     r"\bheadaches?\b|\bmigraines?\b|\banxiety\b|\bstress\b|\binsomnia\b|\bsleep\s+better\b|\bimmun\w*|\bhormon\w*|"
     r"\blive\s+longer\b|\blonger\s+life\b|\blongevity\b|\banti-?aging\b|\bwrinkles?\b|\byouthful\b|\benergy\b|"
     r"\benergi[sz]\w*|\bhealth(?:y|ier|iest)?\b|\bdiseases?\b|\bcancer\b|\bdiabet\w*|\bblood\s+(?:pressure|sugar)\b|"
     r"\bcholesterol\b|\bgerms?\b|\bbacteri\w*|\bantibacterial\b|\bantimicrobial\b|\bvirus\w*|\bsteril\w*|\bsanitiz\w*|"
     r"\bkills?\s+\d|\bkills?\s+(?:germs|bacteria|viruses)|\bnon-?toxic\b|\bhypoallergenic\b|\bacne\b|\beczema\b|"
     r"\bclearer\s+skin\b|\bresults?\s+in\b|\bresults\b|\bmiracle\b|\btransform\w*|\blife-?changing\b|\bfixes\s+everything\b|"
     r"\breduc(?:e|es|ed|ing)\b[^.,!?]{0,20}|\bremov(?:e|es|ed|ing)\b[^.,!?]{0,20}|\blose\s+weight|\bboosts?\b|\bimprov(?:e|es|ed)\s+your\b|\bglow(?:ing|s)?\b|\bradiant\b|\bfatigue\b|\bburns?\b"),
    # comparisons that name or imply competitors
    ("comparison", r"\b(?:better|cheaper|faster|stronger|brighter|smarter|safer|lighter|colder|hotter|longer|tougher|"
                   r"quieter|easier|more\s+\w+|less\s+\w+)\s+than\b|\bless\s+than\s+your\b|\bthan\s+(?:any|all|every|other|the)\b|"
                   r"\bbeats?\b|\bbeating\b|\bout(?:last|perform|sell|shine|class|do)\w*|\bhalf\s+the\s+(?:price|cost|weight)\b|"
                   r"\b(?:twice|double|triple|\d+x|\d+\s+times)\s+(?:as|the|more|longer|faster|better)\b|\bevery\s+other\b|"
                   r"\bother\s+(?:brands?|bottles?|flasks?|lamps?|products?|options?)\b|\bbig\s+brands?\b|\bname[- ]brands?\b|"
                   r"\bless\s+than\b|\bcompetitors?\b|\bthe\s+competition\b|\bleading\s+brand\b|\bvs\.?\b|\bversus\b|\bknock-?offs?\b|"
                   r"\bon\s+amazon\b|\bamazon'?s\b|\byeti\b|\bhydro\s?flask\b|\bstanley\b|\bowala\b|\bcontigo\b|\bcamelbak\b|"
                   r"\bnalgene\b|\bthermos\b|\bs'?well\b|\bklean\s?kanteen\b|\bzojirushi\b|\blarq\b|\bbrita\b|\bdyson\b|"
                   r"\bapple\b|\bsamsung\b|\bikea\b|\bphilips\b|\banker\b"),
    # superlatives and guarantees
    ("superlative or guarantee",
     r"\bbest\b(?!\s+(?:way|time|part|place|spot|bit|setting|before|by))|\b#\s?1\b|\b(?:number|no\.?)\s*(?:one|1)\s+(?!(?:it|its|it's|is|you|your|the|a|an|this|that|and|but|so|then|we|i|to|of|here|now|take|look)\b)[a-z]|"
     r"\bthe\s+number\s+one\b|\bthe\s+only\b|\bonly\s+one\s+you\b|\bever\s+(?:need|buy|own|want)\b|\blast\s+\w+\s+you'?ll\s+ever\b|\bultimate\b|\bperfect\b|\bunbeatable\b|"
     r"\bunbreakable\b|\bindestructible\b|\bunmatched\b|\bunrivall?ed\b|\bworld'?s\b|\bin\s+the\s+world\b|\bon\s+the\s+market\b|"
     r"\b(?:coldest|hottest|lightest|strongest|toughest|fastest|cheapest|brightest|smartest|safest|easiest|quietest|"
     r"longest|biggest|smallest|slimmest|healthiest|cleanest|purest|finest|greatest|highest|lowest|softest)\b"
     r"(?!\s+(?:setting|level|mode|option))|\bmost\s+(?!of\b|people\b|days\b|nights\b|likely\b)[a-z]+(?:able|ful|ive|ed|ing|ous|ent|ant|ar|ic)\b|"
     r"\bguarantee\w*|\bwarrant(?:y|ied)\b|\b100\s?%|\bfor\s+life\b|\blifetime\b|\bforever\b|\bnever\s+(?:fails?|leaks?|breaks?|"
     r"spills?|dies|wears?|rusts?|stains?|cracks?)\b|\bno\s+questions\s+asked\b|\brisk[- ]?free\b|\bmoney[- ]?back\b|"
     r"\bfree\s+(?:returns?|shipping|delivery|trial|replacement)\b|\brefunds?\b|\bthis\s+is\s+the\s+one\b"),
    # product properties that are claims in themselves
    ("product property", r"\b[a-z]+[- ]?proof\b|\bwater[- ]?resistant\b|\bshatter[- ]?resistant\b|"
                         r"\b(?:dishwasher|microwave|freezer|oven|food|skin|kid|child|baby|pet|bpa)[- ]?safe\b|\bsafe\s+for\b|"
                         r"\b(?:bpa|plastic|toxin|chemical|gluten|sugar|cruelty|lead|paraben|sulfate|fragrance|leak|spill|drip|sweat)[- ]?free\b|\bships?\s+free\b|"
                         r"\beco[- ]?friendly\b|\bcarbon[- ]?(?:neutral|negative|free)\b|\bsustainabl\w*|\bbiodegradable\b|"
                         r"\brecycl(?:able|ed)\b|\bcompostable\b|\borganic\b|\ball[- ]?natural\b|\bnatural\b|\bvegan\b|\bgreen\b(?=\s+(?:choice|product|option))|"
                         r"\b(?:made|manufactured|assembled|built|crafted|designed|sourced)\s+in\s+(?!(?:a|one|under|minutes?|seconds?|"
                         r"no\s+time|two|three|\d))[a-z]+|\bimported\b|\bpremium\b|\bmedical[- ]?grade\b|\bmilitary[- ]?grade\b|"
                         r"\bsurgical\b|\bfood[- ]?grade\b|\bkills?\b"),
]
_CLAIMS = [(label, re.compile(p)) for label, p in CLAIM_PATTERNS]

# ---- 3. numbers: every quantity in the line must be one an allowed claim states ----------------------------------------
_NUMWORDS = {w: n for n, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                        "fourteen fifteen sixteen seventeen eighteen nineteen twenty".split())}
_NUMWORDS.update({"thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
                  "dozen": 12})
_SCALE = {"hundred": 100, "thousand": 1000, "million": 1_000_000}
UNITS = {}
for canon, words in {
        "hour": "hour hours hr hrs h", "day": "day days", "week": "week weeks", "month": "month months",
        "year": "year years yr yrs", "minute": "minute minutes min mins", "lumen": "lumen lumens lm", "mah": "mah",
        "watt": "watt watts w", "volt": "volt volts v", "ounce": "ounce ounces oz", "ml": "ml milliliter milliliters millilitre",
        "liter": "l liter liters litre litres", "pound": "lb lbs pound pounds", "kg": "kg kilo kilos kilogram kilograms",
        "gram": "g gram grams", "inch": "inch inches", "foot": "foot feet ft", "cm": "cm mm", "degree": "degree degrees °",
        "mph": "mph", "percent": "percent % pct", "usd": "dollar dollars bucks usd $ cent cents", "star": "star stars",
        "review": "review reviews rating ratings",
        "people": "customer customers user users buyer buyers people person hiker hikers camper campers runner runners "
                  "mom moms mum mums dad dads parent parents families family fan fans shopper shoppers owner owners member "
                  "members student students reader readers traveler travelers traveller travellers athlete athletes nurse "
                  "nurses doctor doctors expert experts reviewer reviewers household households home homes kids",
        "times": "times x", "calorie": "calorie calories kcal", "sold": "sold orders downloads"}.items():
    for w in words.split():
        UNITS[w] = canon
_TOKEN = re.compile(r"\$?\d[\d,]*(?:\.\d+)?%?|[a-z]+(?:'[a-z]+)?|[$%°]")
CONTRA = {"hot", "warm", "cold", "cool", "iced", "ice", "frozen", "chilled", "charge", "charged", "battery"}


@dataclass(frozen=True)
class Quantity:
    value: float
    unit: str | None
    text: str
    window: tuple[str, ...]


def _num(tok: str) -> float | None:
    t = tok.lstrip("$").rstrip("%").replace(",", "")
    try:
        return float(t)
    except ValueError:
        return None


def quantities(text: str) -> list[Quantity]:
    """Every quantity that reads as a product claim: money, percentages, decimals, numbers with a unit of time,
    performance, size, rating or people, multipliers, and any number of 100 or more. Small counts in tips
    ("three things to check", "take ten seconds") are not claims."""
    toks = _TOKEN.findall(re.sub(r"(?<=\w)-(?=\w)", " ", normalize(text)))
    out, i = [], 0
    while i < len(toks):
        tok, val, j = toks[i], None, i + 1
        if tok[0].isdigit() or (tok[0] == "$" and len(tok) > 1):
            val = _num(tok)
        elif tok in _NUMWORDS:
            val = float(_NUMWORDS[tok])
            if j < len(toks) and toks[j] in _NUMWORDS and val >= 20 and _NUMWORDS[toks[j]] < 10:   # twenty four
                val += _NUMWORDS[toks[j]]
                j += 1
        if val is None:
            i += 1
            continue
        while j < len(toks) and toks[j] in _SCALE:                                                 # ten thousand
            val *= _SCALE[toks[j]]
            j += 1
        if j < len(toks) and toks[j] in ("k", "m"):
            val *= 1000 if toks[j] == "k" else 1_000_000
            j += 1
        unit = None
        if tok.startswith("$") or (j < len(toks) and toks[j] == "$"):
            unit = "usd"
        elif tok.endswith("%"):
            unit = "percent"
        elif j < len(toks) and toks[j] in UNITS:
            unit = UNITS[toks[j]]
        elif j + 1 < len(toks) and toks[j] in ("more", "extra", "full", "whole", "straight", "solid") and toks[j + 1] in UNITS:
            unit = UNITS[toks[j + 1]]
        decimal = "." in tok and tok[0].isdigit()
        if unit or decimal or val >= 100:
            window = tuple(toks[max(0, i - 4):i])          # the words that say what the number is about
            out.append(Quantity(val, unit, " ".join(toks[i:j + (1 if unit and j < len(toks) and toks[j] in UNITS else 0)]), window))
        i = j
    return out


def _quantity_covered(q: Quantity, allowed: list[str]) -> bool:
    for a in allowed:
        words = set(_TOKEN.findall(normalize(a)))
        for aq in quantities(a):
            if aq.value == q.value and aq.unit == q.unit:
                if any(w in CONTRA and w not in words for w in q.window):
                    continue          # "hot for 24 hours" is not "cold for 24 hours"
                return True
    return False


GENERIC_AUTHORS = {"customer", "a customer", "user", "a user", "anonymous", "anon", "verified buyer", "buyer",
                   "happy customer", "reviewer", "a reviewer", "someone", "guest", "unknown", "n/a", "-"}


@dataclass(frozen=True)
class Review:
    """A real review supplied in the brand kit. `author` must name the reviewer (a first name and initial is fine)."""
    quote: str
    author: str
    source: str
    url: str | None = None
    label: str | None = None    # honest on-screen note such as "demo fixture, not a real review"; never shown to the LLM reviewer


def parse_reviews(raw: list[dict] | None) -> tuple[list[Review], list[str]]:
    """Validate the brand kit's reviews. Returns (usable reviews, reasons for each one dropped)."""
    good: list[Review] = []
    problems: list[str] = []
    for i, r in enumerate(raw or []):
        if not isinstance(r, dict):
            problems.append(f"review {i + 1}: not an object")
            continue
        quote, author, source = (str(r.get(k) or "").strip() for k in ("quote", "author", "source"))
        if len(quote) < 10:
            problems.append(f"review {i + 1}: quote missing or too short")
        elif len(author) < 2 or author.lower() in GENERIC_AUTHORS:
            problems.append(f"review {i + 1}: author must name the reviewer, not {author!r}")
        elif not source:
            problems.append(f"review {i + 1}: source (where the review was published) is required")
        elif '"' in quote or "\u201c" in quote or "\u201d" in quote:
            problems.append(f"review {i + 1}: quote contains double quote marks; remove them in the brand kit")
        else:
            good.append(Review(quote, author, source, (str(r["url"]).strip() or None) if r.get("url") else None,
                               str(r.get("label") or "").strip() or None))
    return good, problems


def quote_hook_text(r: Review, with_label: bool = True) -> str:
    """The only form in which a review is shown: word for word, in quotes, with attribution. A label (for example
    "demo fixture, not a real review") is kept on screen and in the stored data, but `with_label=False` gives the
    clean form that is spoken and sent to the reviewer, so the reviewer judges the quoted words and the attribution."""
    base = f"\u201c{r.quote}\u201d \u2014 {r.author}, {r.source}"
    return f"{base} ({r.label})" if with_label and r.label else base


_QUOTE_SPAN = re.compile(r'[\u201c"]([^\u201c\u201d"]{3,}?)[\u201d"]')
_ATTRIBUTION_AFTER = re.compile(r'^\s*[\u2014\u2013-]+\s*\S')
_DASHES = str.maketrans({"\u2019": "'", "\u2018": "'", "\u2013": "-", "\u2014": "-"})


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", s.translate(_DASHES).strip().lower())


def _in_review(span: str, reviews: list[Review]) -> Review | None:
    """The review that contains this quoted span word for word (ellipsis pieces each match, in order)."""
    pieces = [_squash(p) for p in re.split(r"\.\.\.|\u2026", span) if _squash(p)]
    for r in reviews:
        body, pos, ok = _squash(r.quote), 0, bool(pieces)
        for p in pieces:
            idx = body.find(p, pos)
            if idx < 0:
                ok = False
                break
            pos = idx + len(p)
        if ok:
            return r
    return None


# ---- 4. brand tone rules as extra banned categories (per profile) -------------------------------------------------------
# A brand kit can carry tone rules ("no shaming", "no promises about attractiveness", ...). The loader turns them into
# category names (brand_kits.extra.banned_categories, see hookyard_engine/brands.py); each category is a fixed set of
# patterns, checked on every reading of the line like the rules above. Allowed claims never cover these: a tone rule
# is about framing, not about what the product does. Written for an appearance / facial-analysis brand first.
_BODY = (r"(?:face|faces|facial|features?|jaw|jawline|chin|nose|eyes?|eyebrows?|lips?|skin|cheeks?|cheekbones?|forehead|"
         r"smile|teeth|profile|looks?|appearance|hairline|symmetry|proportions?)")
TONE_PATTERNS: dict[str, str] = {
    # no shaming or insecurity-baiting; never tell the viewer something is wrong with their face
    "shaming": (r"\b(?:something|what'?s|what\s+is|anything)\s+(?:is\s+)?wrong\s+with\b|\bwrong\s+with\s+your\b|"
                r"\b(?:flaws?|flawed|imperfections?|defects?|ugly|ugliness|unattractive|unfortunate[- ]looking|hideous|"
                r"gross|embarrass\w*|ashamed|shame|insecur\w*|self[- ]conscious|hate\s+(?:your|the\s+way)|"
                r"problem\s+areas?|bad\s+angles?|weak\s+(?:jaw|chin|jawline)|recessed|asymmetr\w*|uneven\s+" + _BODY + r"|"
                r"fix(?:ing)?\s+your\s+" + _BODY + r"|holding\s+you\s+back|not\s+good\s+enough|"
                r"(?:what|which)\s+(?:people|others|everyone)\s+(?:notice|see|judge|think)|judg(?:e|ed|ing)\s+(?:you|your)|"
                r"(?:you|your\s+" + _BODY + r")\s+(?:look|looks)\s+(?:tired|old|older|off|bad|wrong|worse))\b"),
    # no promises about results, attractiveness, dating, status or confidence
    "outcome promise": (r"\b(?:more\s+)?(?:attractive(?:ness)?|hotter|prettier|handsomer|better[- ]looking|good[- ]looking|"
                        r"beautiful|handsome|gorgeous|sexy|desirable)\b|\bglow[- ]?up\b|\blooksmax\w*|\bmog(?:ging)?\b|"
                        r"\bdat(?:e|es|ing)\b|\bmatches\b|\bswipes?\b|\btinder\b|\bhinge\b|\bbumble\b|\bsingle\b|"
                        r"\bpartners?\b|\bget\s+noticed\b|\bturn\s+heads\b|\bstatus\b|\bconfiden(?:ce|t)\b|"
                        r"\bself[- ]esteem\b|\bpopular\w*\b|\bimpress\w*|\blevel\s+up\b|\bupgrade\s+your\s+(?:face|look|looks)\b|"
                        r"\b(?:you'?ll|you\s+will|you\s+can|you'?d)\s+(?:look|feel|be)\s+(?:better|younger|great|amazing|more|your\s+best)|"
                        r"\b(?:look|feel)\s+(?:younger|better|your\s+best|amazing)\b|\bresults?\s+(?:you|that|in|within)\b|"
                        r"\bvisible\s+results?\b|\bget\s+results?\b|\bguaranteed?\b|\bwill\s+(?:change|improve|transform|fix)\b|"
                        r"\b(?:best|ideal|perfect|optimal)\s+(?:version|self|face|look|looks)\b|\bpotential\s+(?:as\s+a|to\s+be)\b"),
    # no prices (none is stated on the source)
    "price": (r"\$|\b(?:usd|dollars?|bucks|euros?|pounds?\s+(?:a|per)|price[ds]?|pricing|costs?|cheap|cheaper|affordable|"
              r"expensive|discount\w*|deal|deals|sale|coupon|promo|offer|free|paid|pay|payment|subscription\s+fee|"
              r"per\s+month|a\s+month|monthly\s+fee|money|budget)\b"),
    # no customer counts, follower counts, ratings or testimonials
    "social proof": (r"\b(?:customers?|clients?|members|users?|followers?|subscribers?|reviews|reviewers?|reviewed\s+by|"
                     r"(?:a|the|our|good|great|real|top|\d+|five|5)\s+review|ratings?|rated|stars?|"
                     r"testimonials?|trusted|thousands|millions|hundreds|everyone|everybody|people\s+(?:love|say|swear|trust)|"
                     r"most\s+people|so\s+many\s+people|community|fans?|famous|celebrit\w*|influencers?)\b"),
    # no comparisons with other services, no superlatives
    "comparison or superlative": (r"\b(?:better|best|worse|worst|top|leading|unlike|compared|comparison|instead\s+of|"
                                  r"other\s+(?:apps?|services?|clinics?|companies|brands?|sites?|reports?)|competitors?|"
                                  r"only\s+(?:service|app|company|one)|most\s+(?:accurate|detailed|advanced|precise|complete|trusted)|"
                                  r"\w+est\s+(?:analysis|report|service|app|way))\b"),
    # no medical, surgical or treatment claims
    "medical or treatment": (r"\b(?:medical(?:ly)?|medicine|clinical(?:ly)?|clinic|diagnos\w*|treat(?:s|ed|ing|ment|ments)?|"
                             r"therap\w*|surgeon|surgery|surgeries|(?<!non[- ])surgical|operation|procedures?|cosmetic\s+work|"
                             r"filler|fillers|botox|injectables?|injections?|implants?|rhinoplasty|lift|lifts|cure[sd]?|"
                             r"heal\w*|doctors?|dermatolog\w*|prescri\w*|patients?|symptoms?|conditions?|disorders?|"
                             r"health(?:y|ier)?|disease\w*|anti-?aging|wrinkles?)\b"),
    # nothing aimed at or depicting minors
    "minors": (r"\b(?:kids?|child|children|childhood|teens?|teenagers?|teenage|adolescen\w*|minors?|underage|puberty|"
               r"boys?|girls?|school|schools|high\s*school|middle\s*school|homework|classmates?|prom|your\s+(?:son|daughter|parents?|mom|mum|dad)|"
               r"young\s+(?:people|ones|teens)|under\s+(?:18|eighteen|sixteen|16)|(?:13|14|15|16|17|thirteen|fourteen|fifteen|sixteen|"
               r"seventeen)[- ]?(?:year[- ]?olds?|years?\s+old)|growing\s+up)\b"),
}
_TONE = {k: re.compile(v) for k, v in TONE_PATTERNS.items()}
TONE_CATEGORIES = tuple(TONE_PATTERNS)
# Words in a kit's tone rules (or audience) that switch on a category. The loader stores the result explicitly.
_TONE_TRIGGERS = {
    "shaming": ("shaming", "insecurity", "wrong with"),
    "outcome promise": ("promise", "attractive", "dating", "status", "confidence", "results"),
    "price": ("price", "pricing"),
    "social proof": ("customer count", "follower", "rating", "testimonial"),
    "comparison or superlative": ("comparison", "superlative"),
    "medical or treatment": ("medical", "surgical", "treatment"),
    "minors": ("minor", "under 18", "children", "teen"),
}


def tone_categories(tone_rules: list[str] | None, audience: str = "") -> list[str]:
    """Banned categories implied by a brand kit's tone rules (and its audience text, for minors)."""
    text = " ".join([*(tone_rules or []), audience or ""]).lower()
    return [c for c in TONE_CATEGORIES if any(t in text for t in _TONE_TRIGGERS[c])]


_COUNT_WORDS = {w: n for w, n in _NUMWORDS.items() if n >= 2}   # "one" is too often a pronoun ("the one thing")


def _counts(text: str) -> list[tuple[str, float]]:
    out: list[tuple[str, float]] = []
    prev_tens = False
    for tok in _TOKEN.findall(re.sub(r"(?<=\w)-(?=\w)", " ", normalize(text))):
        if tok[0].isdigit():
            v = _num(tok)
            if v is not None:
                out.append((tok, v))
            prev_tens = False
        elif tok in _NUMWORDS and prev_tens and _NUMWORDS[tok] < 10:      # twenty eight
            t0, v0 = out.pop()
            out.append((f"{t0} {tok}", v0 + _NUMWORDS[tok]))
            prev_tens = False
        elif tok in _COUNT_WORDS:
            out.append((tok, float(_COUNT_WORDS[tok])))
            prev_tens = _COUNT_WORDS[tok] >= 20 and _COUNT_WORDS[tok] % 10 == 0
        else:
            prev_tens = False
    return out


def uncovered_counts(text: str, allowed_claims: list[str] | None) -> list[str]:
    """Every count in the line (digits or number words from two up) that no allowed claim states."""
    allowed_vals = {v for c in allowed_claims or [] for _, v in _counts(c)}
    return [t for t, v in _counts(text) if v not in allowed_vals]


def check_tone(text: str, categories: list[str] | tuple[str, ...] | None, allowed_claims: list[str] | None = None) -> list[str]:
    """Reasons a line breaks the profile's tone rules (one per category hit), checked on every reading. A phrase is let
    through only where the line says an allowed claim word for word at that spot (the brand's own wording, e.g.
    "receive your results within 28 days"); a paraphrase gets no such pass."""
    allowed_readings = list(dict.fromkeys(r for c in allowed_claims or [] if c and c.strip() for r in readings(c)))
    out = []
    for c in categories or ():
        pat = _TONE.get(c)
        if pat is None:
            continue
        hit = None
        for reading in readings(text):
            for m in pat.finditer(reading):
                if not _within_allowed(m.start(), m.end(), reading, allowed_readings):
                    hit = m.group(0).strip()
                    break
            if hit:
                break
        if hit:
            out.append(f"brand tone rule ({c}): {hit!r}")
    return out


def _within_allowed(start: int, end: int, lowered: str, allowed: list[str], min_words: int = 4) -> bool:
    """True when the matched phrase, with the words around it (at least `min_words` in all), is said exactly as an
    allowed claim says it: "your results within 28 days" passes for "... receive your results within 28 days", while
    "see results within a week" does not."""
    if not allowed:
        return False
    toks = [(m.start(), m.end()) for m in re.finditer(r"\S+", lowered)]
    first = next((i for i, (s0, e0) in enumerate(toks) if e0 > start), None)
    last = next((i for i in range(len(toks) - 1, -1, -1) if toks[i][0] < end), None)
    if first is None or last is None:
        return False
    for lo in range(max(0, first - 4), first + 1):
        for hi in range(last, min(len(toks), last + 5)):
            if hi - lo + 1 < min_words:
                continue
            window = re.sub(r"[.,!?;:]+$", "", lowered[toks[lo][0]:toks[hi][1]])
            if any(window in a for a in allowed):
                return True
    return False


@dataclass
class ClaimsResult:
    ok: bool
    reasons: list[str] = field(default_factory=list)


def _norm(s: str) -> str:
    return normalize(s)


def _covered(start: int, end: int, lowered: str, allowed: list[str]) -> bool:
    """True if an allowed claim contains the matched phrase, or appears in the text where the phrase is."""
    phrase = lowered[start:end].strip()
    for a in allowed:
        if not a:
            continue
        if phrase in a:
            return True
        idx = lowered.find(a)
        if idx >= 0 and idx < end and idx + len(a) > start:
            return True
    return False


_QUOTE_MIN_WORDS = 4


def check_claims(text: str, allowed_claims: list[str], declared_claims: list[str] | None = None,
                 reviews: list[Review] | None = None, banned_categories: list[str] | None = None) -> ClaimsResult:
    """Check one hook or script. `declared_claims` are the claims the writer says the text relies on.
    `reviews` are the real, attributed reviews from the brand kit that may be quoted.
    `banned_categories` are the profile's tone rules as categories (TONE_PATTERNS); no allowed claim covers them.

    The deterministic gate: the line is normalised first (case, unicode look-alikes, leetspeak, spacing and
    punctuation tricks) and every reading is checked for testimony, invented social proof, health/body/results
    claims, comparisons, superlatives and guarantees, product properties, and EVERY quantity in the line."""
    reasons: list[str] = []
    norm_text = text.translate(_CONFUSABLES)
    masked = norm_text
    for m in reversed(list(_QUOTE_SPAN.finditer(norm_text))):
        span = m.group(1)
        review = _in_review(span, reviews or [])
        attributed = bool(_ATTRIBUTION_AFTER.match(norm_text[m.end():m.end() + 12]))
        if review is not None:
            near = norm_text[max(0, m.start() - 120):m.end() + 120].lower()
            if review.author.lower() not in near:
                reasons.append(f"quoted review is missing its attribution ({review.author!r} must be named next to it)")
            masked = masked[:m.start()] + " " + masked[m.end():]  # a verified quote may be first person
        elif attributed:
            reasons.append(f"attributed quote is not a supplied review: {span[:60]!r}")
        elif len(span.split()) >= _QUOTE_MIN_WORDS:
            reasons.append(f"quoted words that are not a supplied review read as a testimonial: {span[:60]!r}")
    for label, pattern in TESTIMONIAL_PATTERNS:
        for reading in readings(masked):
            m = pattern.search(reading)
            if m:
                reasons.append(f"{label}: {m.group(0)!r}")
                break

    allowed = [normalize(c) for c in allowed_claims if c and c.strip()]
    for claim in declared_claims or []:
        if normalize(claim) not in allowed:
            reasons.append(f"claim not on allowed list: {claim!r}")

    allowed_readings = list(dict.fromkeys(r for c in allowed_claims if c and c.strip() for r in readings(c)))
    seen: set[str] = set()
    for reading in readings(text):
        for label, pattern in _CLAIMS:
            for m in pattern.finditer(reading):            # every match, not only the first
                phrase = m.group(0).strip()
                if phrase in seen or _covered(m.start(), m.end(), reading, allowed_readings):
                    continue
                seen.add(phrase)
                reasons.append(f"unlisted product claim ({label}): {phrase!r}")
    for q in quantities(text):                              # every number and unit in the line
        if not _quantity_covered(q, allowed):
            reasons.append(f"unlisted product claim (number): {q.text!r} is not stated by an allowed claim")
    reasons += check_tone(masked, banned_categories, allowed_claims)        # the profile's tone rules (extra banned categories)
    if banned_categories:                                    # a tone-ruled kit: no invented counts either ("five photos")
        reasons += [f"brand tone rule (invented number): {n!r} is not stated by an allowed claim"
                    for n in uncovered_counts(text, allowed_claims)]

    return ClaimsResult(ok=not reasons, reasons=reasons)
