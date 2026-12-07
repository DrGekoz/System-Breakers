#!/usr/bin/env python
"""
Breeze emotion/expression tagger — shared by every video pipeline.

Inserts Breeze-TTS-2 vocal-event tags into narration text on a per-paragraph
basis through the managed Bonsai lane (default bonsai-27b-q1_0 at the 12K
pipeline endpoint).

Breeze vocal events are inline round-bracket tags, e.g.:

    reliable : (laugh) (sigh) (cough) (clears throat) (gasp) (yawn) (whispers)
    free-form: (whispering) (nervous chuckle) (shaky breath) ...   -- often work

They only fire reliably at cfg_scale 2-3 (the shim runs 2.0).

HOW IT WORKS (and why)
----------------------
A 4B model asked to rewrite a paragraph WILL silently drop or reword clauses
(observed: "the way old houses do" deleted). So the model is never allowed to
rewrite narration. Instead it returns only a PLACEMENT PLAN — a list of
{tag, before-anchor} pairs — and this module inserts the tags into the original
string itself. Word-for-word preservation is therefore guaranteed by
construction, not by validation.

Each paragraph gets N tagged VARIANTS (default 3) from a SINGLE model call, each
using different tags and different anchors. Callers can take one, or rotate them
across paragraphs so consecutive paragraphs never repeat the same delivery.
`tag_paragraphs()` rotates automatically.

Every failure path returns the ORIGINAL text — narration is never lost.
Results are cached by (text, style, model, n, tag budget) so re-runs are free.

Public API:
    tag_paragraph(text, style="story", context="", index=0) -> str
    tag_paragraph_variants(text, style="story", context="", n=3) -> list[str]
    tag_paragraphs(list_of_paras, style="story") -> list[str]   # auto-rotates
    tag_episode_md(text, style="story") -> str                  # for .md scripts
    available_tags() -> dict
"""

from __future__ import annotations

import hashlib
import json
import os
import random
import re
import sys
import threading
import time
import urllib.request
from pathlib import Path

_PARENT = Path(__file__).resolve().parent
if str(_PARENT) not in sys.path:
    sys.path.insert(0, str(_PARENT))
from local_llm import is_bonsai as _local_llm_is_bonsai, text as _local_llm_text

# The tagging lane targets the ONE local Gemma 4 uncensored llama.cpp server (:8083).
# It used to point at :8081 and call it LM Studio; LM Studio is retired (Joe, 2026-12-07).
LOCAL_GEMMA_URL = os.environ.get("BREEZE_EMOTION_URL", "http://127.0.0.1:8083/v1/chat/completions")
LM_STUDIO_URL = LOCAL_GEMMA_URL  # historical name used throughout this module

# All :8081 traffic goes through the shared Bonsai queue (bonsai_queue.py) so
# concurrent pipelines and agents queue for the single slot instead of racing it.
# Non-Bonsai URLs and short liveness probes pass straight through untouched.
try:  # pragma: no cover - optional integration
    from bonsai_queue import queued_urlopen as _queued_urlopen
except Exception:  # queue unavailable: never block generation
    def _queued_urlopen(request, timeout=420.0, **kwargs):
        import urllib.request as _urllib
        return _urllib.urlopen(request, timeout=timeout)

LM_MODEL = os.environ.get("BREEZE_EMOTION_MODEL", "bonsai-27b-q1_0")
TIMEOUT = float(os.environ.get("BREEZE_EMOTION_TIMEOUT", "120"))
ENABLED = os.environ.get("BREEZE_EMOTION_TAGS", "1") not in ("0", "false", "False", "")
MAX_TAGS_PER_PARA = int(os.environ.get("BREEZE_EMOTION_MAX_TAGS", "7"))
MIN_TAGS_PER_PARA = int(os.environ.get("BREEZE_EMOTION_MIN_TAGS", "3"))
N_VARIANTS = int(os.environ.get("BREEZE_EMOTION_VARIANTS", "3"))
TEMPERATURE = float(os.environ.get("BREEZE_EMOTION_TEMPERATURE", "0.8"))

CACHE_PATH = os.environ.get(
    "BREEZE_EMOTION_CACHE",
    os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "breeze_cache", "emotion_tags.json"
    ),
)
os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)

_cache_lock = threading.Lock()
try:
    with open(CACHE_PATH, encoding="utf-8") as _fh:
        CACHE: dict[str, list] = json.load(_fh)
except Exception:
    CACHE = {}

# ---------------------------------------------------------------- vocabulary
RELIABLE_TAGS = [
    "laugh", "chuckle", "giggle", "sigh", "gasp", "groan",
    "cough", "sniffle", "yawn", "clears throat", "whispers",
]
EXTRA_TAGS = [
    "nervous chuckle", "nervous laugh", "soft laugh", "dry laugh", "bitter laugh",
    "shaky breath", "breath", "exhale", "inhale", "sharp intake of breath",
    "swallow", "trembling", "whispering", "shaky whisper", "muttered",
    "long pause", "under breath", "voice cracking", "steadying breath",
    # loud delivery, driven by the narration's own verbs (yelled/screamed/shouted).
    # Only registers with an open vocabulary may use these; the soft registers
    # (meditation/whisper/documentary) block them by table, and a blocked cue
    # simply leaves its sentence untagged instead of making the reader shout.
    "yelling", "shouting", "screaming", "hissing",
]
_ALLOWED = {t.lower() for t in RELIABLE_TAGS + EXTRA_TAGS}

