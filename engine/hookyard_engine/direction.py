"""Read director: prepares a script for speech. Pure Python (no model, no audio), so it is unit-tested everywhere.

What it decides, for every voice plug-in alike:
  * the script is cut into sentences, each a synthesis unit, so a model reads one short sentence at a time (the usual
    way to keep expressive TTS from drifting) and the gaps between sentences are ours to set;
  * pauses: a short gap between sentences inside one beat, a real beat pause between beats (hook, situation, point,
    call to action), a little longer after the hook and before the call to action;
  * spoken forms: contractions ("you are" -> "you're"), numbers as words, hyphen runs as spaces, web addresses as
    "<name> dot com", and the brand kit's `pronunciations` ({"Lumavale": "Loo-ma-vale"}) applied to words and address labels;
  * energy per beat (0 calm .. 1 bright): the hook brighter and a touch faster, the call to action clear and slower;
  * emphasis: the hook's key word (the kit or script may name it, otherwise a content-word heuristic).

What a model really has to carry this out is the plug-in's business: it turns a unit's `energy` and `pace` into its own
controls (Kokoro: speed and stress marks; Chatterbox: exaggeration and cfg_weight; Qwen3-TTS: sampling temperature).
Nothing here changes the audio itself.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

# Beat names come from the scripts stage: hook, situation, point, cta (also proof, offer in some kits).
BEAT_ENERGY = {"hook": 0.85, "situation": 0.55, "point": 0.62, "proof": 0.6, "offer": 0.6, "cta": 0.5}
BEAT_PACE = {"hook": 1.06, "situation": 1.0, "point": 1.0, "proof": 1.0, "offer": 1.0, "cta": 0.92}   # relative speaking rate
SENTENCE_GAP_MS = 170          # between sentences of one beat
BEAT_GAP_MS = 560              # between beats
AFTER_HOOK_GAP_MS = 640        # let the hook land
BEFORE_CTA_GAP_MS = 680        # then a clear call to action

_STOP = set("""a an the and or but if so as of to in on at by for with from into onto about against over under out up down off
you your yours we our us they their them he she it its his her this that these those there here is are was were be been being am
do does did have has had will would can could should may might must not no yes how why what when where which who whom whose
than then too very just also more most some any each every all both either neither one two three
""".split())

_CONTRACTIONS = [
    (r"\bcannot\b", "can't"), (r"\bcan not\b", "can't"), (r"\bwill not\b", "won't"), (r"\bdo not\b", "don't"),
    (r"\bdoes not\b", "doesn't"), (r"\bdid not\b", "didn't"), (r"\bis not\b", "isn't"), (r"\bare not\b", "aren't"),
    (r"\bwas not\b", "wasn't"), (r"\bwere not\b", "weren't"), (r"\bhas not\b", "hasn't"), (r"\bhave not\b", "haven't"),
    (r"\bwould not\b", "wouldn't"), (r"\bshould not\b", "shouldn't"), (r"\bcould not\b", "couldn't"),
    (r"\byou are\b", "you're"), (r"\bwe are\b", "we're"), (r"\bthey are\b", "they're"), (r"\byou will\b", "you'll"),
    (r"\bwe will\b", "we'll"), (r"\bthey will\b", "they'll"), (r"\byou have\b(?= (?:been|got|never|already|just))", "you've"),
    (r"\bwe have\b(?= (?:been|got|never|already|just))", "we've"), (r"\byou would\b", "you'd"),
    (r"\bit is\b", "it's"), (r"\bthat is\b", "that's"), (r"\bthere is\b", "there's"), (r"\bwhat is\b", "what's"),
    (r"\bI am\b", "I'm"), (r"\blet us\b", "let's"),
]
_ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
         "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"]
_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
_DOMAIN = re.compile(r"\b(?:https?://)?(?:www\.)?([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*?)\.(com|org|net|io|co|app|ai|dev|shop|store|example)\b(/\S*)?")


def number_words(n: int) -> str:
    if n < 0:
        return "minus " + number_words(-n)
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + (" " + _ONES[n % 10] if n % 10 else "")
    if n < 1000:
        return _ONES[n // 100] + " hundred" + (" and " + number_words(n % 100) if n % 100 else "")
    if n < 1_000_000:
        return number_words(n // 1000) + " thousand" + (" " + number_words(n % 1000) if n % 1000 else "")
    return str(n)


def spoken_forms(text: str, pronunciations: dict | None = None, product_name: str = "") -> str:
    """The sentence as a person would say it. The captions keep the script's own spelling; only the voice gets this."""
    prons = {str(k).lower(): str(v) for k, v in (pronunciations or {}).items()}

    def say(word: str) -> str:
        return prons.get(word.lower(), word)

    # web addresses first: "lumavale.example" -> "Loo-ma-vale dot example", the label going through the pronunciation map
    def domain(m: re.Match) -> str:
        labels = [say(p) for p in m.group(1).split(".")]
        tail = (" slash " + " ".join(p for p in m.group(3).strip("/").split("/") if p)) if m.group(3) and m.group(3) != "/" else ""
        return " dot ".join(labels + [m.group(2)]) + tail
    text = _DOMAIN.sub(domain, text)
    for word, spoken in prons.items():                                   # then the brand words (whole words, any case)
        text = re.sub(rf"(?<![\w'-]){re.escape(word)}(?![\w'-])", spoken, text, flags=re.I)
    if not prons:                                                         # no kit entry: an invented ALL-CAPS brand word is a word
        for tok in re.findall(r"\b[A-Z]{4,}\b", product_name or ""):
            text = re.sub(rf"\b{tok}\b", tok.capitalize(), text)
    text = re.sub(r"(\d+)\+", lambda m: "more than " + number_words(int(m.group(1))), text)
    text = re.sub(r"(?<![\w.])(\d{1,6})(?![\w.])", lambda m: number_words(int(m.group(1))), text)
    text = text.replace("&", " and ")
    text = re.sub(r"(?<=\w)-(?=\w)", " ", text)                          # before-and-after -> before and after
    for pat, rep in _CONTRACTIONS:
        text = re.sub(pat, lambda m, r=rep: r[0].upper() + r[1:] if m.group(0)[:1].isupper() else r, text, flags=re.I)
    return re.sub(r"\s+", " ", text).strip()


