"""DRS gates for safe reuse of Synctoon segments rendered with the Geko cache."""
from __future__ import annotations

import json
import os
from pathlib import Path

FRAME_CACHE_RECEIPT_SCHEMA = "drs-synctoon-adaptive-frame-cache/1"


def adaptive_cache_receipt_current(segment_dir: str | Path, expected_cache_root: str | Path | None = None,
                                   expected_renderer_version: str | None = None) -> bool:
    """Return true only when the segment's complete frame map is cache-backed."""
    segment_dir = Path(segment_dir)
    state_dir = segment_dir / "synctoon_state"
    manifest_path = state_dir / "frame_cache_manifest.json"
    frame_info_path = state_dir / "frameCreationInfo.json"
    checklist_path = segment_dir / "segment_checklist.json"
    try:
        receipt = json.loads(manifest_path.read_text(encoding="utf-8"))
        frame_info = json.loads(frame_info_path.read_text(encoding="utf-8"))
        checklist = json.loads(checklist_path.read_text(encoding="utf-8"))
        timing = json.loads((segment_dir / "segment_timing.json").read_text(encoding="utf-8"))
        if receipt.get("schema") != FRAME_CACHE_RECEIPT_SCHEMA or not receipt.get("verified"):
            return False
        if timing.get("schema") != "drs-synctoon-stage-timing/1" or timing.get("status") != "complete":
            return False
        required_timing = {"synctoon_alignment_and_frame_generation", "frame_map_and_numbered_png_staging",
                           "ffmpeg_transparent_qtrle_encode", "ffmpeg_background_audio_composite", "ffmpeg_cached_effect_pass"}
        if not required_timing.issubset((timing.get("stage_seconds") or {}).keys()):
            return False
        if expected_renderer_version and receipt.get("renderer_version") != expected_renderer_version:
            return False
        if checklist.get("frame_cache", {}).get("verified") is not True:
            return False
        if expected_renderer_version and checklist.get("frame_cache", {}).get("renderer_version") != expected_renderer_version:
            return False
        cache_root = Path(receipt["cache_root"]).resolve()
        if expected_cache_root is not None and cache_root != Path(expected_cache_root).resolve():
            return False
        frame_map = {str(k): str(v) for k, v in (frame_info.get("frame_key") or {}).items()}
        if frame_map != receipt.get("frame_index_to_cache_key"):
            return False
        if len(frame_map) != int(receipt.get("frame_count", -1)):
            return False
        entries = receipt.get("entries") or {}
        if len(entries) != int(receipt.get("unique_cached_frames", -1)):
            return False
        if sum(int(entry.get("timeline_uses", 0)) for entry in entries.values()) != len(frame_map):
            return False
        segment_frames = (state_dir / "video_frames").resolve()
        if set(frame_map.values()) - set(entries):
            return False
        for key, entry in entries.items():
            cached = Path(entry["cache_png"]).resolve()
            local = Path(entry["segment_png"]).resolve()
            if cached.parent != cache_root or not cached.is_file() or cached.stat().st_size <= 0:
                return False
            if not cached.with_suffix(".json").is_file():
                return False
            if not local.is_relative_to(segment_frames) or not local.is_file() or local.stat().st_size != cached.stat().st_size:
                return False
            if entry.get("segment_link_method") == "hardlink" and not os.path.samefile(cached, local):
                return False
        return True
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        return False