# Hard per-register restrictions. A style brief alone is not enough: a 4B model
# will still reach for "muttered" or "soft laugh" in a sleep meditation when only
# asked politely. None means the full vocabulary is permitted.
REGISTER_TAGS = {
    "meditation": {
        "sigh", "breath", "exhale", "inhale", "long pause",
        "steadying breath", "whispers", "whispering", "swallow",
    },
    "whisper": {
        "whispers", "whispering", "shaky whisper", "breath", "shaky breath",
        "exhale", "inhale", "long pause", "swallow",
    },
    "documentary": {
        "clears throat", "sigh", "long pause", "breath", "swallow",
        "chuckle", "soft laugh",
    },
    "lore": None,
    "story": None,
    "horror": None,
    "debate": None,
    "comments": None,
    # GEKZ Radio: an up-tempo news broadcast read. Delight and surprise are
    # allowed; nothing mournful, breathy or whispered belongs in a news block.
    "excited": {
        "laugh", "chuckle", "soft laugh", "dry laugh", "gasp",
        "clears throat", "breath", "exhale", "sigh",
    },
}


def allowed_for(style: str) -> set:
    """Tag vocabulary permitted for a register (falls back to everything)."""
    return REGISTER_TAGS.get(style) or _ALLOWED

# Styles bias which tags the model reaches for. No sample prose anywhere.
STYLE_BRIEF = {
    "story": (
        "A first-person true-story/horror narration read aloud to a viewer. "
        "Tension, dread and dry dark humour. Lean on whispers, shaky breath and "
        "swallows for the frightening beats, and dry laughs for the wry ones. "
        "Never campy, never theatrical."
    ),
    "horror": (
        "A quiet horror narration. Build dread rather than shout it. Favour "
        "whispers, shaky breath, sharp intakes of breath, swallows and gasps. "
        "Keep everything restrained and unsettling."
    ),
    "lore": (
        "Mythic fantasy lore narration read like a dark storybook. Formal and "
        "weighty. Favour sighs, low chuckles, gasps, clears-throat beats and long pauses."
    ),
    "debate": (
        "A comedic political-debate show. Characters are loud, petty and "
        "argumentative. Favour laughs, chuckles, groans, gasps and sighs. "
        "Energetic and bickering, but not cartoonish."
    ),
    "meditation": (
        "A calm guided sleep meditation. Extremely gentle and slow. Favour long "
        "sighs, soft breaths, exhales and long pauses. Never laughs, gasps or "
        "anything startling."
    ),
    "documentary": (
        "An investigative documentary voiceover. Measured and serious. Favour "
        "sighs, breaths, clears-throat beats and long pauses. Do not over-perform."
    ),
    "whisper": (
        "A quiet late-night whisper meant to soothe the listener. Only very soft "
        "breaths, sighs, swallows and long pauses."
    ),
    "comments": (
        "Reddit comment replies read aloud: a mix of sincere, funny and unhinged "
        "replies. Favour chuckles, dry laughs, groans and sighs. Light and "
        "reactive, but keep the words themselves untouched."
    ),
    "excited": (
        "A high-energy daily technology news broadcast. Upbeat, brisk and "
        "confident - a host who is genuinely thrilled by the story. Favour "
        "laughs, chuckles, gasps and the odd breath for the big reveals. "
        "Never shout, never whisper, never mournful."
    ),
}

SYSTEM_PROMPT = """You choose where TTS vocal-event tags go inside ONE paragraph of narration.

You do NOT rewrite the paragraph. You only choose tag placements.

Reply with JSON only, in exactly this shape:

{"variants":[{"tags":[{"tag":"sigh","before":"Anchor words"}]},{"tags":[...]},{"tags":[...]}]}

RULES:
1. Produce exactly __N__ variants in the "variants" array.
2. Every entry needs "tag" and "before".
   * "tag"  = one tag from the vocabulary below, WITHOUT brackets.
   * "before" = a SHORT exact snippet of 2 to 5 consecutive words copied character-for-character from the paragraph. The tag is inserted immediately before those words.
3. Each variant must contain EXACTLY __TARGET__ tag entries. Never fewer than __MIN__ and never more than __MAX__. If the paragraph is short, use fewer — never pad.
4. Every "before" snippet MUST be the OPENING words of a sentence. The tag lands before that sentence begins. A snippet taken from the middle of a sentence is INVALID and will be discarded.
5. NEVER put a tag on the final sentence of the paragraph. That sentence must be left completely clean, so the delivery finishes intact instead of being cut off.
6. Use at most ONE tag per sentence.
7. Spread the tags across the paragraph. Do not bunch them at the start.
8. The __N__ variants must genuinely DIFFER: different tags, different counts, different anchors.
9. Every "before" snippet MUST appear verbatim in the paragraph. Copy it exactly.
10. No other text. No markdown fences. No comments. JSON only.

TAG VOCABULARY (use only these):
reliable: __VOCAB__
Any tag outside this list is invalid for this piece.

STYLE DIRECTION:
__STYLE__"""

