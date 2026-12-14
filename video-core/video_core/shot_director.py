"""Shot director: Hermes authors every shot; registry blocks are reference material, never assets.

Why this exists
---------------
The old path classified a shot (`_kind`), then dropped a pre-built registry block in unchanged
(`_plate_for` + rng), wrapped it in a fixed shell. Because the choice was deterministic, the same
three or four blocks repeated all episode and the wrapper carried no relation to the narration.

Joe's rule (2026-12-14): a block is a *guideline* - how a chart animates, where a label sits, how a
reveal is timed. The shot itself is hand-written for its sentence. So this module asks the driver
(Hermes) for a custom composition per shot, and refuses anything under a 90% relevance floor.

Protocol (driver mode, same as the rest of the pipeline)
------------------------------------------------------
    request  -> .llm-requests/<key>.json   (narration + style + block catalogue)
    answer   -> .llm-answers/<key>.txt     (JSON: relevance, blocks[], html)

A rejected shot raises ShotRejected carrying the feedback string, so it is re-asked rather than
silently shipped. Nothing falls back to a deterministic block.
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

MIN_SHOT_RELEVANCE = 90.0
MIN_BLOCK_RELEVANCE = 90.0

SHOT_SYSTEM = """You direct and code a single shot for a tech-news video.

You are given: the narration sentence(s) this shot must carry, the channel's visual style, and a
catalogue of available HyperFrames registry blocks.

Blocks are GUIDELINES, not assets. Do not insert a block wholesale. Use a block to learn how a
particular effect is coded (timing, easing, how a chart draws, where a label sits) and then write a
NEW, self-contained composition that fits this exact sentence. Every shot must look like it belongs
to this channel while being specific to what is being said.

Score honestly. A block belongs in `blocks` only if its technique genuinely serves this sentence.
"relevance" is 0-100 for how well the final shot communicates the sentence. Anything below 90 is
rejected and you will be asked again.

