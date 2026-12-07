"""Sound-meta spans: extract, classify, and strip sound directions from speech.

Authors write sound directions in the middle of the prose:

    *the floorboards creak overhead*
    (thunder rolls in the distance)
    [a gunshot echoes]

These describe SOUNDS, not speech. The narrator must not read them aloud - the
sound design generator renders them as an actual audio moment instead.

This module is the DETERMINISTIC half of that contract: it finds candidate
spans and removes approved ones from the SPOKEN text. Classification (is
"*really*" emphasis, or is "*bang*" a sound?) is the sound-design planner's
job - see sound_design_planner.py - because a regex cannot tell the two apart,
and getting it wrong either reads gibberish aloud or deletes a real sentence.

Stripping only ever changes the SPOKEN text. Cards, captions and SRT are built
from the source text, so the viewer still reads what the author wrote:

    spoken  -> "He froze in place."            (the *bang* removed, sound plays)
    display -> "He froze in place. *bang*"     (card text unchanged)

A paragraph whose ENTIRE spoken text is meta ("*bang* *crash*") becomes a
silence beat: the engine refuses empty text, and the paragraph still needs a
measurable duration for its card, so a short silence WAV is written instead
and the planner anchors the generated sound at that paragraph.
"""
from __future__ import annotations

import re

# Candidate shapes. Delimiters must match (a backref), the inner text must
# carry at least two characters, and runs longer than 120 characters are prose
# that merely happens to start with punctuation - not a sound cue.
_ASTERISK_RE = re.compile(r"(\*{1,3})(?=\S)([^*\n]{2,120}?)(?<=\S)\1")
_PAREN_RE = re.compile(r"\(([^()\n]{2,120})\)")
_BRACKET_RE = re.compile(r"\[([^\[\]\n]{2,120})\]")

# A bracket span immediately followed by "(" or "[" is markdown link syntax
# ([text](url) or [text][ref]), not a sound direction.
_LINK_TAIL_RE = re.compile(r"^\s*[\(\[:]")

# Words that read aloud as VOCALISATIONS, not sound effects. Higgs turns these
# into inline vocal events from the prose cues, and removing them from the
# speech would delete the performance, not the noise. Kept even when written
# in brackets/asterisks.
_VOCAL_WORDS = {
    "laugh", "laughs", "laughing", "laughter", "chuckle", "chuckles",
    "chuckling", "giggle", "giggles", "giggling", "sigh", "sighs", "sighing",
    "sob", "sobs", "sobbing", "cry", "cries", "crying", "sniff", "sniffs",
    "sniffle", "sniffles", "gasp", "gasps", "gasping", "groan", "groans",
    "groaning", "moan", "moans", "moaning", "whisper", "whispers",
    "whispering", "scream", "screams", "screaming", "yell", "yells",
    "yelling", "shout", "shouts", "shouting", "mumble", "mumbles",
    "mumbling", "murmur", "murmurs", "murmuring", "stammer", "stammers",
    "clears throat", "cough", "coughs", "coughing", "sneeze", "sneezes",
    "hiccup", "hiccups", "burp", "burps", "yawn", "yawns", "pant", "pants",
    "panting", "heavy breathing", "breathing heavily", "breath", "breathes",
    "breathing", "gulp", "gulps", "swallow", "swallows", "hum", "hums",
    "humming", "sing", "sings", "singing", "whimper", "whimpers", "whining",
    "wheeze", "wheezes", "wheezing",
}

# Single tokens that are almost always the sound itself (onomatopoeia and
# foley nouns). A span that is exactly one of these is classified
# deterministically as a sound, with a clean AudioGen prompt built from it.
# Multi-word spans always go to the LLM: "*the rain was loud that night*" is
# prose, and only the model can tell it apart from "*rain hammers the roof*".
_ONOMATOPOEIA = {
    "bang", "bang!", "crash", "crash!", "thud", "thump", "thump!", "knock",
    "knock knock", "knocking", "creak", "creaks", "creaking", "slam", "slams",
    "boom", "clang", "clatter", "clank", "rattle", "rattling", "clink",
    "crack", "crackle", "snap", "whoosh", "swoosh", "swish", "rustle",
    "rustling", "scrape", "scraping", "scratch", "scritch", "scratching",
    "shatter", "shatters", "shattering", "smash", "smash!", "ring", "rings",
    "ringing", "beep", "beeps", "beeping", "buzz", "buzzer", "alarm",
    "siren", "sirens", "scream!", "screech", "screeching", "shriek",
    "howl", "howls", "howling", "growl", "growling", "snarl", "hiss",
    "hissing", "whistle", "whistling", "splash", "splashing", "drip",
    "dripping", "drops", "footsteps", "knocks", "rumble", "rumbling",
    "roar", "roaring", "thunder", "thunderclap", "lightning", "rain",
    "bark", "barking", "meow", "screech!", "caw", "cawing", "chirp",
    "chirping", "buzzing", "ticking", "tick tock", "chime", "chimes",
    "gong", "pop", "pops", "pop!", "fizz", "fizzing", "gurgle", "gurgling",
    "slurp", "squelch", "squelching", "squelch!", "clunk", "clunk!",
    "click", "clicks", "click!", "clack", "clacking", "ding", "dings",
    "ding!", "dong", "squeak", "squeaks", "squeaking", "squeal",
    "squelching!", "wail", "wailing", "shuffling", "slam!", "thud!",
    "thump thump", "ka-chunk", "whir", "whirring", "hummmmm", "vroom",
    "engine", "engines", "motor", "helicopter", "gunshot", "gunshots",
    "gunfire", "explosion", "explosions", "fireworks", "crackling", "fire",
    "wind", "storm", "thunderstorm", "earthquake", "flood", "static",
    "whitenoise", "white noise", "radio static", "feedback", "crack of thunder",
}