# ---------------------------------------------------------------- helpers
_TAG_RE = re.compile(r"\(([^()]{1,40})\)")
_WS_RE = re.compile(r"\s+")
_WORD_RE = re.compile(r"[a-z0-9']+")


def available_tags() -> dict:
    return {
        "reliable": list(RELIABLE_TAGS),
        "accepted": list(EXTRA_TAGS),
        "min": MIN_TAGS_PER_PARA,
        "max": MAX_TAGS_PER_PARA,
        "variants": N_VARIANTS,
    }


def _norm(s: str) -> str:
    return _WS_RE.sub(" ", s).strip()


def _words(s: str) -> list[str]:
    return _WORD_RE.findall(s.lower())


def tags_in(s: str) -> list[str]:
    return [t.lower() for t in _TAG_RE.findall(s)]


def _chat(messages: list[dict], temperature: float, max_tokens: int = 1600) -> str:
    if _local_llm_is_bonsai():
        return _local_llm_text(messages, max_tokens=max_tokens,
                               temperature=temperature, timeout=max(TIMEOUT, 420))
    payload = json.dumps({
        "model": LM_MODEL,
        "messages": messages,
        "temperature": temperature,
        "top_p": 0.95,
        "max_tokens": max_tokens,
        "stream": False,
    }).encode()
    req = urllib.request.Request(
        LM_STUDIO_URL, data=payload, headers={"Content-Type": "application/json"}
    )
    with _queued_urlopen(req, timeout=TIMEOUT) as resp:
        data = json.loads(resp.read().decode())
    return (data["choices"][0]["message"]["content"] or "").strip()


def _cache_key(text: str, style: str, n: int) -> str:
    return hashlib.sha256(
        f"{style}\x00{LM_MODEL}\x00{n}\x00{MIN_TAGS_PER_PARA}\x00{MAX_TAGS_PER_PARA}\x00{text}".encode()
    ).hexdigest()


def _save_cache() -> None:
    tmp = CACHE_PATH + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(CACHE, fh, indent=0)
        os.replace(tmp, CACHE_PATH)
    except Exception:
        pass


def lm_available() -> bool:
    try:
        req = urllib.request.Request(LM_STUDIO_URL.replace("/chat/completions", "/models"))
        with _queued_urlopen(req, timeout=6) as resp:
            return resp.status == 200
    except Exception:
        return False


def _extract_json(raw: str):
    """Pull the first JSON object out of a model reply, tolerating fences/prose."""
    s = raw.strip()
    s = re.sub(r"^```(?:json)?\s*", "", s)
    s = re.sub(r"\s*```$", "", s)
    start = s.find("{")
    if start < 0:
        return None
    depth = 0
    for i in range(start, len(s)):
        if s[i] == "{":
            depth += 1
        elif s[i] == "}":
            depth -= 1
            if depth == 0:
                try:
                    return json.loads(s[start:i + 1])
                except Exception:
                    return None
    return None


_SENT_END = ".!?\u2026"
_SENT_CONNECT = ",;:\u2014\u2013-"
_CLOSERS = "\"\u201d\u2019')]"


def _is_sentence_start(text: str, pos: int) -> bool:
    """True when text[pos] begins a sentence (or the very start of the text)."""
    if pos == 0:
        return True
    i = pos - 1
    while i >= 0 and text[i] in " \t\n\r":
        i -= 1
    if i < 0:
        return True
    while i >= 0 and text[i] in _CLOSERS:
        i -= 1
    return i >= 0 and text[i] in _SENT_END


def _is_opening_quote(text: str, i: int) -> bool:
    """True when text[i] is a quote that OPENS speech (followed by a letter)."""
    if text[i] not in "\"\u201c":
        return False
    j = i + 1
    return j < len(text) and (text[j].isalnum() or text[j] in "\"\u201c")


def _sentence_bounds(text: str) -> list[int]:
    """0-based offsets where each sentence starts."""
    starts = [0]
    for idx, ch in enumerate(text):
        if ch in _SENT_END:
            j = idx + 1
            # walk over whitespace and closing punctuation, but STOP at an opening
            # quote: the quote belongs to the sentence it opens, and swallowing it
            # makes the previous sentence look like it contains dialogue.
            while j < len(text) and (
                text[j] in " \t\n\r"
                or (text[j] in _CLOSERS and not _is_opening_quote(text, j))
            ):
                j += 1
            # '"Here I am.", he whispered.' — the punctuation right after a closing
            # quote continues the SAME sentence, so a new one must not start on it.
            # Without this the following sentence begins on a comma, which is not a
            # place a tag may go and hides the attribution from the cue matcher.
            if j < len(text) and text[j] in _SENT_CONNECT:
                k = j + 1
                while k < len(text) and text[k] in " \t\n\r":
                    k += 1
                if k < len(text):
                    j = k
            if j < len(text) and (not starts or starts[-1] != j):
                starts.append(j)
    return starts


def _tag_budget(text: str) -> int:
    """How many tags a paragraph of this length can safely carry.

    Roughly one tag per ~110 characters: dense enough to be expressive, sparse
    enough that Breeze keeps tracking the words.
    """
    return max(1, min(MAX_TAGS_PER_PARA, round(len(text) / 110.0)))