Reply with JSON only:
{"relevance": <0-100>,
 "blocks": [{"name": "<block id>", "relevance": <0-100>, "use": "<the technique you borrowed>"}],
 "html": "<complete self-contained HTML document for 1920x1080, GSAP permitted via CDN>"}"""


@dataclass
class DirectedShot:
    index: int
    html: str
    relevance: float
    blocks: list[dict[str, Any]] = field(default_factory=list)

    def to_json(self) -> dict[str, Any]:
        return {"index": self.index, "relevance": self.relevance, "blocks": self.blocks,
                "html_bytes": len(self.html)}


class ShotRejected(RuntimeError):
    """The shot scored below the floor. Carries feedback for the retry."""

    def __init__(self, index: int, feedback: str, data: dict[str, Any] | None = None):
        super().__init__(f"shot {index} rejected: {feedback}")
        self.index = index
        self.feedback = feedback
        self.data = data or {}


def block_catalogue(limit: int = 60) -> list[dict[str, str]]:
    """Registry blocks worth offering as reference, as {name, description}.

    Reads a local cache when present; the catalogue is advisory only, and an empty list still works
    (the director then relies on the style guide alone).
    """
    cached = Path(os.environ.get("GEKZ_BLOCK_CACHE",
                                 str(Path.home() / ".cache" / "gekz-blocks.json")))
    if not cached.is_file():
        return []
    try:
        raw = json.loads(cached.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    items = raw.get("blocks", raw) if isinstance(raw, dict) else raw
    out: list[dict[str, str]] = []
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict) and item.get("name"):
            out.append({"name": str(item["name"]),
                        "description": str(item.get("description") or item.get("title") or "")[:160]})
        if len(out) >= limit:
            break
    return out


def _shape_hint(index: int, total: int) -> str:
    """Position in the episode, so the director can vary rhythm across the run."""
    if index == 0:
        return "opening shot - establish, do not repeat the cold open wording"
    if index >= total - 1:
        return "closing shot - land the point"
    ratio = index / max(1, total - 1)
    if ratio < 0.2:
        return "early - set up the stakes"
    if ratio < 0.8:
        return "middle - explain one idea, vary from neighbours"
    return "late - consequences and what is unknown"


def _validate(index: int, data: dict[str, Any]) -> DirectedShot:
    problems: list[str] = []
    try:
        relevance = float(data.get("relevance", 0))
    except (TypeError, ValueError):
        relevance = 0.0
    html = str(data.get("html") or "")
    blocks = data.get("blocks") or []

    if relevance < MIN_SHOT_RELEVANCE:
        problems.append(f"shot relevance {relevance:.0f} is below the {MIN_SHOT_RELEVANCE:.0f} floor")
    if not html.strip():
        problems.append("html is empty")
    elif "<html" not in html.lower() and "<div" not in html.lower():
        problems.append("html is not a composition")
    if not isinstance(blocks, list):
        problems.append("blocks must be a list")
    else:
        for row in blocks:
            if not isinstance(row, dict):
                continue
            try:
                br = float(row.get("relevance", 0))
            except (TypeError, ValueError):
                br = 0.0
            if br < MIN_BLOCK_RELEVANCE:
                problems.append(
                    f"block {row.get('name')!r} relevance {br:.0f} is below {MIN_BLOCK_RELEVANCE:.0f}")
    if problems:
        raise ShotRejected(index, "; ".join(problems), data)
    return DirectedShot(index=index, html=html, relevance=relevance,
                        blocks=[b for b in blocks if isinstance(b, dict)])


def direct_shot(llm, show: str, index: int, text: str, duration: float, total: int,
                style: dict[str, Any] | None = None,
                catalogue: list[dict[str, str]] | None = None,
                feedback: str = "", attempts: int = 3) -> DirectedShot:
    """Ask the driver to author one shot. Raises ShotRejected if it never clears the floor."""
    catalogue = catalogue if catalogue is not None else block_catalogue()
    style = style or {}
    last: ShotRejected | None = None
    for attempt in range(1, attempts + 1):
        prompt = (
            f"Channel: {show}\n"
            f"Visual style: {json.dumps(style, ensure_ascii=False)[:1200]}\n"
            f"Shot {index + 1} of {total} ({duration:.2f}s). {_shape_hint(index, total)}\n\n"
            f"Narration for this shot:\n{text.strip()}\n\n"
            f"Available blocks (reference techniques, not assets):\n"
            f"{json.dumps(catalogue[:60], ensure_ascii=False)}\n"
        )
        if feedback:
            prompt += f"\nPrevious attempt was rejected: {feedback}\nAddress that.\n"
        raw = llm.json_call(SHOT_SYSTEM, prompt, max_tokens=4000, temperature=0.7)
        if isinstance(raw, str):
            try:
                raw = json.loads(raw)
            except json.JSONDecodeError as exc:
                last = ShotRejected(index, f"invalid JSON ({exc})")
                feedback = last.feedback
                continue
        try:
            return _validate(index, raw if isinstance(raw, dict) else {})
        except ShotRejected as exc:
            last = exc
            feedback = exc.feedback
    raise last or ShotRejected(index, "no attempt produced a shot")


def write_shot(root: Path, shot: DirectedShot) -> Path:
    """Persist a directed shot as a self-contained page, replacing any wrapper-based shot."""
    directory = root / "block_shots" / "frames" / f"shot_{shot.index:03d}"
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / "index.html"
    target.write_text(shot.html, encoding="utf-8", newline="")
    (directory / "directed.json").write_text(
        json.dumps(shot.to_json(), indent=2), encoding="utf-8")
    return target


def score_shot_list(llm, shots: list[dict[str, Any]], total: int) -> list[dict[str, Any]]:
    """Score the shot list itself against the script and report anything under the floor."""
    payload = [{"index": s.get("index"), "kind": s.get("kind"), "text": (s.get("text") or "")[:240]}
               for s in shots]
    prompt = (
        "Score whether each shot below communicates the narration it carries, 0-100. "
        "Be strict: a shot that repeats its neighbour or says nothing specific is below 90.\n"
        f"{json.dumps(payload, ensure_ascii=False)}\n\n"
        'Reply JSON only: {"shots":[{"index":0,"relevance":0,"issue":""}]}'
    )
    data = llm.json_call(
        "You review video shot lists for relevance. Reply with JSON only.",
        prompt, max_tokens=2500, temperature=0.2)
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError:
            return []
    rows = data.get("shots") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        return []
    weak = [r for r in rows if isinstance(r, dict)
            and float(r.get("relevance", 0) or 0) < MIN_SHOT_RELEVANCE]
    return weak
