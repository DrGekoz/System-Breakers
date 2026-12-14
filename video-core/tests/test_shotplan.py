"""Adapter contract between video-core and the shot library.

Regression: the library writes ``segments.json`` inside its work dir
(``<episode>/shotlib/shots/``) but this adapter only read ``<episode>/shotlib/``.
The mismatch made ``timeline_from_manifest`` return None *after* a complete 4K
master had been rendered, so episode.py fell back to the legacy motion path and
re-rendered the whole episode (GEKZ Radio ep001, 2026-12-06).
"""
from __future__ import annotations

import json

from video_core import shotplan


def _manifest(**over):
    row = {
        "index": 0, "segment": "shots/a.mp4", "duration_sec": 5.0,
        "start_sec": 0.0, "template": "hyperframes/typewriter", "beats": [],
    }
    row.update(over)
    return {"episode_shots": 1, "total_frames": 150, "total_seconds": 5.0, "shots": [row]}


def _write(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_manifest_at_episode_root_is_found(tmp_path):
    _write(tmp_path / "shotlib" / "segments.json", _manifest())
    tl = shotplan.timeline_from_manifest(tmp_path, [])
    assert tl is not None and len(tl.shots) == 1


def test_manifest_inside_the_shots_work_dir_is_found(tmp_path):
    """The location the library actually writes to."""
    _write(tmp_path / "shotlib" / "shots" / "segments.json", _manifest(duration_sec=7.5))
    tl = shotplan.timeline_from_manifest(tmp_path, [])
    assert tl is not None
    assert len(tl.shots) == 1
    assert tl.shots[0].duration_sec == 7.5


def test_missing_manifest_still_returns_none(tmp_path):
    (tmp_path / "shotlib").mkdir()
    assert shotplan.timeline_from_manifest(tmp_path, []) is None


def _row(i, path=None, template=None):
    return {
        "index": i,
        "segment": path or f"seg/{i:03d}.mp4",
        "duration_sec": 5.0,
        "start_sec": i * 5.0,
        "template": template or f"engine/t{i}",
        "beats": [],
    }


def test_missing_segments_lists_files_not_on_disk(tmp_path):
    present = tmp_path / "seg" / "000.mp4"
    present.parent.mkdir()
    present.write_bytes(b"x")
    _write(tmp_path / "shotlib" / "shots" / "segments.json",
           {"shots": [_row(0, str(present)), _row(1, str(tmp_path / "seg" / "001.mp4"))]})
    missing = shotplan.missing_segments(tmp_path)
    assert len(missing) == 1 and missing[0].endswith("001.mp4")


def test_coverage_detects_a_looped_episode(tmp_path):
    loop = str(tmp_path / "seg" / "000.mp4")
    _write(tmp_path / "shotlib" / "shots" / "segments.json",
           {"shots": [_row(i, loop, "engine/loop") for i in range(12)]})
    cov = shotplan.coverage(tmp_path)
    assert cov["shots"] == 12
    assert cov["unique_segments"] == 1
    assert cov["reused_segments"] == 11
    assert cov["unique_templates"] == 1


def test_coverage_of_a_varied_episode_has_no_reuse(tmp_path):
    _write(tmp_path / "shotlib" / "shots" / "segments.json",
           {"shots": [_row(i) for i in range(8)]})
    cov = shotplan.coverage(tmp_path)
    assert cov["reused_segments"] == 0
    assert cov["unique_templates"] == 8