def _legal_offsets(text: str, spans=None) -> tuple[set, set, list]:
    """Where a tag may legally be inserted: (sentence starts, quote starts, spans).

    Both sets exclude the paragraph's FINAL sentence — a tag in the closing sentence
    makes Breeze stop early and eat the last words.

    Quote starts count as legal because an opening quotation mark is a speech-act
    boundary: the delivery changes there, which is exactly what a tag is for. That
    matters for dialogue that does not begin its own sentence ("He stepped in, "get
    out of my house.""): the cue belongs to the spoken line, so the tag goes before
    the quote. Mid-CLAUSE insertion is still forbidden — that is what garbles words
    ("right up" invented before "until the handle").
    """
    spans = spans if spans is not None else _sentence_spans(text)
    if not spans:
        return set(), set(), []
    last_start = spans[-1][0]
    starts = {s for (s, _e) in spans[:-1]}
    quotes = set()
    for i, ch in enumerate(text):
        if ch not in "\"\u201c":
            continue
        if i >= last_start:
            continue
        # An opening quote runs straight into speech: the very next character is a
        # letter ("Who's there?"). A closing quote is followed by a space, a full
        # stop, or nothing — treating one of those as an opening would let a tag be
        # inserted between a sentence's final word and its closing quote.
        nxt = text[i + 1] if i + 1 < len(text) else ""
        opens = bool(nxt) and (nxt.isalnum() or nxt in "\"\u201c") and nxt not in ".,!?;:"
        k = i - 1
        while k >= 0 and text[k] in " \t\n\r":
            k -= 1
        after_break = k < 0 or text[k] in ",;:\u2014\u2013-\n"
        if opens or after_break:
            quotes.add(i)
    return starts, quotes, spans


def _apply_offsets(text: str, pairs, budget: int, restores=()) -> str | None:
    """Insert '(tag) ' at explicit offsets. One tag per sentence, budget capped.

    Word-for-word preservation is guaranteed: the original string is never rewritten,
    only sliced at the offsets. This is the single placement implementation — the
    anchor-based planner and the keyword engine both land here.

    `restores` are closing/reset tags: they do not consume the paragraph's expressive
    budget (a tag that hands the voice back is not an expressive tag), but they still
    obey legality, one-per-sentence, and never land next to another tag.
    """
    if not pairs and not restores:
        return None
    starts, quotes, spans = _legal_offsets(text)
    legal = starts | quotes
    span_bounds = list(spans)

    def span_index(pos: int) -> int:
        idx = 0
        for i, (s, _e) in enumerate(span_bounds):
            if s <= pos:
                idx = i
            else:
                break
        return idx

    seen_pos, seen_spans, kept = set(), set(), []
    for pos, tag in sorted(pairs, key=lambda x: x[0]):
        if pos not in legal or pos in seen_pos:
            continue
        si = span_index(pos)
        if si in seen_spans:            # one tag per sentence, so density stays sane
            continue
        seen_pos.add(pos)
        seen_spans.add(si)
        kept.append((pos, tag))
    kept = kept[:budget]

    used_pos = {p for p, _t in kept}
    used_spans = {span_index(p) for p, _t in kept}
    end_restores = []
    for pos, tag in sorted(restores, key=lambda x: x[0]):
        if pos >= len(text):            # closing tag after the last word
            end_restores.append(tag)
            continue
        if pos not in legal or pos in used_pos:
            continue
        si = span_index(pos)
        if si in used_spans:
            continue                    # that sentence already shifts the delivery
        used_pos.add(pos)
        used_spans.add(si)
        kept.append((pos, tag))

    if not kept and not end_restores:
        return None
    kept.sort(key=lambda x: x[0])

    out = text
    for pos, tag in reversed(kept):          # right-to-left keeps offsets valid
        out = out[:pos] + f"({tag}) " + out[pos:]
    for tag in end_restores:
        out = out.rstrip() + f" ({tag})"
    return out


def _apply_plan(text: str, tags: list[dict], allowed=None) -> str | None:
    """Insert '(tag) ' before a sentence start. Returns None if nothing inserted.

    Anchor-based entry point used by the LM tagger: each entry carries a `before`
    snippet that must be the OPENING words of a sentence (or of a line of dialogue),
    which is what pins the insertion to the start of a sentence rather than a point
    mid-clause.
    """
    allowed = allowed or _ALLOWED
    lowered = text.lower()
    pairs = []
    for entry in tags:
        if not isinstance(entry, dict):
            continue
        tag = str(entry.get("tag", "")).strip().strip("()").lower()
        anchor = str(entry.get("before", "")).strip()
        if tag not in allowed or not anchor:
            continue
        pos = lowered.find(anchor.lower())
        if pos >= 0:
            pairs.append((pos, tag))
    return _apply_offsets(text, pairs, _tag_budget(text))


