"""One look for the whole episode, decided before any shot renders.

The old plate chooser picked a family per beat, so a chart could sit next to a map next to a
code-diff and the episode read as a playlist rather than a film. This module fixes the look at
episode level: the episode is split into chapters, each chapter gets one plate family and one
motion vocabulary, and adjacent chapters are forced apart. Shots inherit their chapter's look,
so the video is coherent inside a chapter and still varies across the run.

It also versions that decision, so a style change invalidates cached shots instead of silently
reusing frames rendered under the old look.
"""
from __future__ import annotations

import math
from hashlib import sha256

# Family rotation order. Kept explicit so an episode's chapter sequence is reproducible.
CHAPTER_ROTATION = ("demo", "flow", "stat", "object", "map", "code", "brand")

MOTION_BY_FAMILY = {
    "demo": "push-in",
    "flow": "track-right",
    "stat": "count-up",
    "object": "orbit-slight",
    "map": "drift-up",
    "code": "scroll-slow",
    "brand": "settle",
}


def _seed_offset(show: str, seed: int) -> int:
    digest = sha256(f"{show}:{seed}".encode()).hexdigest()
    return int(digest[:8], 16) % len(CHAPTER_ROTATION)


# Which families each beat kind can express. Mirrors block_shots.KIND_FAMILIES; kept here so the
# plan can be chosen without importing the renderer.
KIND_FAMILIES = {
    "stat": ("stat", "flow", "map"),
    "code": ("code", "flow"),
    "flow": ("flow", "code"),
    "map": ("map", "stat"),
    "demo": ("demo", "object"),
    "object": ("object", "demo"),
    "brand": ("brand", "demo"),
    "tier": ("stat", "map", "flow"),
    "open": ("brand", "demo", "stat", "object"),
    "explain": ("flow", "demo", "object", "map", "code", "stat"),
    "close": ("brand", "stat", "map"),
}


def plan_style(show: str, total_shots: int, seed: int = 0,
               chapter_size: int = 6, kinds: list[str] | None = None) -> dict:
    """Return the episode's style plan.

    ``chapter_size`` is the number of shots that share one plate family. Six keeps a chapter to
    roughly 30-40 s of screen time at typical clip lengths, which is long enough to read as a
    deliberate look and short enough that the video still moves.

    Pass ``kinds`` (one beat kind per shot) to choose each chapter's family from the kinds that
    chapter actually contains. Without it the family is a plain rotation, and any beat whose kind
    cannot express that family renders something else — which is how an "object" chapter still
    produced data-chart plates.
    """
    total = max(1, total_shots)
    offset = _seed_offset(show, seed)
    chapters = max(1, math.ceil(total / chapter_size))

    sequence = []
    for c in range(chapters):
        if kinds:
            window = kinds[c * chapter_size:(c + 1) * chapter_size] or kinds[:]
            scored = []
            for i, family in enumerate(CHAPTER_ROTATION):
                score = sum(1 for kind in window if family in KIND_FAMILIES.get(kind, ()))
                prev = sequence[-1] if sequence else None
                penalty = 1 if family == prev else 0
                order = (offset + c + i) % len(CHAPTER_ROTATION)
                scored.append((score - penalty, -order, family))
            scored.sort(reverse=True)
            sequence.append(scored[0][2])
            continue
        family = CHAPTER_ROTATION[(offset + c) % len(CHAPTER_ROTATION)]
        sequence.append(family)
    # never let two neighbours land on the same family after wrapping
    for i in range(1, len(sequence)):
        if sequence[i] == sequence[i - 1]:
            sequence[i] = CHAPTER_ROTATION[(CHAPTER_ROTATION.index(sequence[i]) + 1)
                                           % len(CHAPTER_ROTATION)]

    lookup = []
    for index in range(total):
        chapter = index // chapter_size
        lookup.append({
            "chapter": chapter,
            "family": sequence[chapter],
            "motion": MOTION_BY_FAMILY.get(sequence[chapter], "push-in"),
        })

    signature = sha256("|".join(sequence).encode()).hexdigest()[:12]
    return {
        "show": show,
        "total_shots": total,
        "chapter_size": chapter_size,
        "chapters": sequence,
        "per_shot": lookup,
        "version": f"style-v1-{signature}",
    }


def family_for(style: dict | None, index: int) -> str | None:
    if not style:
        return None
    per_shot = style.get("per_shot") or []
    if 0 <= index < len(per_shot):
        return per_shot[index].get("family")
    return None


def motion_for(style: dict | None, index: int) -> str | None:
    if not style:
        return None
    per_shot = style.get("per_shot") or []
    if 0 <= index < len(per_shot):
        return per_shot[index].get("motion")
    return None


def version_of(style: dict | None) -> str:
    return (style or {}).get("version", "style-none")
