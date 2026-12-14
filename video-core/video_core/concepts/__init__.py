"""Concept shots: authored pictures for individual narration beats.

A concept shot reaches the renderer through the directed seam in `block_shots`: the pair of an
HTML page and a record, written per beat under `<block_shots>/directed/`. Nothing here renders;
this package only produces and checks that pair.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ..block_shots import DirectedShotRejected, directed_paths

FLOOR = 90.0
#: How far the independent second pass may disagree with the author before the shot is rejected.
AGREEMENT_TOLERANCE = 5.0


@dataclass
class ConceptShot:
    """One authored shot: the picture for a single beat."""

    index: int
    html: str
    relevance: float
    blocks: list[dict] = field(default_factory=list)
    headline: str = ""
    issues: list[str] = field(default_factory=list)


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def install_shot(directory: Path, shot: ConceptShot, verification: dict) -> tuple[Path, Path]:
    """Write an authored shot for one beat, once a second pass has verified it.

    `verification` is the independent check's verdict: {"score": float, "notes": str, "passed":
    bool}. The author's own score is never sufficient on its own, and a verification that
    disagrees with the author by more than the tolerance is a rejection, not a correction.
    """
    if shot.relevance < FLOOR:
        raise DirectedShotRejected(
            f"shot {shot.index}: authored score {shot.relevance:g} is below the {FLOOR:g} floor")
    score = verification.get("score")
    if score is None:
        raise DirectedShotRejected(f"shot {shot.index}: verification gave no score")
    score = float(score)
    if not verification.get("passed"):
        raise DirectedShotRejected(
            f"shot {shot.index}: verification failed ({verification.get('notes') or 'no notes'})")
    if score < FLOOR:
        raise DirectedShotRejected(
            f"shot {shot.index}: verified score {score:g} is below the {FLOOR:g} floor")
    if abs(score - shot.relevance) > AGREEMENT_TOLERANCE:
        raise DirectedShotRejected(
            f"shot {shot.index}: author scored {shot.relevance:g} but verification scored "
            f"{score:g}; more than {AGREEMENT_TOLERANCE:g} apart")

    page, meta_path = directed_paths(directory, shot.index)
    page.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "index": shot.index,
        "headline": shot.headline,
        "relevance": shot.relevance,
        "blocks": shot.blocks,
        "issues": shot.issues,
        "verified": {"passed": True, "score": score,
                     "notes": verification.get("notes") or "",
                     "checked_at": _now()},
    }
    page.write_text(shot.html, encoding="utf-8", newline="")
    meta_path.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
    return page, meta_path


def install_episode(directory: Path, shots: list[ConceptShot],
                    verifications: dict[int, dict]) -> list[int]:
    """Install every shot that has a verification. Returns the indices that landed."""
    installed: list[int] = []
    for shot in shots:
        verdict = verifications.get(shot.index)
        if verdict is None:
            continue
        install_shot(directory, shot, verdict)
        installed.append(shot.index)
    return installed


def authored_indices(directory: Path) -> list[int]:
    """Indices that already have a directed pair on disk."""
    base = directory / "directed"
    if not base.is_dir():
        return []
    return sorted(int(p.stem.split("_")[1]) for p in base.glob("shot_*.json"))


def build(spec, narration: str, brand_label: str = "GEKZ Radio", fps: int = 30) -> str:
    """Validate a shot spec against its narration, then render it to a page.

    Validation runs first and reports every problem at once: a shot that fails here must never
    reach the renderer, and rebuilding the same spec must produce the same bytes.
    """
    from . import primitives as _primitives
    from . import schema as _schema
    from . import shell as _shell

    _schema.require_valid(spec, narration)
    chart_html = (spec.chart_html if (spec.chart_html or "").strip()
                  else _primitives.render(spec.chart, spec.chart_args))
    return _shell.page(spec, chart_html, brand_label=brand_label, fps=fps)