def _variants_from_json(data, text: str, allowed=None) -> list[str]:
    """Valid variants, best-first.

    A variant must keep every original word and place its tags legally. We keep
    every variant that carries at least one tag: a single well-placed tag beats
    dropping the paragraph back to a flat read just because the model proposed
    the rest of its anchors mid-clause. Variants that meet the paragraph's
    density floor are returned ahead of the thinner ones.
    """
    allowed = allowed or _ALLOWED
    if not isinstance(data, dict):
        return []
    variants = data.get("variants")
    if not isinstance(variants, list):
        return []
    floor = max(1, min(MIN_TAGS_PER_PARA, _tag_budget(text),
                       max(1, len(_sentence_bounds(text)) - 1)))
    strong, weak, seen = [], [], set()
    for v in variants:
        tags = v.get("tags") if isinstance(v, dict) else None
        if not isinstance(tags, list):
            continue
        tagged = _apply_plan(text, tags, allowed=allowed)
        if not tagged or tagged == text:
            continue
        # Every original word must survive, in order.
        if _words(_TAG_RE.sub(" ", tagged)) != _words(text):
            continue
        if tagged in seen:
            continue
        seen.add(tagged)
        (strong if len(tags_in(tagged)) >= floor else weak).append(tagged)
    return strong + weak


# ---------------------------------------------------------------- keyword engine
# Which tagger runs. "keywords" (default) reads the delivery cues that are already
# IN the narration — "he whispered", "I sighed", "she yelled" — and tags the
# sentence they belong to. No model call, no invented emotion, deterministic.
# "lm" keeps the old LM Studio tagger, "auto" tries keywords and only falls back
# to the LM when the text carries no cue at all.
ENGINE = os.environ.get("BREEZE_EMOTION_ENGINE", "keywords").strip().lower()

# A tag on a line of dialogue colours everything after it until something changes the
# delivery back, so the narrator has to be handed their voice back once the quote ends
# (Joe: "the narration needs to go back to normal"). The reset is inserted at the next
# sentence start after the closing quote: if the paragraph already runs a narration tag,
# that same tag is re-applied (return to the established delivery), otherwise this one.
# Set it empty to disable closing tags entirely.
RESTORE_TAG = os.environ.get("BREEZE_EMOTION_RESTORE_TAG", "normal voice").strip().lower()
# If the only place to hand the voice back is the paragraph's final sentence, the
# closing tag is appended after the last word instead. The final sentence must stay
# clean (a tag inside it truncates the ending) but the words themselves are untouched
# by a tag that sits after them, so the delivery still returns to normal.
RESTORE_TRAILING = os.environ.get("BREEZE_EMOTION_RESTORE_TRAILING", "1").strip() not in (
    "0", "false", "False", ""
)

# Cue -> tag preference list, most specific rule first. The first rule that matches a
# sentence decides its tag; the first tag in its list that the REGISTER allows is used,
# and if none is allowed the sentence stays untagged (a wrong tag is worse than none:
# meditation/whisper/documentary registers forbid anything loud).
_CUE_RULES: list[tuple[re.Pattern, tuple[str, ...]]] = [
    (re.compile(r"\b(?:dry|bitter|nervous|soft|small)\s+(?:laugh\w*|chuckle\w*)", re.I),
     ("dry laugh", "bitter laugh", "nervous chuckle", "soft laugh", "chuckle")),
    (re.compile(r"\b(?:clear\w*|cleared)\s+(?:his|her|their|my|the)\s+throat", re.I),
     ("clears throat", "swallow")),
    (re.compile(r"\bwhisper\w*|\bunder\s+(?:his|her|their|my)\s+breath", re.I),
     ("whispers", "whispering", "shaky whisper")),
    (re.compile(r"\bhiss\w*|\bsnarl\w*|\bspit(?:ting)?\s+out", re.I),
     ("hissing", "muttered", "under breath")),
    (re.compile(r"\b(?:yell\w*|shout\w*|holler\w*|scream\w*|shriek\w*|screech\w*|bellow\w*|roar\w*)", re.I),
     ("yelling", "shouting", "screaming")),
    (re.compile(r"\b(?:sob\w*|whimper\w*|cried|cry(?:ing)?|tearful|voice\s+crack\w*)", re.I),
     ("voice cracking", "shaky breath")),
    (re.compile(r"\b(?:mutter\w*|mumble\w*|murmur\w*)", re.I), ("muttered", "under breath")),
    (re.compile(r"\b(?:chuckle\w*|giggle\w*|titter\w*|snicker\w*)", re.I),
     ("chuckle", "giggle", "soft laugh")),
    (re.compile(r"\blaugh\w*|\bsnort\w*", re.I), ("laugh", "soft laugh")),
    (re.compile(r"\b(?:groan\w*|moan\w*|growl\w*|grunt\w*)", re.I), ("groan",)),
    (re.compile(r"\bsigh\w*", re.I), ("sigh",)),
    (re.compile(r"\b(?:gasp\w*|sharp\s+intake\s+of\s+breath)", re.I),
     ("gasp", "sharp intake of breath")),
    (re.compile(r"\b(?:swallow\w*|gulp\w*)", re.I), ("swallow",)),
    (re.compile(r"\b(?:sniff\w*|sniffle\w*)", re.I), ("sniffle",)),
    (re.compile(r"\byawn\w*", re.I), ("yawn",)),
    (re.compile(r"\bcough\w*|\bwheez\w*", re.I), ("cough",)),
    (re.compile(r"\b(?:trembl\w*|shak\w*|quiver\w*|unsteady|shiver\w*)", re.I),
     ("trembling", "shaky breath")),
    (re.compile(r"\b(?:exhale\w*|let\s+out\s+a\s+breath|breath\w*\s+out)", re.I),
     ("exhale", "breath")),
    (re.compile(r"\b(?:inhale\w*|breath\w*\s+in|deep\s+breath)", re.I), ("inhale", "breath")),
    (re.compile(r"\b(?:long\s+pause|paused|silence|beat\s+of\s+silence)\b", re.I), ("long pause",)),
]

