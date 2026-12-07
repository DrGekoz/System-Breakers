"""Thumbnail text rules shared by the analysis, the generator and the review tool.

Joe's rule (2026-12-05) supersedes the 2026-10-07 caption rule:

* Thumbnail text is **1-3 words that ADD to the title** - a question, an
  emotion or an outcome the title does not already say. When words are used
  the module enforces 2-3 of them (``MIN_WORDS``/``MAX_WORDS``); leaving the
  phrase empty is a legal choice because the picture may already say it.
* The words must **never repeat the title**. ``repeats_title()`` rejects a
  phrase when at least half of its content words already appear in the
  episode title - the viewer has read the title, so repeating it wastes the
  only free caption in the thumbnail.
* The phrase is still never a dangling fragment: it may not start or end on a
  joining/function word (ep24 shipped ``FUSED TO THE``, three words that mean
  nothing). Apostrophes inside a word (``shouldn't``) are one word.
* There is **no text overlay**. The phrase is rendered into the image by the
  image model itself; if the rendered text is wrong the ENTIRE thumbnail is
  regenerated, never patched with a PIL overlay.
* A human/agent must **read the phrase and confirm it makes sense** before the
  image is generated (the ``phrase_reviewed`` gate).

Importable without side effects - no LLM call, FFmpeg, or network.
"""
from __future__ import annotations

import re

# Function words that must never START or END a thumbnail phrase. A phrase that
# begins or ends on one is a fragment ("fused to the", "and then the"), not a
# hook.
STOPWORDS = {
    "the", "a", "an", "for", "of", "that", "is", "it", "there", "and", "to", "with",
    "my", "in", "on", "at", "as", "by", "but", "or", "so", "from", "his", "her",
    "their", "was", "were", "be", "are", "part", "pt", "update",
}

# Joe, 2026-12-05: 1-3 words on the image, never a four-word caption and never
# a repeat of the title. Two is the floor when text is used at all; zero words
# (no text) is handled before these bounds are ever applied.
MIN_WORDS = 2
MAX_WORDS = 3
START_STOPWORDS = STOPWORDS - {"the", "a", "an"}
WORD_RE = re.compile(r"[A-Za-z]+(?:['’][A-Za-z]+)*")
# A phrase ending on these words is still an unfinished thought, even when its
# word count is in range. In particular, pronoun endings like "...ask we" are
# fragments and must never be marked reviewed or sent to image generation.
DANGLING_ENDINGS = STOPWORDS | {
    "we", "they", "he", "she", "it", "you", "i", "who", "what", "when",
    "where", "why", "how", "because", "although", "while", "if", "than",
    "which", "whose", "could", "would", "should", "will", "can", "may",
    "might", "must", "do", "does", "did", "have", "has", "had", "am",
    "been", "being", "more", "most", "before",
}

# Words that carry no information when measuring "does this phrase repeat the
# title?". Joe's list, 2026-12-05.
TITLE_IGNORED = {
    "the", "a", "an", "and", "of", "to", "in", "on", "at", "for", "with", "from",
    "is", "are", "was", "were",
}


def _content_words(text: str) -> list[str]:
    """Casefolded words of ``text`` with the title-ignored function words removed."""
    return [w.casefold() for w in WORD_RE.findall(str(text or ""))
            if w.casefold() not in TITLE_IGNORED]


def repeats_title(title: str, phrase: str, limit: float = 0.5) -> bool:
    """True when the phrase repeats what the episode title already says.

    Joe's hard rule (2026-12-05): the on-image words must ADD to the title.
    A phrase is a repeat when at least ``limit`` (default half) of its content
    words already appear in the title. Function words such as "the", "of" and
    "was" are ignored on both sides, so "The Hidden Room" against a title
    containing "hidden room" is still a repeat.
    """
    content = _content_words(phrase)
    if not content:
        return False
    title_words = set(_content_words(title))
    hits = sum(1 for word in content if word in title_words)
    return (hits / len(content)) >= limit


def coherent(words) -> bool:
    """True when ``words`` is a valid 2-3 word standalone thumbnail phrase."""
    if not isinstance(words, (list, tuple)) or not (MIN_WORDS <= len(words) <= MAX_WORDS):
        return False
    if not all(WORD_RE.fullmatch(str(w).strip()) for w in words):
        return False
    if str(words[0]).casefold() in START_STOPWORDS - {"the", "a", "an"}:
        return False
    if str(words[-1]).casefold() in DANGLING_ENDINGS:
        return False
    return True


def derive_fallback(title: str):
    """Find a coherent 2-3 word contiguous hook within one title clause."""
    text = re.sub(r"\[\s*(?:part|pt\.?)\s+\d+\s*\]", " ", str(title), flags=re.I)
    clauses = re.split(r"(?<=[.!?;])\s+|,\s*(?:but|and|yet)\s+", text, flags=re.I)
    for clause in reversed(clauses):
        tokens = WORD_RE.findall(clause)
        # Search strongest ending hook backwards; never stitch separated words.
        for size in range(min(MAX_WORDS, len(tokens)), MIN_WORDS - 1, -1):
            for start in range(len(tokens) - size, -1, -1):
                picked = tokens[start:start + size]
                if coherent(picked):
                    phrase = " ".join(w[:1].upper() + w[1:] for w in picked)
                    return picked, phrase
    # Short but distinctive story titles cannot yield a truthful two-word
    # contiguous phrase. In that case use the whole title as the art text
    # instead of failing the entire episode or inventing a hook; the generator
    # still refuses it when it repeats the title (Joe, 2026-12-05).
    tokens = WORD_RE.findall(str(title))
    if tokens and len(tokens) < MIN_WORDS and coherent_title_phrase(tokens):
        phrase = " ".join(w[:1].upper() + w[1:] for w in tokens)
        return tokens, phrase
    return [], ""


def coherent_title_phrase(words) -> bool:
    """A short source title is usable when it is complete and not dangling."""
    if not words or len(words) >= MIN_WORDS:
        return False
    if str(words[0]).casefold() in START_STOPWORDS - {"the", "a", "an"}:
        return False
    if str(words[-1]).casefold() in DANGLING_ENDINGS:
        return False
    return all(WORD_RE.fullmatch(str(w).strip()) for w in words)


def review_reason(words) -> str:
    """Human-readable reason a phrase failed, or '' when it is valid."""
    if not isinstance(words, (list, tuple)) or not words:
        return "empty phrase"
    if not (MIN_WORDS <= len(words) <= MAX_WORDS):
        return f"must be {MIN_WORDS}-{MAX_WORDS} words, got {len(words)}"
    if not all(WORD_RE.fullmatch(str(w).strip()) for w in words):
        return "words must be alphabetic; internal apostrophes are allowed for contractions"
    if str(words[0]).casefold() in START_STOPWORDS - {"the", "a", "an"}:
        return f"starts on a joining word ({words[0]}) - it is a fragment"
    if str(words[-1]).casefold() in DANGLING_ENDINGS:
        return f"ends on an incomplete word or pronoun ({words[-1]}) - it is a dangling thought"
    return ""
