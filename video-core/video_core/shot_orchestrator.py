"""Parallel shot authoring: many driver calls at once, one traceable record per shot.

Authoring a shot is dominated by LLM latency, so the wall clock is (shots / workers) x latency, not
selection cost. Ten workers turn 165 sequential writes into ~17 rounds. Every shot carries an id and
a scorecard so a single shot can be re-asked without disturbing its neighbours.

Nothing here renders. It writes shot_NNN/index.html for the timeline agent to assemble.
"""
from __future__ import annotations

import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import shot_director as sd

DEFAULT_WORKERS = 10


@dataclass
class ShotTask:
    index: int
    text: str
    start_sec: float
    duration_sec: float

    @property
    def shot_id(self) -> str:
        return f"shot_{self.index:03d}"


@dataclass
class ShotResult:
    index: int
    ok: bool
    relevance: float = 0.0
    blocks: list[dict[str, Any]] = field(default_factory=list)
    attempts: int = 0
    seconds: float = 0.0
    error: str = ""

    def to_json(self) -> dict[str, Any]:
        return {"index": self.index, "shot_id": f"shot_{self.index:03d}", "ok": self.ok,
                "relevance": self.relevance, "blocks": self.blocks, "attempts": self.attempts,
                "seconds": round(self.seconds, 2), "error": self.error}