_QUOTE_CHARS = "\"\u201c\u201d\u2018\u2019'"
# Dialogue is double-quoted only. Single quotes are apostrophes ("don't", "I'd") and
# treating them as speech made half of the narration look like dialogue.
_DQ = "\"\u201c\u201d"
_SENT_END_CHARS = ".!?\u2026"
_SUBJECT_START = re.compile(
    r"^\s*(?:and\s+|then\s+|but\s+)?"
    r"(?:he|she|they|we|i|it|his|her|their|my|the\s+\w+|[A-Z][a-z]+)\b(?:\s+\w+)",
)
# A trailing attribution ("he whispered.", "she said.") is part of the dialogue block,
# not part of the narration that follows it.
_SPEECH_VERB = re.compile(
    r"\b(?:said|says|whisper\w*|yell\w*|shout\w*|scream\w*|mutter\w*|mumble\w*|murmur\w*"
    r"|hiss\w*|breathe\w*|answered|replied|asked|added|called|cried|snapped|growled"
    r"|laughed|chuckled|sighed|gasped|repeated|continued|began|started|whispered)\b",
    re.I,
)


def _is_attribution_fragment(frag: str) -> bool:
    """True for a short speech-verb fragment hung off a line of dialogue."""
    f = frag.strip()
    if not f or len(f) > 70:
        return False
    if any(ch in f for ch in _DQ):
        return False
    return bool(_SUBJECT_START.match(f)) and bool(_SPEECH_VERB.search(f))


def _sentence_spans(text: str) -> list[tuple[int, int]]:
    """(start, end) for every sentence, end exclusive and including its terminator."""
    starts = _sentence_bounds(text)
    spans = []
    for i, s in enumerate(starts):
        e = starts[i + 1] if i + 1 < len(starts) else len(text)
        spans.append((s, e))
    return spans


def _looks_like_attribution(sentence: str, previous: str | None) -> bool:
    """True for `he whispered.` following a line of dialogue.

    This is the case a per-sentence scan misses: naive sentence splitting cuts
    '\"Here I am.\", he whispered.' into '\"Here I am.\"' and 'he whispered.', so the cue
    ends up in a sentence that has no dialogue in it at all. The tag belongs on the
    line that was spoken, which is the sentence BEFORE this one.
    """
    if previous is None or len(sentence) > 90:
        return False
    if any(ch in sentence for ch in _DQ):
        return False          # the dialogue and the cue share a sentence
    if not _SUBJECT_START.match(sentence):
        return False          # not "he/she/name <verb>" shaped
    return any(ch in previous for ch in _DQ)