# Explicit "this is an effect" prefixes: "(sound effect: door slams)".
_EXPLICIT_PREFIX_RE = re.compile(
    r"^\s*(?:sound\s*effect[s]?|sound|sfx|foley|effect[s]?|audio)\s*[:\-]\s*(.+)$",
    re.IGNORECASE)

# Delimiter kind -> label used in the plan records.
KIND_ASTERISK = "asterisk"
KIND_PAREN = "paren"
KIND_BRACKET = "bracket"


class MetaSpan:
    """One candidate span found in a paragraph of story text."""

    __slots__ = ("index", "kind", "raw", "inner", "start", "end")

    def __init__(self, index: int, kind: str, raw: str, inner: str, start: int, end: int):
        self.index = index          # 1-based order of appearance in the paragraph
        self.kind = kind            # asterisk | paren | bracket
        self.raw = raw              # the exact substring incl. delimiters
        self.inner = inner          # text between the delimiters
        self.start = start          # offset of `raw` in the paragraph
        self.end = end              # offset just past `raw`

    def as_dict(self) -> dict:
        return {"index": self.index, "kind": self.kind, "raw": self.raw,
                "inner": self.inner}


def _clean_inner(inner: str) -> str:
    text = re.sub(r"\s+", " ", inner).strip(" \t:,-;.!?")
    # An asterisk span around a parenthetical ("*(sound effect: door slams)*")
    # leaves the parens in the inner text; strip one wrapping pair so the
    # explicit-marker rule and the prompt builder see the bare phrase.
    if len(text) > 2 and text[0] in "([" and text[-1] in ")]":
        text = text[1:-1].strip()
    return text


def extract_candidates(text: str) -> list[MetaSpan]:
    """All candidate spans in `text`, ordered, overlaps removed (first wins).

    Overlap cannot happen between the three regexes in practice (different
    delimiters), but nested emphasis ("***very loud bang***") produces an outer
    and an inner match; the outer wins because it opens first, and the inner is
    skipped by the overlap check.
    """
    found: list[tuple[int, int, str, str, str]] = []  # start, end, kind, raw, inner
    # Each regex names the group that carries the INNER text. The asterisk
    # pattern has the delimiters as group 1 and the inner text as group 2;
    # reading group 1 there made every asterisk span look like "*", which the
    # no-letters guard below then silently discarded - so `*bang*` never
    # reached the planner at all.
    for rx, kind, inner_group in (
            (_ASTERISK_RE, KIND_ASTERISK, 2),
            (_PAREN_RE, KIND_PAREN, 1),
            (_BRACKET_RE, KIND_BRACKET, 1)):
        for m in rx.finditer(text):
            raw = m.group(0)
            inner = m.group(inner_group) if m.lastindex else raw
            found.append((m.start(), m.end(), kind, raw, inner))
    found.sort(key=lambda x: (x[0], -(x[1] - x[0])))
    spans: list[MetaSpan] = []
    last_end = -1
    for start, end, kind, raw, inner in found:
        if start < last_end:
            continue
        # Markdown link syntax is not a sound direction.
        if kind == KIND_BRACKET and _LINK_TAIL_RE.match(text[end:end + 3] or ""):
            continue
        # A span with no letters at all (dividers, ellipses, "***") is pure
        # formatting; the TTS layout pass already removes it.
        if not re.search(r"[A-Za-z]", inner):
            continue
        # URL-ish parens/brackets are link residue, never sound directions.
        if re.match(r"^\s*(?:https?:|www\.)|\.(?:com|org|net|au|io|gg|tv)(?:/|$)",
                    inner, re.I):
            continue
        spans.append(MetaSpan(len(spans) + 1, kind, raw, inner, start, end))
        last_end = end
    return spans


