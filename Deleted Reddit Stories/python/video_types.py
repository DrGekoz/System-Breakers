#!/usr/bin/env python3
"""Video-type taxonomy + intro behaviour for the Deleted Reddit Stories pipeline.

Two TOP-LEVEL types, with sub-types under Submitted Stories:

    submitted_stories          community submissions. WE KNOW they are fiction.
      ├─ creepypasta           default internet horror narrative
      ├─ released_files        recovered / leaked / declassified documents, case
      │                        files, incident reports, transcripts, tapes, SCP-style
      ├─ journal_entry         diaries, letters, testaments, "found in their things"
      ├─ internet_log          forum posts, DMs, chat logs, screenshot narratives
      ├─ urban_legend          local legend / folklore / "my town" / "the old road"
      ├─ creepypasta_fandom_wiki  full-length CreepyPasta story scraped from the
      │                           CreepyPasta Wiki (creepypasta.fandom.com)
      └─ misc_submitted        fallback

    confessions_real           scraped first-person confessions

REALITY FRAME - the intro's honesty setting, and the whole point of the taxonomy:

    unknown      submitted stories: unknown origin. The intro never says "fiction"
                 and never claims proof. It says we cannot verify it and are
                 treating it as real just in case. That is the channel's voice for
                 everything a listener sent in.
    real         confessions: real people's own accounts, unverified but presented
                 as real, with a light caveat.
    documented   released_files: same unknown frame plus the document fiction -
                 "recovered from X, reproduced as found". This is the only frame
                 that adds provenance-style staging (dossier look, redactions,
                 timestamps).
    fiction      reserved. Never used on air for either top-level type.

Use:
    from video_types import classify, intro_for
    t = classify({"title": ..., "body": ...})          # -> 'released_files'
    intro_for(t, episode_no=12, story_count=6)         # -> script + visuals
"""
from __future__ import annotations
import re

# ------------------------------------------------------------------ taxonomy

VIDEO_TYPES: dict[str, dict] = {
    "submitted_stories": {
        "label": "Submitted Stories",
        "parent": None,
        "reality_frame": "unknown",
        "blurb": "Stories sent in by listeners. Nothing here is verified.",
    },
    "confessions_real": {
        "label": "Confessions",
        "parent": None,
        "reality_frame": "real",
        "blurb": "First-person confessions scraped from confession subreddits.",
    },
    "creepypasta": {
        "label": "Creepypasta",
        "parent": "submitted_stories",
        "reality_frame": "unknown",
        "blurb": "Straight internet horror narrative - the channel's bread and butter.",
    },
    "released_files": {
        "label": "Released Files",
        "parent": "submitted_stories",
        "reality_frame": "documented",
        "blurb": "Recovered, leaked or declassified material: case files, incident "
                 "reports, transcripts, tapes, containment records.",
    },
    "journal_entry": {
        "label": "Journal Entries",
        "parent": "submitted_stories",
        "reality_frame": "unknown",
        "blurb": "Diaries, letters and testaments, framed as found personal records.",
    },
    "internet_log": {
        "label": "Internet Logs",
        "parent": "submitted_stories",
        "reality_frame": "unknown",
        "blurb": "Forum posts, DMs, chat and call logs, screenshot narratives.",
    },
    "urban_legend": {
        "label": "Urban Legends",
        "parent": "submitted_stories",
        "reality_frame": "unknown",
        "blurb": "Local legend and folklore: the town, the road, the woods, the rules.",
    },
    "creepypasta_fandom_wiki": {
        "label": "CreepyPasta",
        "parent": "submitted_stories",
        "reality_frame": "creepypasta_fandom",
        "blurb": "A full-length CreepyPasta story, scraped from the CreepyPasta "
                 "Wiki (creepypasta.fandom.com), which publishes every story "
                 "under Creative Commons.",
    },
    "misc_submitted": {
        "label": "Submitted Stories",
        "parent": "submitted_stories",
        "reality_frame": "unknown",
        "blurb": "Fallback for submissions that fit no sub-type.",
    },
}

