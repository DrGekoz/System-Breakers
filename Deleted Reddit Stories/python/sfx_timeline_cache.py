"""Fast deterministic cache identity for the standalone episode SFX timeline."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path


def source_fingerprint(episode: Path) -> str | None:
    ep = Path(episode).resolve()
    manifest_path = ep / "render_manifest.json"
    plan_path = ep / "sound_design.json"
    final_path = ep / f"{ep.name}_final.mp4"
    if not manifest_path.is_file() or not final_path.is_file():
        return None
    try:
        manifest_bytes = manifest_path.read_bytes()
        plan_bytes = plan_path.read_bytes() if plan_path.is_file() else b""
        manifest = json.loads(manifest_bytes)
        timeline = manifest.get("timeline") or []
        rows: list[tuple[str, int, int]] = []
        for item in timeline:
            raw = item.get("audio") if isinstance(item, dict) else None
            if not raw:
                continue
            path = Path(str(raw)).resolve()
            if not path.is_file():
                return None
            stat = path.stat()
            rows.append((str(path), stat.st_size, stat.st_mtime_ns))
        final_stat = final_path.stat()
        envelope = {
            "episode": str(ep),
            "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
            "sound_design_sha256": hashlib.sha256(plan_bytes).hexdigest(),
            "final_video": [str(final_path), final_stat.st_size, final_stat.st_mtime_ns],
            "audio_inputs": sorted(set(rows)),
        }
        serialized = json.dumps(envelope, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(serialized).hexdigest()
    except (OSError, ValueError, TypeError):
        return None