def load_tasks(timeline_path: Path, root: Path | None = None) -> list[ShotTask]:
    """Read the episode timeline, resolving each shot's actual narration sentence.

    The timeline's `text` field holds the voice clip path, not prose, so the sentence comes from
    narration_map.json. Without this every prompt would carry 'voice\\000.wav' and the director would
    be scoring relevance against a filename.
    """
    data = json.loads(Path(timeline_path).read_text(encoding="utf-8"))
    base = Path(root) if root else Path(timeline_path).parent
    narration: dict[str, str] = {}
    for name in ("narration_map.json", "narration.json"):
        candidate = base / name
        if candidate.is_file():
            try:
                raw = json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(raw, dict):
                for key, value in raw.items():
                    if isinstance(value, str):
                        narration[str(int(key)) if str(key).isdigit() else str(key)] = value
                    elif isinstance(value, dict) and isinstance(value.get("text"), str):
                        narration[str(int(key)) if str(key).isdigit() else str(key)] = value["text"]
            if narration:
                break
    tasks: list[ShotTask] = []
    if not narration:
        # Radio keeps its narration in the accepted script, and TTS numbered the clips in that
        # exact order (cold open, then every paragraph, then the sign-off).
        scripts = sorted(base.glob("script-attempt-*.json"))
        if scripts:
            try:
                script = json.loads(scripts[-1].read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                script = {}
            lines: list[str] = []
            if script.get("cold_open"):
                lines.append(str(script["cold_open"]).strip())
            for section in script.get("sections", []) or []:
                for para in section.get("paragraphs", []) or []:
                    if str(para).strip():
                        lines.append(str(para).strip())
            if script.get("sign_off"):
                lines.append(str(script["sign_off"]).strip())
            narration = {str(i): line for i, line in enumerate(lines)}
    # Per-clip text, written at TTS time or backfilled by transcribing the clips. This is the exact
    # source: one entry per voice file, so a shot maps to the sentence actually spoken in its clip.
    clip_text: dict[str, str] = {}
    clip_file = base / "clip-text.json"
    if clip_file.is_file():
        try:
            raw_clips = json.loads(clip_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raw_clips = {}
        if isinstance(raw_clips, dict):
            for key, value in raw_clips.items():
                digits = re.sub(r"\D", "", str(key))
                if digits and isinstance(value, str):
                    clip_text[str(int(digits))] = value
    last_clip: int | None = None
    for row in data.get("shots", []):
        index = int(row["index"])
        raw_text = str(row.get("text") or row.get("narration") or "").strip()
        clip = re.search(r"n(\d+)\.(?:wav|mp3|m4a)$", raw_text.lower())
        if clip:
            last_clip = int(clip.group(1))
        # Extra shots of the same narration line carry narration=None - they belong to the most
        # recent clip, so forward-fill rather than dropping them as unmapped.
        clip_no: int | None = last_clip
        text = ""
        if clip_no is not None:
            text = clip_text.get(str(clip_no), "")
        if not text:
            text = narration.get(str(clip_no) if clip_no is not None else str(index), "")
        if not text:
            # A file path is never narration.
            if raw_text and not raw_text.lower().endswith((".wav", ".mp3", ".m4a")):
                text = raw_text
        if not text:
            continue
        tasks.append(ShotTask(index=index, text=text,
                              start_sec=float(row.get("start_sec", 0.0)),
                              duration_sec=float(row.get("duration_sec", 0.0))))
    return tasks


def _one(llm, show: str, task: ShotTask, total: int, style: dict[str, Any],
         catalogue: list[dict[str, str]], root: Path, attempts: int) -> ShotResult:
    started = time.perf_counter()
    # Driver mode suspends rather than failing, and DriverPending is a BaseException so it is not
    # caught by `except Exception`. Catch it here or one unanswered shot kills the whole pool.
    from .llm import DriverPending  # noqa: PLC0415 - avoids a circular import at module load
    try:
        shot = sd.direct_shot(llm, show, task.index, task.text, task.duration_sec, total,
                              style=style, catalogue=catalogue, attempts=attempts)
    except DriverPending as exc:
        return ShotResult(index=task.index, ok=False, seconds=time.perf_counter() - started,
                          error=f"PENDING {exc.key}")
    except sd.ShotRejected as exc:
        return ShotResult(index=task.index, ok=False, attempts=attempts,
                          seconds=time.perf_counter() - started, error=exc.feedback)
    except Exception as exc:  # noqa: BLE001 - one bad shot must not kill the pool
        return ShotResult(index=task.index, ok=False, seconds=time.perf_counter() - started,
                          error=f"{type(exc).__name__}: {exc}"[:200])
    sd.write_shot(root, shot)
    return ShotResult(index=task.index, ok=True, relevance=shot.relevance, blocks=shot.blocks,
                      attempts=attempts, seconds=time.perf_counter() - started)


def direct_episode(llm, show: str, root: Path, timeline_path: Path | None = None,
                   workers: int = DEFAULT_WORKERS, style: dict[str, Any] | None = None,
                   catalogue: list[dict[str, str]] | None = None,
                   attempts: int = 3, only: set[int] | None = None) -> dict[str, Any]:
    """Author every shot for an episode in parallel and write a report.

    `only` limits the run to specific shot indexes, which is how a rejected or revised shot gets
    re-authored without touching the rest.
    """
    root = Path(root)
    # Driver requests must live with the episode, not wherever the caller happened to be.
    os.environ["GEKZ_LLM_DIR"] = str(root)
    tasks = load_tasks(timeline_path or (root / "timeline.json"), root)
    if only is not None:
        tasks = [t for t in tasks if t.index in only]
    if not tasks:
        return {"authored": 0, "failed": 0, "results": [], "error": "no shots to author"}

    catalogue = catalogue if catalogue is not None else sd.block_catalogue()
    if style is None:
        # Channel look is what keeps the hand-written shots coherent with each other.
        try:
            from . import block_shots as _bs  # noqa: PLC0415
            style = _bs.load_brand(show) or {}
        except Exception:  # noqa: BLE001
            style = {}
    style = style or {}
    total = len(tasks)
    results: list[ShotResult] = []
    started = time.perf_counter()

    with ThreadPoolExecutor(max_workers=max(1, min(workers, 32))) as pool:
        futures = {pool.submit(_one, llm, show, task, total, style, catalogue, root, attempts): task
                   for task in tasks}
        done = 0
        for future in as_completed(futures):
            result = future.result()
            results.append(result)
            done += 1
            status = f"{result.relevance:.0f}" if result.ok else "FAILED"
            print(f"  [{done}/{total}] shot_{result.index:03d} {status} "
                  f"{result.seconds:.1f}s", flush=True)

    results.sort(key=lambda r: r.index)
    report = {
        "show": show,
        "workers": workers,
        "authored": sum(1 for r in results if r.ok),
        "failed": sum(1 for r in results if not r.ok),
        "wall_seconds": round(time.perf_counter() - started, 2),
        "mean_relevance": round(
            sum(r.relevance for r in results if r.ok) / max(1, sum(1 for r in results if r.ok)), 1),
        "below_floor": [r.index for r in results if not r.ok],
        "pending": [r.index for r in results if r.error.startswith("PENDING")],
        "results": [r.to_json() for r in results],
    }
    out = root / "shot-director-report.json"
    out.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"[director] {report['authored']} authored, {report['failed']} failed, "
          f"{report['wall_seconds']}s wall, mean relevance {report['mean_relevance']}", flush=True)
    return report