# ------------------------------------------------------------------ detection
# Ordered: first match wins. Each entry is (type_id, regex, weight-hint).
DETECTORS: list[tuple[str, str]] = [
    ("released_files", r"""(?ix)
        \bcase\s*(?:file|no\.?|number|\#|\d) | \bincident\s*report\b | \bpolice\s*report\b
      | \brecovered\b | \bleak(?:ed|s)?\b | \bdeclassified\b | \bclassified\b | \bfoia\b
      | \btranscript\b | \bfile\s*(?:no\.?|number|\#|\d) | \bfile\s*\d+\.\d+\b
      | \bscp-\d+\b | \bcontainment\b | \bobject\s*class\b | \bblack\s*box\b
      | \bautops(?:y|ies)\b | \bcoroner\b | \bsite\s*log\b | \bdispatch\b
      | \bbody\s*cam\b | \bdash\s*cam\b | \bcctv\b | \bfound\s*footage\b
      | \barchive[sd]?\b | \bdossier\b | \bmanifest\b | \btapes?\b | \brecording[s]?\b
      | \bpage\s*\d+\s*of\s*\d+ | \bpart\s*\d+\s*of\s*\d+ | \b\d{1,2}/\d{1,2}/\d{2,4}\b
      | \bentry\s*\d+\b | \bsubject\s*(?:\#|no\.?|\d) | \binterrogation\b
    """),
    ("journal_entry", r"""(?ix)
        \bdear\s+diary\b | \bdiary\b | \bjournal\b | \bletter\b | \bmy\s+(?:late|dead)\s+
      (?:father|mother|dad|mum|grandfather|grandmother)\b | \bfound\s+(?:in|among)\b
      | \btheir\s+belongings\b | \bleft\s+behind\b | \bhandwritten\b | \bnotebook\b
      | \btestament\b | \bpages?\s+of\s+(?:his|her|their)\b | \bdear\s+\w+,
    """),
    ("internet_log", r"""(?ix)
        \bforum\b | \bthread\b | \bdm\b | \bdms\b | \bchat\s*log\b | \bscreenshot[s]?\b
      | \bdiscord\b | \bwhatsapp\b | \bemail[s]?\b | \bmessage[s]?\s+from\b | \bposted\s+this\b
      | \bdeleted\s+(?:post|account)\b | \bthrowaway\b | \bonline\b | \blivestream\b
    """),
    ("urban_legend", r"""(?ix)
        \burban\s+legend\b | \blocal\s+legend\b | \bfolklore\b | \bour\s+(?:town|village|street)\b
      | \bmy\s+town\b | \bthe\s+old\s+(?:road|mill|church|house|bridge)\b | \bevery\s+(?:autumn|winter|year)\b
      | \bwe\s+(?:don'?t|never)\s+talk\s+about\b | \bthe\s+rules\b | \bvillage\b | \beveryone\s+knows\b
    """),
]

_COMPILED = [(t, re.compile(rx)) for t, rx in DETECTORS]


# Minimum independent signal hits before a type is claimed. released_files needs
# two: a lone date or a lone "tape" in an otherwise ordinary story would
# otherwise pull ordinary creepypasta into the document bucket.
MIN_HITS = {"released_files": 2, "journal_entry": 1, "internet_log": 2, "urban_legend": 2}


def classify(item: dict, body: str | None = None) -> str:
    """Return the sub-type id for a submitted-story item.

    Score-based, not first-match: each type counts how many distinct signals it
    fires, so one incidental word can never reclassify a story. Ties resolve in
    DETECTORS order (document types win over soft thematic ones).
    """
    text = f"{item.get('title') or ''}\n{body if body is not None else item.get('body') or ''}"
    best, best_score = None, 0
    for tid, rx in _COMPILED:
        n = len(rx.findall(text))
        if n >= MIN_HITS.get(tid, 1) and n > best_score:
            best, best_score = tid, n
    if best:
        return best
    return "creepypasta" if body else "misc_submitted"


