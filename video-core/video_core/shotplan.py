"""Bridge between video-core's episode runner and the shot library.

The library owns picture, sound and the 4K60 finish; this adapter owns the contract with the rest of
the pipeline:

  * video-core ``Clip`` objects go in, a rendered master comes out;
  * a ``Timeline`` is synthesised from the render manifest so captions, metadata and publishing keep
    working exactly as they do today;
  * a failure raises. There is no silent fallback: the legacy motion path draws two assets on a loop
    and must be opt-in (``SHOT_ENGINE_FORCE_LEGACY=1``), never an automatic rescue (Joe, 2026-12-06).
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from . import config

SHOTLIB_PYTHON = Path(
    os.environ.get("SHOTLIB_PYTHON", r"F:\aaaaaVIBECODING\System Breakers\shot-library\python")
)


def available() -> bool:
    return (SHOTLIB_PYTHON / "shotlib" / "builder.py").is_file()


def _import_shotlib():
    if str(SHOTLIB_PYTHON) not in sys.path:
        sys.path.insert(0, str(SHOTLIB_PYTHON))
    import shotlib.builder as builder  # noqa: PLC0415
    from shotlib import assignment, beats as beats_mod, catalogue  # noqa: F401,PLC0415

    return builder


def shot_engine() -> str:
    """'library' (default) or 'legacy'."""
    return (os.environ.get("SHOT_ENGINE") or "library").strip().lower()


def clips_payload(clips) -> list[dict]:
    """video-core Clip -> the plain dicts the library expects (paragraphs preserved)."""
    out = []
    paragraph = 0
    for clip in clips:
        text = getattr(clip, "display_text", None) or getattr(clip, "text", "") or ""
        # a paragraph break is a blank line in the narration text; the chunker keeps order
        if "\n\n" in (getattr(clip, "text", "") or ""):
            paragraph += 1
        out.append({
            "path": str(getattr(clip, "path", "")),
            "text": text,
            "duration_sec": float(getattr(clip, "duration_sec", 0.0) or 0.0),
            "paragraph": paragraph,
        })
    return out


def build(
    episode_root: Path,
    show_id: str,
    clips,
    show_name: str,
    music: Path | None,
    context: dict | None = None,
    seed: str = "",
    finish_4k: bool | None = None,
    target_beat_sec: float = 8.0,
) -> dict:
    """Render one episode through the library. Raises on failure — the caller falls back."""
    if not available():
        raise RuntimeError(f"shot library not found at {SHOTLIB_PYTHON}")
    builder = _import_shotlib()

    work = Path(episode_root) / "shotlib"
    work.mkdir(parents=True, exist_ok=True)
    # 1080p30 native (Joe, 2026-12-10): the 4K60 finish is removed. SHOT_FINISH_4K=1
    # deliberately re-enables it only when that is wanted.
    want_4k = (os.environ.get("SHOT_FINISH_4K", "0") == "1") if finish_4k is None else finish_4k

    result = builder.build(
        episode_dir=work,
        clips=clips_payload(clips),
        show_name=show_name,
        music=music,
        context={**(context or {}), "show": show_name, "show_id": show_id},
        seed=seed or show_id,
        finish_4k=want_4k,
        target_beat_sec=target_beat_sec,
    )
    return result.as_dict()


def find_manifest(episode_root: Path) -> Path | None:
    """The library's segment manifest, wherever the two sides happen to write it."""
    candidates = [
        Path(episode_root) / "shotlib" / "segments.json",
        Path(episode_root) / "shotlib" / "shots" / "segments.json",
    ]
    return next((p for p in candidates if p.is_file()), None)


def _manifest_rows(episode_root: Path) -> list[dict]:
    path = find_manifest(episode_root)
    if path is None:
        return []
    return json.loads(path.read_text(encoding="utf-8")).get("shots") or []


def missing_segments(episode_root: Path) -> list[str]:
    """Rendered files the manifest claims but which are not on disk."""
    return [str(r.get("segment")) for r in _manifest_rows(episode_root)
            if not Path(str(r.get("segment") or "")).is_file()]


def coverage(episode_root: Path) -> dict:
    """How varied the picture actually is, so a looped episode can never ship."""
    rows = _manifest_rows(episode_root)
    segments = [str(r.get("segment") or "") for r in rows]
    return {
        "shots": len(rows),
        "unique_segments": len(set(segments)),
        "reused_segments": len(segments) - len(set(segments)),
        "unique_templates": len({r.get("template") for r in rows}),
    }


def timeline_from_manifest(episode_root: Path, clips) -> "Any":
    """Rebuild a video-core Timeline from the shot manifest so captions stay frame-accurate.

    The library writes ``segments.json`` into its work dir (``<episode>/shotlib/shots/``)
    while this adapter used to read ``<episode>/shotlib/``. One directory of drift meant a
    perfect 4K master was thrown away and the whole episode re-rendered through the legacy
    motion path, so both locations are accepted.
    """
    manifest_path = find_manifest(episode_root)
    if manifest_path is None:
        return None
    try:
        from .timeline import Shot, Timeline  # noqa: PLC0415
        from .audio_class import MixPlan  # noqa: PLC0415
    except ImportError:
        return None

    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    by_path = {str(getattr(c, "path", "")): c for c in clips}
    shots = []
    for row in data.get("shots", []):
        clip = None
        for beat_clip in row.get("beats") or []:
            clip = clip or by_path.get(str(beat_clip))
        if clip is None:
            # manifest rows carry the beat index; fall back to the first unused clip in order
            idx = int(row.get("index", 0))
            ordered = list(by_path.values())
            clip = ordered[idx] if idx < len(ordered) else None
        shots.append(Shot(
            index=int(row["index"]),
            kind="narration",
            duration_sec=float(row["duration_sec"]),
            visual=Path(row["segment"]),
            motion="none",
            narration=clip,
            mix=MixPlan(music="ours", narration="over"),
            label=row.get("template", ""),
            _start=float(row["start_sec"]),
        ))
    return Timeline(shots)
