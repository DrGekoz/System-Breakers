#!/usr/bin/env python3
"""test_layouts.py — render ONE still frame per layout catalog entry
(TerminalPromptVideo), so Joe can see each layout and we can iterate to
perfect without rendering full test videos.

Usage:
  python test_layouts.py                 # all 10 layouts
  python test_layouts.py --only quad-med # one layout
  python test_layouts.py --out out/layouts
"""
import argparse
import json
import subprocess
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parent
RR = Path("F:/aaaaaVIBECODING/System Breakers/remotion-renderer")
NPX = "C:/nvm4w/nodejs/npx.cmd"

# Minimal terminal lines so the TerminalPromptVideo composition renders.
# Frame 120 (5s @ 24fps) -> several lines typed, charts faded in.
TEST_LINES = [
    {"text": "Welcome.", "start": 0.2, "end": 1.4, "prompt": ">>", "kind": "output"},
    {"text": "Protocol accepted.", "start": 1.6, "end": 3.0, "prompt": ">>", "kind": "output"},
    {"text": "Systems online.", "start": 3.2, "end": 4.6, "prompt": ">>", "kind": "output"},
    {"text": "Initializing subconscious override module.", "start": 4.8, "end": 8.0, "prompt": ">>", "kind": "output"},
    {"text": "Scanning belief structures.", "start": 8.2, "end": 11.4, "prompt": ">>", "kind": "output"},
]


def build_manifest(layout_name: str, frame: int, out_path: Path) -> None:
    import cp_terminal_manifest as ctm
    import random

    random.seed(42)
    side, panels = ctm._design_charts({}, 0, layout_override=layout_name)
    charts = ctm._layout_panels(side, panels, 1920, 1080)
    # scrub the internal _col/_row/_sub tags (not needed by Remotion)
    for c in charts:
        for k in ("_col", "_row", "_sub"):
            c.pop(k, None)
    manifest = {
        "width": 1920,
        "height": 1080,
        "fps": 24,
        "terminalSide": side,
        "terminal": {
            "lines": TEST_LINES,
            "cursorBlink": True,
            "title": "CONSCIOUSNESS_PROTOCOL.exe",
        },
        "charts": charts,
    }
    out_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")


def render_still(manifest_path: Path, frame: int, out_png: Path) -> bool:
    """Render a single still frame with Remotion (fast, no video encode)."""
    cmd = [
        NPX, "remotion", "still", "TerminalPromptVideo", str(out_png),
        "--props", str(manifest_path),
        "--frame", str(frame),
        "--log", "error",
    ]
    r = subprocess.run(cmd, cwd=str(RR), capture_output=True, text=True, timeout=300)
    if r.returncode != 0 or not out_png.exists():
        print(f"  [FAIL] {out_png.name}: {r.stdout[-600:]}\n{r.stderr[-400:]}")
        return False
    return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="", help="only render this layout name")
    ap.add_argument("--frame", type=int, default=120, help="frame to render (5s @ 24fps)")
    ap.add_argument("--out", default="out/layouts")
    args = ap.parse_args()

    import cp_terminal_manifest as ctm

    layouts = [l["name"] for l in ctm.LAYOUT_CATALOG]
    if args.only:
        if args.only not in layouts:
            print(f"[FAIL] unknown layout '{args.only}'. Known: {layouts}")
            return 1
        layouts = [args.only]

    out_dir = PROJECT / args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp_dir = RR / "_layout_tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)

    ok = 0
    for name in layouts:
        mp = tmp_dir / f"{name}.json"
        build_manifest(name, args.frame, mp)
        png = out_dir / f"{name}.png"
        print(f"[{name}] rendering frame {args.frame}...")
        if render_still(mp, args.frame, png):
            print(f"  [OK] {png}")
            ok += 1
        else:
            print(f"  [FAIL] {name}")

    print(f"\n{ok}/{len(layouts)} layouts rendered -> {out_dir}")
    return 0 if ok == len(layouts) else 1


if __name__ == "__main__":
    sys.exit(main())
