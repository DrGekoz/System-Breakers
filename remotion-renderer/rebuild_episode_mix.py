#!/usr/bin/env python3
"""Rebuild ep003's audio mix with the PIXABAY music bed (default backend).

Loads the rebuilt manifest (shots with image/tts_path/duration/text), maps
them to the pipeline's shot format, and calls crayon_lore._build_audio_mix
with MUSIC_BACKEND=pixabay. Writes audio/mix.wav + audio/voice.wav.

Usage:
  MUSIC_BACKEND=pixabay python rebuild_episode_mix.py <episode_dir>
"""
import json
import os
import sys
from pathlib import Path

EP = Path(sys.argv[1] if len(sys.argv) > 1 else
          r"F:\aaaaaVIBECODING\System Breakers\Crayon Lore\episodes\ep003")
os.environ.setdefault("MUSIC_BACKEND", "pixabay")

PIPE_DIR = Path(r"F:\aaaaaVIBECODING\System Breakers\Crayon Lore")
sys.path.insert(0, str(PIPE_DIR))
sys.path.insert(0, str(PIPE_DIR.parent))

import crayon_lore as cl  # noqa: E402

MANIFEST = EP / "manifest_rebuilt.json"


def main():
    m = json.loads(MANIFEST.read_text(encoding="utf-8"))
    shots = []
    for s in m["shots"]:
        shots.append({
            "image_path": s.get("image", ""),
            "tts_path": s.get("tts_path", ""),
            "narration": s.get("text", ""),
            "duration": s.get("duration", 2.0),
            "is_chapter": False,
            "is_key": False,
            "gap_after": 0.3,
        })
    print(f"[MIX] {len(shots)} shots, MUSIC_BACKEND={os.environ.get('MUSIC_BACKEND')}")
    result = cl._build_audio_mix(shots, 3)
    if not result or not result[0]:
        print("[MIX] FAILED")
        return 1
    mix, voice, clip_starts, *_ = result
    print(f"[MIX] mix -> {mix}")
    print(f"[MIX] voice -> {voice}")
    print(f"[MIX] {len(clip_starts)} clip starts, last at {clip_starts[-1]:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
