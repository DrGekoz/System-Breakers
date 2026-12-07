"""Universal pre-render asset preparation entry point.

This is the supported future-episode command. It prepares story card
mappings and intro/outro/transition source assets from an episode directory;
it does not run Synctoon or final rendering.
"""
from __future__ import annotations
import argparse
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True, type=Path)
    ap.add_argument("--config", type=Path)
    ap.add_argument("--skip-cards", action="store_true")
    ap.add_argument("--skip-narrative", action="store_true")
    ap.add_argument("--force-tts", action="store_true")
    args = ap.parse_args()
    if not args.skip_cards:
        cmd = [sys.executable, str(HERE / "prepare_story_manifest_cards.py"), "--episode", str(args.episode)]
        subprocess.run(cmd, check=True)
    if not args.skip_narrative:
        cmd = [sys.executable, str(HERE / "prepare_narrative_assets.py"), "--episode", str(args.episode)]
        if args.config:
            cmd += ["--config", str(args.config)]
        if args.force_tts:
            cmd.append("--force-tts")
        subprocess.run(cmd, check=True)
    print("[PREPARE] universal episode assets complete")


if __name__ == "__main__":
    main()