def deterministic_decision(span: MetaSpan) -> dict | None:
    """A confident classification without the LLM, or None to defer.

    Returns {"decision": "sound"|"keep", "prompt": str|None, "source": str}.
    Only two cases are decided here:

    * explicit markers ("sound effect: ...", "sfx: ...") -> sound
    * vocalisations ("(laughs)", "*sighs*") -> keep (Higgs performs them)
    * single-token onomatopoeia/foley ("*bang*", "(knock knock)") -> sound

    Everything else defers: multi-word spans need the model to judge, because
    sentence fragments like "*that damn adhesive never sticks.*" are emphasis
    and "*chains rattle somewhere below*" is a sound.
    """
    inner = _clean_inner(span.inner)
    low = inner.lower()
    m = _EXPLICIT_PREFIX_RE.match(inner)
    if m:
        desc = _clean_inner(m.group(1))
        return {"decision": "sound", "prompt": desc or "ambient sound effect",
                "source": "explicit-marker"}
    if low in _VOCAL_WORDS:
        return {"decision": "keep", "prompt": None, "source": "vocal-word"}
    # Part/chapter headers in the source ("*Part 7 - Home*") are spoken
    # segmentation, not sounds - pinned here so the LLM cannot remove them.
    if re.match(r"^(?:part|chapter|epilogue|prologue|ep\.?)\b", low):
        return {"decision": "keep", "prompt": None, "source": "header"}
    if low in _ONOMATOPOEIA:
        return {"decision": "sound", "prompt": _sound_prompt(inner),
                "source": "onomatopoeia"}
    return None


def _sound_prompt(inner: str) -> str:
    """A clean AudioGen prompt from a short cue phrase.

    AudioGen responds to descriptive phrases ("wooden door creaking open
    slowly"), not labels; keep the author's words and just normalise them.
    """
    text = _clean_inner(inner).lower()
    text = re.sub(r"[^a-z0-9!?',\- ]+", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:100] or "ambient sound effect"


def strip_spans(paragraph: str, approved: set[str]) -> tuple[str, list[str]]:
    """Remove approved span RAW strings from `paragraph`.

    Returns (stripped_text, removed_raw_list). Matching is exact first, then
    whitespace-tolerant (the paragraph has been through normalisation between
    planning and synthesis, which can collapse spaces inside a span). Removal
    happens longest-first so a span inside another cannot leave fragments.
    """
    removed: list[str] = []
    text = paragraph
    for raw in sorted(approved, key=len, reverse=True):
        if not raw or raw not in text:
            # Whitespace-tolerant retry: escape the raw and allow any run of
            # spaces/tabs at each gap between its tokens.
            tokens = raw.split()
            if len(tokens) < 2:
                continue
            pattern = re.compile(r"\s*".join(re.escape(t) for t in tokens))
            m = pattern.search(text)
            if not m:
                continue
            text = text[:m.start()] + " " + text[m.end():]
            removed.append(m.group(0))
            continue
        text = text.replace(raw, " ")
        removed.append(raw)
    if not removed:
        return paragraph, []
    # Tidy the seam: collapse the doubled spaces the removals leave and pull
    # stray spaces back off adjacent punctuation. Never touch real line
    # breaks (there are none inside a paragraph block).
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    text = re.sub(r"\(\s*\)|\[\s*\]", " ", text)  # emptied delimiters
    text = re.sub(r"[ \t]{2,}", " ", text).strip()
    return text, removed


def classify_passages_with_llm(spans: list[MetaSpan], paragraph: str, context: str = "") -> list[dict]:
    """Classify bracketed/parenthetical spans as keep, stage_direction, or information."""
    if not spans:
        return []
    import json
    from local_llm import text as llm_text
    items=[{"id":s.index,"raw":s.raw,"inner":s.inner,"kind":s.kind} for s in spans]
    prompt=("Classify each marked span using its full source paragraph. JSON array only. "
            "Kinds: stage_direction (delivery/performance instruction not spoken), "
            "information (genuine story facts spoken aloud), keep (vocalization, emphasis, heading, unclear). "
            "Never classify quoted phrases as stage direction. Preserve all factual content. "
            f"Context: {context[:1500]}\nParagraph: {paragraph}\nSpans: {json.dumps(items,ensure_ascii=False)}\n"
            "Return [{id,kind,voice_style,reason}] for every id.")
    try:
        result=json.loads(llm_text(prompt,max_tokens=1200,temperature=0.0,timeout=30))
        if not isinstance(result,list): raise ValueError("not a JSON array")
        by_id={int(x["id"]):x for x in result if isinstance(x,dict) and "id" in x}
        out=[]
        for span in spans:
            item=by_id.get(span.index,{})
            kind=item.get("kind")
            if kind not in {"stage_direction","information","keep"}:
                kind="keep"
            out.append({"id":span.index,"raw":span.raw,"kind":kind,
                        "voice_style":str(item.get("voice_style") or "").strip(),
                        "reason":str(item.get("reason") or "")})
        return out
    except Exception:
        return [{"id":s.index,"raw":s.raw,"kind":"keep","voice_style":"",
                 "reason":"classification unavailable; preserve exact text"} for s in spans]
def is_effectively_empty(text: str) -> bool:
    """True when the text has nothing left worth speaking."""
    cleaned = re.sub(r"[^A-Za-z0-9]+", "", text or "")
    return len(cleaned) < 2
