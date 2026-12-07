#!/usr/bin/env python3
"""Render ep003 via remotion_wire with the rebuilt manifest (pixabay mix,
all-99 unique images, keyword booms, typewriter chapters, chapter parallax).

Usage:
  python render_ep003.py
"""
import json
import os
import sys
from pathlib import Path

EP = Path(r"F:\aaaaaVIBECODING\System Breakers\Crayon Lore\episodes\ep003")
PIPE_DIR = Path(r"F:\aaaaaVIBECODING\System Breakers\Crayon Lore")
sys.path.insert(0, str(PIPE_DIR))
sys.path.insert(0, str(PIPE_DIR.parent))

import remotion_wire  # noqa: E402

OUT = EP / "video" / "ep003.mp4"


def main():
    m = json.loads((EP / "manifest_rebuilt.json").read_text(encoding="utf-8"))
    shots = []
    for i, s in enumerate(m["shots"]):
        shots.append({
            "image_path": s.get("image", ""),
            "tts_path": s.get("tts_path", ""),
            "narration": s.get("text", ""),
            "duration": s.get("duration", 2.0),
            "gap_after": 0.3,
        })
    events = []
    for ev in m["events"]:
        if ev["kind"] == "chapter":
            events.append({
                "kind": "chapter",
                "chapter_num": ev["chapterNum"],
                "chapterNum": ev["chapterNum"],
                "title": ev["title"],
                "start": ev["start"],
                "end": ev["end"],
                "has_artwork": ev.get("hasArtwork", False),
                "artwork_path": ev.get("artwork", ""),
            })
        elif ev["kind"] == "keyword":
            events.append(ev)

    ok, out = remotion_wire.render_video(
        shots, events, str(EP / "audio" / "mix.wav"), str(OUT),
        width=2560, height=1440, fps=24,
        parallax=True, episode_dir=str(EP),
        pipeline="crayon-lore ep003 (pixabay + parallax)",
        fallback=None,
    )
    print(f"[RENDER] ok={ok} out={out}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