def keyword_variants(text: str, style: str = "story") -> list[str]:
    """Tag a paragraph from the delivery cues it already contains.

    Read per paragraph, resolved per sentence: a cue anywhere in the paragraph decides
    the tag, and the tag lands on the sentence (or the spoken line) it belongs to —
    at the start of the sentence, or at the start of the quoted dialogue when the cue
    describes speech. Nothing is invented and no word is ever changed: `_apply_offsets`
    owns the placement rules (sentence/quote starts only, never the closing sentence,
    one tag per sentence, length-budgeted).

    A paragraph with no cue is returned untouched — silence beats a fabricated sigh.
    """
    if not ENABLED or not text or not text.strip():
        return [text]
    allowed = allowed_for(style)
    _starts, quotes, spans = _legal_offsets(text)
    if len(spans) < 2:                      # nothing but the protected closing sentence
        return [text]

    def first_quote(span_i: int):
        s, e = spans[span_i]
        return next((i for i in range(s, e) if text[i] in "\"\u201c" and i in quotes), None)

    placements = []                          # (pos, tag, is_dialogue)
    for i, (s, e) in enumerate(spans):
        sentence = text[s:e]
        rule, match = None, None
        for pattern, tags in _CUE_RULES:
            m = pattern.search(sentence)
            if m:
                rule, match = tags, m
                break
        if rule is None:
            continue
        tag = next((t for t in rule if t in allowed), None)
        if tag is None:
            continue                        # register forbids this emotion: stay silent

        cue_at = s + match.start()
        quote = first_quote(i)
        dialogue = any(ch in sentence for ch in _DQ)
        if quote is not None and cue_at > quote:
            # the cue is inside the quoted words or trails them ("Get out," he yelled)
            pos = quote
        elif quote is None and i > 0 and _looks_like_attribution(
                sentence, text[spans[i - 1][0]:spans[i - 1][1]]):
            # attribution split off from its dialogue by sentence splitting
            # ('"Here I am.", he whispered.') — the tag belongs on the spoken line
            prev_quote = first_quote(i - 1)
            pos = prev_quote if prev_quote is not None else spans[i - 1][0]
            dialogue = True
        else:
            pos = s                         # narration cue: tag the sentence it is in
        placements.append((pos, tag, dialogue, i == len(spans) - 1))

    if not placements:
        return [text]

    # The narrator's own delivery for this paragraph, to be restored after dialogue.
    # Only placements that can actually be inserted count (a tag the final sentence
    # would have carried leaves the narrator with a delivery nobody uses), and only
    # ones ALREADY RUNNING when the dialogue starts — a laugh three sentences later is
    # not the narration's baseline.
    def established_before(at: int):
        best = None
        for p, t, d, last in placements:
            if d or last or p >= at:
                continue
            if best is None or p > best[0]:
                best = (p, t)
        return best[1] if best else None

    restores = []
    if RESTORE_TAG:
        legal_starts = {s for (s, _e) in spans[:-1]}
        for pos, _tag, dialogue, _last in placements:
            if not dialogue:
                continue
            narration_tag = established_before(pos)
            span_i = next((k for k, (s, e) in enumerate(spans) if s <= pos < e), 0)
            s, e = spans[span_i]
            close = max((j for j in range(s, min(e + 40, len(text)))
                         if text[j] in "\"\u201d"), default=None)
            if close is None:
                continue
            # Hand the voice back at the first sentence that is NOT part of the
            # dialogue block. Exactly one fragment may be skipped — the attribution
            # that hangs off the closing quote ("he whispered.") — because it is still
            # spoken in the dialogue's delivery. Skipping more would walk over the
            # narration this reset exists to protect.
            nxt = next((s2 for (s2, _e2) in spans if s2 > close), None)
            if nxt is not None:
                nxt_end = next((s2 for (s2, _e2) in spans if s2 > nxt), len(text))
                if _is_attribution_fragment(text[nxt:nxt_end]):
                    nxt = nxt_end
            if nxt is not None and nxt in legal_starts:
                restores.append((nxt, narration_tag or RESTORE_TAG))
            elif RESTORE_TRAILING and not narration_tag:
                # nothing left to hand the voice to but the closing sentence: close
                # after the last word instead of leaving the dialogue delivery running
                restores.append((len(text), RESTORE_TAG))

    # Budget: the density rule (roughly one tag per 110 characters) caps how much a
    # paragraph can carry, but a cue the narration itself states must never be dropped
    # just because the paragraph is short — so the budget is raised to the number of
    # cues found, still capped at MAX_TAGS_PER_PARA.
    budget = max(_tag_budget(text), min(MAX_TAGS_PER_PARA, len(placements)))
    tagged = _apply_offsets(text, [(p, t) for p, t, _d, _l in placements],
                            budget, restores=restores)
    return [tagged] if tagged else [text]


def engine() -> str:
    """Name of the tagger in use, for /health and logs."""
    return ENGINE


