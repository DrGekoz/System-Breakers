"""Memeify pass for GEKZ episodes (Joe, 2026-12-10).

Fullscreen one-word reaction cuts only — no pip, no text overlays. Gemma selects the
exact 1-7 word reaction span against the narration and scores relevance (95% gate),
the original video pauses while each fullscreen meme plays, meme audio is loudnorm'd
to the master, and no meme is reused within one video. The output is 1080p30 HEVC.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

MEME_REACTION = Path(os.environ.get("MEME_REACTION_DIR", r"F:\aaaaaVIBECODING\meme-reaction"))


def apply(video: str, timeline, episode_root: str, show_id: str,
          threshold: int = 8, max_reactions: int = 8) -> str | None:
    """Run selector + render over a finished episode video; return the memeified path."""
    root = Path(episode_root)
    beats = []
    for shot in timeline.shots:
        n = shot.narration
        if n and n.display_text.strip():
            beats.append({
                "i": len(beats),
                "text": n.display_text,
                "start": round(shot.start_sec, 3),
                "end": round(shot.start_sec + shot.duration_sec, 3),
            })
    if not beats:
        print("[memeify] no narration beats; skipping", flush=True)
        return None

    timings = root / "meme_timings.json"
    timings.write_text(json.dumps(beats, ensure_ascii=False), encoding="utf-8")
    reactions = root / "meme_reactions.json"
    catalog = str(MEME_REACTION / "cache")
    selector = str(MEME_REACTION / "selector.py")
    render = str(MEME_REACTION / "render.py")

    print("[memeify] selecting reactions (Gemma, 95% gate)...", flush=True)
    subprocess.run([sys.executable, selector, str(timings), catalog,
                    "--out", str(reactions), "--threshold", str(threshold),
                    "--max", str(max_reactions)],
                   check=True, cwd=str(MEME_REACTION))

    rx = json.loads(reactions.read_text(encoding="utf-8"))
    if not any(r.get("meme_id") for r in rx):
        print("[memeify] no reactions selected; keeping the un-memeified master", flush=True)
        return None

    out = root / "memeified.mp4"
    print(f"[memeify] rendering {len(rx)} fullscreen one-word reactions...", flush=True)
    subprocess.run([sys.executable, render, str(video), str(reactions), catalog,
                    "--out", str(out)],
                   check=True, cwd=str(MEME_REACTION))
    return str(out) if out.is_file() else None