def split_sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])", text.strip())
    return [p.strip() for p in parts if p.strip()]


def key_word(sentence: str, explicit: str | None = None) -> str | None:
    """The word of a hook that carries the stress: the kit's or script's own pick, else the longest content word
    (ties: the later one, because English puts its main accent late in a phrase). Never the first word (usually a verb)."""
    words = re.findall(r"[A-Za-z][A-Za-z'-]*", sentence)
    if explicit:
        for w in words:
            if w.lower() == explicit.lower():
                return w
    cands = [w for i, w in enumerate(words) if i > 0 and w.lower() not in _STOP and len(w) > 3]
    if not cands:
        return None
    best = max(len(w) for w in cands)
    return [w for w in cands if len(w) >= best - 1][-1] if len(cands) > 1 else cands[0]


@dataclass
class Unit:
    """One sentence to synthesise."""
    text: str                    # spoken form (what the model is given)
    raw: str                     # the script's sentence
    beat: str
    index: int
    energy: float                # 0 calm .. 1 bright
    pace: float                  # relative speaking rate (1.0 = the model's own)
    pause_before_ms: int         # silence before this unit (0 for the first)
    first_in_beat: bool = False
    last_in_beat: bool = False
    emphasis: str | None = None  # the word to stress, if any

    def as_dict(self) -> dict:
        return {k: getattr(self, k) for k in ("text", "raw", "beat", "index", "energy", "pace", "pause_before_ms", "emphasis")}


@dataclass
class Reading:
    """The whole script, directed."""
    units: list[Unit] = field(default_factory=list)
    brand_notes: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return " ".join(u.text for u in self.units)

    def describe(self) -> str:
        beats = []
        for u in self.units:
            if u.first_in_beat:
                beats.append(u.beat)
        gaps = sorted({u.pause_before_ms for u in self.units if u.pause_before_ms})
        return (f"{len(self.units)} sentences in {len(beats)} beats ({', '.join(beats)}); pauses {gaps} ms; "
                f"hook stress on {next((u.emphasis for u in self.units if u.emphasis), 'none')}")


def _beats(script: dict) -> list[tuple[str, str]]:
    shots = [s for s in (script.get("shots") or []) if str(s.get("line", "")).strip()]
    if not shots:
        return [("hook", str(script.get("body", "")).strip())]
    out = []
    for i, s in enumerate(shots):
        name = str(s.get("beat") or ("hook" if i == 0 else "cta" if i == len(shots) - 1 else "point")).lower()
        out.append((name if name in BEAT_ENERGY else "point", str(s["line"]).strip()))
    return out


def direct(script: dict, *, pronunciations: dict | None = None, product_name: str = "", emphasis: str | None = None) -> Reading:
    """script: {"shots": [{"beat", "line"}], "body"} (the scripts stage's row) -> a directed Reading."""
    units: list[Unit] = []
    beats = _beats(script)
    for bi, (beat, line) in enumerate(beats):
        sentences = split_sentences(line) or [line]
        for si, raw in enumerate(sentences):
            if raw[-1] not in ".!?":
                raw += "."
            if not units:
                gap = 0
            elif si > 0:
                gap = SENTENCE_GAP_MS
            else:
                prev_beat = units[-1].beat
                gap = AFTER_HOOK_GAP_MS if prev_beat == "hook" else BEFORE_CTA_GAP_MS if beat == "cta" else BEAT_GAP_MS
            stress = key_word(raw, emphasis) if beat == "hook" and si == 0 else None
            units.append(Unit(text=spoken_forms(raw, pronunciations, product_name), raw=raw, beat=beat, index=len(units),
                              energy=BEAT_ENERGY[beat], pace=BEAT_PACE[beat], pause_before_ms=gap,
                              first_in_beat=si == 0, last_in_beat=si == len(sentences) - 1, emphasis=stress))
    notes = [f"{k} read as {v}" for k, v in (pronunciations or {}).items()]
    return Reading(units, notes)


def direct_text(text: str, *, beat: str = "hook", pronunciations: dict | None = None, product_name: str = "") -> Reading:
    """A free line (an alternative hook read): the same treatment, as one beat."""
    return direct({"shots": [{"beat": beat, "line": text}], "body": text}, pronunciations=pronunciations, product_name=product_name)


def fit_pauses(reading: Reading, speech_s: float, window: tuple[float, float]) -> float:
    """Scale factor for the pauses so that speech plus pauses lands inside `window` seconds (0.6 .. 1.5 at most)."""
    pauses = sum(u.pause_before_ms for u in reading.units) / 1000.0
    if pauses <= 0:
        return 1.0
    total = speech_s + pauses
    lo, hi = window
    if total > hi:
        return max(0.6, (hi - speech_s) / pauses)
    if total < lo:
        return min(1.5, (lo - speech_s) / pauses)
    return 1.0