# ------------------------------------------------------------------ intros
# `lines` are narration beats (TTS). {n} story count, {no} episode number.
SUBMITTED_LINES = [
    "This next one was sent in to us. We can't verify a word of it.",
    "We don't know who wrote it, or whether any of it happened.",
    "So we're going to treat it as true - just in case.",
]
CONFESSION_LINES = [
    "This one is a confession. A real person, writing about their own life.",
    "We can't verify it either. Somebody out there knows if it's true.",
    "We'll take them at their word.",
]
# Custom intro/outro for the CreepyPasta Fandom Wiki episode type.
# Joe, 2026-10-15: the narration mentions ONLY "CreepyPasta" - never
# "CreepyPasta Fandom Wiki" and never "Fandom" - so the episode stays
# simple on the ear. The exact story origin (creepypasta.fandom.com)
# lives in the YouTube description via the per-story wiki link instead.
CREEPYPASTA_FANDOM_LINES = [
    "This is a CreepyPasta.",
    "A full-length story, shared under Creative Commons.",
    "It's long, so settle in.",
    "We can't verify a word of it. We're telling it anyway - just in case.",
]

INTRO_BEHAVIOUR: dict[str, dict] = {
    "unknown": {
        "voice": SUBMITTED_LINES,
        "tone": "flat, level, no wink - never say fiction, never claim proof",
        "visual": "unsigned paper / anonymous submission card, red string, unmarked envelope",
        "labels": ["SUBMITTED", "UNVERIFIED"],
    },
    "real": {
        "voice": CONFESSION_LINES,
        "tone": "quieter, more human; the reader is hearing a person, not a story",
        "visual": "dim room, phone glow, handwritten confession sheet",
        "labels": ["CONFESSION", "UNVERIFIED"],
    },
    "documented": {
        "voice": [
            "What follows was recovered from a set of files we were given.",
            "We have not changed anything. This is how it was found.",
            "Treat it as real until something proves otherwise.",
        ],
        "tone": "cold, procedural, evidence-room deadpan - no drama, just provenance",
        "visual": "standard story text card over the normal synctoon background (same as every other story)",
        "labels": [],
    },
    "creepypasta_fandom": {
        "voice": CREEPYPASTA_FANDOM_LINES,
        "tone": "flat, level, no wink - never say fiction, never claim proof",
        "visual": "CreepyPasta Wiki card over the normal synctoon background (same as every other story)",
        "labels": ["CREEPYPASTA", "UNVERIFIED"],
    },
    "fiction": {
        "voice": [],
        "tone": "reserved",
        "visual": "",
        "labels": [],
    },
}


def type_of(type_id: str) -> dict:
    meta = dict(VIDEO_TYPES.get(type_id) or VIDEO_TYPES["misc_submitted"])
    meta["id"] = type_id
    meta["parent"] = meta.get("parent") or type_id
    return meta


def intro_for(type_id: str, episode_no: int | None = None, story_count: int | None = None,
              source_note: str | None = None) -> dict:
    """Build the intro plan for an episode of `type_id`."""
    t = type_of(type_id)
    frame = t["reality_frame"]
    b = INTRO_BEHAVIOUR[frame]
    lines = list(b["voice"])
    if frame == "documented" and source_note:
        lines.insert(0, f"What follows was recovered from {source_note}.")
    head = f"{t['label']}"
    if episode_no is not None:
        head += f" - Episode {episode_no}"
    if story_count:
        head += f" ({story_count} stories)"
    return {
        "type_id": t["id"],
        "type_label": t["label"],
        "parent": t["parent"],
        "reality_frame": frame,
        "headline": head,
        "narration": " ".join(lines),
        "tone": b["tone"],
        "visual": b["visual"],
        "labels": b["labels"],
        "disclaimer": ("These stories are presented as they were received and have "
                       "not been verified."),
    }


def children(type_id: str) -> list[str]:
    return [k for k, v in VIDEO_TYPES.items() if v.get("parent") == type_id]
