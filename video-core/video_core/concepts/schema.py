"""The concept-shot schema and its validator.

One shape for every show: a headline, optional supporting lines, at least one chart primitive,
and the cue words that tie the shot's entrances to the narration. Authoring happens outside the
pipeline; this module is what decides whether what was authored is fit to render.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import primitives

#: Copy that means somebody left a demo value in a real shot.
PLACEHOLDER_PATTERNS = (
    "placeholder", "lorem ipsum", "tbd", "todo", "sample data", "demo data", "example.com",
    "data goes here", "insert ", "xxx", "n/a",
)

MOVES = ("present", "type", "line")
MAX_HEADLINE = 74   # two lines at the shell display size
MAX_SUBS = 4


def _norm(text: str) -> str:
    return re.sub(r'[^a-z0-9 ]', ' ', (text or '').lower())


@dataclass
class Beat:
    """One entrance inside a shot: what appears, how, and where."""

    id: str
    move: str
    box: tuple[int, int, int, int]
    html: str
    cue: str = ""


@dataclass
class ShotSpec:
    """The authored picture for one beat of narration."""

    index: int
    headline: str
    kicker: str = ""
    head_word: str = ""
    subs: list[tuple[str, str]] = field(default_factory=list)   # (text, cue word)
    chart: str = ""                                              # primitive name
    chart_args: dict = field(default_factory=dict)
    chart_html: str = ""                                         # a spine, drawn by the show's pack
    chart_cue: str = ""
    duration: float = 0.0
    extras: list[Beat] = field(default_factory=list)


def _placeholder_hits(text: str) -> list[str]:
    low = (text or "").lower()
    return [p for p in PLACEHOLDER_PATTERNS if p in low]


def _cue_present(cue: str, narration: str) -> bool:
    cue = _norm(cue).strip()
    if not cue:
        return False
    words = _norm(narration).split()
    joined = " ".join(words)
    if cue in joined:
        return True
    # A cue may be a stem of the spoken word ("application" for "applications"), but it must
    # still be a word boundary match, never a fragment inside another word.
    return any(word == cue or word.startswith(cue) for word in words)


def chart_issues(spec: ShotSpec) -> list[str]:
    if (spec.chart_html or "").strip():
        # A pack may draw its own locked spine instead of naming a shared primitive.
        return []
    if not spec.chart:
        return ["shot has no chart primitive"]
    if spec.chart not in primitives.PRIMITIVES:
        return [f"unknown chart primitive {spec.chart!r}; known: {', '.join(primitives.names())}"]
    _func, required = primitives.PRIMITIVES[spec.chart]
    missing = [key for key in required if key not in (spec.chart_args or {})]
    if missing:
        return [f"chart {spec.chart!r} is missing {', '.join(missing)}"]
    return []


def validate(spec: ShotSpec, narration: str) -> list[str]:
    """Every reason this shot may not render, or an empty list.

    Issues are named so a failure says which rule broke rather than 'invalid shot'.
    """
    issues: list[str] = []
    if spec.duration <= 0:
        issues.append("shot has no duration")
    if not (spec.headline or "").strip():
        issues.append("shot has no headline")
    elif len(spec.headline) > MAX_HEADLINE:
        issues.append(f"headline is {len(spec.headline)} chars (max {MAX_HEADLINE})")
    if len(spec.subs) > MAX_SUBS:
        issues.append(f"{len(spec.subs)} supporting lines (max {MAX_SUBS})")
    for move in [b.move for b in spec.extras]:
        if move not in MOVES:
            issues.append(f"extra beat uses unknown move {move!r}")

    issues.extend(chart_issues(spec))

    if not (narration or "").strip():
        issues.append("no narration to check cue words against")
    else:
        for text, cue in spec.subs:
            if not _cue_present(cue, narration):
                issues.append(f"cue word {cue!r} is absent from its narration")
        if spec.chart_cue and not _cue_present(spec.chart_cue, narration):
            issues.append(f"chart cue word {spec.chart_cue!r} is absent from its narration")

    texts = [spec.headline, spec.kicker, " ".join(t for t, _ in spec.subs),
              " ".join(str(v) for v in (spec.chart_args or {}).values())]
    hits = sorted({hit for text in texts for hit in _placeholder_hits(text)})
    if hits:
        issues.append(f"placeholder copy present: {', '.join(hits)}")
    return issues


def require_valid(spec: ShotSpec, narration: str) -> None:
    """Raise with every issue listed, so a build fails once with the whole picture."""
    issues = validate(spec, narration)
    if issues:
        raise ValueError(f"shot {spec.index} is not renderable: " + "; ".join(issues))