# ---------------------------------------------------------------- public API
def tag_paragraph_variants(text: str, style: str = "story", context: str = "",
                           n: int = None) -> list[str]:
    """Return up to n DISTINCT tagged variants of `text`.

    Keyword engine (default): the variants come from the text's own delivery cues,
    so there is exactly one and no model is called. LM engine: one model call, as
    documented above. Either way the list is never empty; on any failure it is
    [text] (the untagged original).
    """
    n = N_VARIANTS if n is None else max(1, int(n))
    if not ENABLED or not text or not text.strip():
        return [text]
    if _TAG_RE.search(text):                 # already tagged (resume / re-run)
        return [text]

    if ENGINE in ("keywords", "keyword", "kw", "rules", "auto", "hybrid"):
        kw = keyword_variants(text, style)
        if kw and kw[0] != text:
            return kw
        if ENGINE not in ("auto", "hybrid"):
            return kw                       # no cue, and no fallback requested

    key = _cache_key(text, style, n)
    with _cache_lock:
        hit = CACHE.get(key)
    if hit:
        return list(hit)

    brief = STYLE_BRIEF.get(style, STYLE_BRIEF["story"])
    allowed = allowed_for(style)
    # Cap the requested density by what this paragraph can safely carry.
    budget = _tag_budget(text)
    target = max(1, min(budget, max(MIN_TAGS_PER_PARA,
                                    (MIN_TAGS_PER_PARA + MAX_TAGS_PER_PARA) // 2)))
    # Never offer vocabulary the register forbids — a brief alone does not stop a
    # 4B model reaching for "muttered" in a sleep meditation.
    vocab = (", ".join(sorted(allowed)) if allowed != _ALLOWED
             else ", ".join(RELIABLE_TAGS + EXTRA_TAGS))
    system = (SYSTEM_PROMPT
              .replace("__N__", str(n))
              .replace("__MIN__", str(MIN_TAGS_PER_PARA))
              .replace("__MAX__", str(MAX_TAGS_PER_PARA))
              .replace("__TARGET__", str(target))
              .replace("__STYLE__", brief)
              .replace("__VOCAB__", vocab))
    user = text if not context.strip() else \
        f"{text}\n\n(Context only, never repeat or restate it: {context.strip()[:400]})"

    for attempt, temp in enumerate((TEMPERATURE, 0.5, 0.25, 0.1)):
        try:
            raw = _chat([{"role": "system", "content": system},
                         {"role": "user", "content": user}], temp)
        except Exception:
            if attempt < 3:
                time.sleep(1.0)
                continue
            return [text]

        variants = _variants_from_json(_extract_json(raw), text, allowed=allowed)
        if variants:
            variants = variants[:n]
            with _cache_lock:
                CACHE[key] = variants
                _save_cache()
            return variants

    return [text]


def tag_paragraph(text: str, style: str = "story", context: str = "",
                  index: int = 0, variant: str = "rotate") -> str:
    """Single tagged paragraph.

    variant="rotate" (default) picks deterministically by `index`, so consecutive
    paragraphs get different deliveries. Pass an int-like string to force a
    specific variant, or "random" to shuffle. Fails open to the untagged text.
    """
    variants = tag_paragraph_variants(text, style=style, context=context)
    if len(variants) <= 1:
        return variants[0] if variants else text
    if variant == "random":
        return random.choice(variants)
    if isinstance(variant, int) or (isinstance(variant, str) and variant.isdigit()):
        return variants[int(variant) % len(variants)]
    return variants[index % len(variants)]


def tag_paragraphs(paragraphs, style: str = "story", context: str = "") -> list[str]:
    """Tag every paragraph, rotating variants so neighbours differ."""
    out = []
    total = len(paragraphs)
    for i, p in enumerate(paragraphs):
        variants = tag_paragraph_variants(p, style=style, context=context)
        chosen = variants[i % len(variants)] if variants else p
        out.append(chosen)
        print("  [emotion] para %d/%d: %d variant(s), using #%d tags=%s"
              % (i + 1, total, len(variants), (i % len(variants)) + 1,
                 tags_in(chosen)), flush=True)
    return out


_MD_PARA_SPLIT = re.compile(r"\n\s*\n")


def _md_is_structural(stripped: str) -> bool:
    if not stripped:
        return True
    if stripped[0] in "#>*|-":
        return True
    if stripped.startswith("```"):
        return True
    if re.match(r"^(---|\+\+\+)$", stripped):
        return True
    first = stripped.split("\n")[0]
    if first.endswith(":") and len(first) < 70:
        return True
    return False


def tag_episode_md(text: str, style: str = "story", context: str = "") -> str:
    """Tag an episode .md / script body paragraph-by-paragraph.

    Blank-line-separated prose blocks are tagged; headings, lists, tables,
    front-matter, code fences and 'label:' lines pass through untouched so the
    document structure survives.
    """
    blocks = _MD_PARA_SPLIT.split(text)
    result = []
    for block in blocks:
        if _md_is_structural(block.strip()):
            result.append(block)
        else:
            result.append(tag_paragraph(block, style=style, context=context))
    return "\n\n".join(result)


if __name__ == "__main__":
    import argparse
    import sys

    ap = argparse.ArgumentParser(
        description="Breeze emotion/expression tagging for narration text."
    )
    ap.add_argument("style", nargs="?", default="story",
                    help="register: story|horror|lore|debate|meditation|documentary|whisper|comments")
    ap.add_argument("--md", metavar="PATH",
                    help="tag an episode .md / script file instead of stdin")
    ap.add_argument("--out", metavar="PATH",
                    help="write the tagged result here (default: stdout)")
    ap.add_argument("--write", action="store_true",
                    help="with --md, overwrite the file in place")
    ap.add_argument("--variants", action="store_true",
                    help="show all variants for the input instead of one result")
    ap.add_argument("--tags", action="store_true",
                    help="print the tag vocabulary and exit")
    args = ap.parse_args()

    if args.tags:
        import json as _json
        print(_json.dumps(available_tags(), indent=2))
        sys.exit(0)

    if not lm_available():
        print("Gemma cpp not reachable at", LOCAL_GEMMA_URL, file=sys.stderr)

    if args.md:
        from pathlib import Path
        src_path = Path(args.md)
        source = src_path.read_text(encoding="utf-8")
        tagged = tag_episode_md(source, style=args.style)
        if args.write:
            src_path.write_text(tagged, encoding="utf-8")
            print(f"tagged in place: {src_path}", file=sys.stderr)
        elif args.out:
            Path(args.out).write_text(tagged, encoding="utf-8")
            print(f"wrote {args.out}", file=sys.stderr)
        else:
            sys.stdout.write(tagged)
        sys.exit(0)

    sample = (
        "At first, nobody thought the noise upstairs meant anything. My sister had "
        "moved out three months earlier, and the house had been quiet ever since. "
        "Then at exactly three seventeen in the morning, the footsteps stopped "
        "outside my bedroom door. I was alone in the house. I told myself it was "
        "the pipes settling, the way old houses do, until the handle slowly began "
        "to turn. It was locked. I didn't move. I didn't breathe. And then "
        "something on the other side whispered my name."
    )
    src = sys.stdin.read().strip() if not sys.stdin.isatty() else sample

    if args.variants:
        vs = tag_paragraph_variants(src, style=args.style)
        print("--- %d variant(s), source %d chars ---" % (len(vs), len(src)))
        for i, v in enumerate(vs, 1):
            preserved = _words(_TAG_RE.sub(" ", v)) == _words(src)
            print("\n[%d] tags=%s words_preserved=%s" % (i, tags_in(v), preserved))
            print(v)
    else:
        out = tag_paragraph(src, style=args.style)
        if args.out:
            from pathlib import Path
            Path(args.out).write_text(out, encoding="utf-8")
            print(f"wrote {args.out}", file=sys.stderr)
        else:
            print(out)
