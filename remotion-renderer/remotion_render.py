#!/usr/bin/env python3
"""
remotion_render.py — master orchestrator for the Remotion rendering engine.

Pipeline:
  1. Build the manifest from pipeline data (render_manifest.build_manifest)
  2. Optionally pre-render 2.5D parallax clips per shot (parallax_clips)
  3. Copy all assets (shots, audio mix, parallax clips, SFX) into
     remotion-renderer/public/ (staticFile() requires them there)
  4. Run `npx remotion render SplitNodeVideo out.mp4 --props=manifest.json`

Usage:
  python remotion_render.py --episode-dir episodes/ep013 \
      --state .resume_state.json --out episodes/ep013/ep013_remotion.mp4 \
      [--parallax] [--parallax-slices 5] [--no-waveform]

Environment:
  REMOTION_DIR — remotion-renderer project dir (default: alongside this file)
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REMOTION_DIR = Path(os.environ.get("REMOTION_DIR", HERE))

sys.path.insert(0, str(HERE))
import render_manifest  # noqa: E402


def _copy_into_public(public_dir: Path, rel: str, src: str) -> str:
    """Copy an asset into public/<rel> and return the staticFile-relative path."""
    src = Path(src)
    if not src.is_file():
        return rel  # leave as-is; Remotion will fail loudly if truly needed
    dst = public_dir / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    if os.path.abspath(dst) != os.path.abspath(src):
        shutil.copy2(src, dst)
    return rel


def _run_remotion(manifest: dict, out_path: str, cwd: Path) -> bool:
    """Run npx remotion render with the manifest as props."""
    # write manifest into the project (Remotion reads --props from a file)
    props_path = cwd / "manifest_input.json"
    props_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    cmd = [
        "npx", "remotion", "render", "SplitNodeVideo", out_path,
        "--props", str(props_path),
    ]
    r = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=7200)
    if r.returncode != 0:
        print("[REMOTION] FAILED")
        print(r.stdout[-2000:])
        print(r.stderr[-2000:])
        return False
    return os.path.isfile(out_path) and os.path.getsize(out_path) > 1000


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode-dir", required=True)
    ap.add_argument("--state", default=".resume_state.json")
    ap.add_argument("--out", default="", help="output mp4 (default: <episode_dir>/epXXX_remotion.mp4)")
    ap.add_argument("--width", type=int, default=2560,
                    help="output width (default: 2560 = 1440p)")
    ap.add_argument("--height", type=int, default=1440,
                    help="output height (default: 1440 = 1440p)")
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--parallax", action="store_true", help="pre-render 2.5D parallax clips per shot")
    ap.add_argument("--parallax-slices", type=int, default=5)
    ap.add_argument("--parallax-push", type=float, default=25)
    ap.add_argument("--skip-parallax-existing", action="store_true")
    ap.add_argument("--audio", default="", help="explicit audio mix path")
    args = ap.parse_args()

    ep_dir = Path(args.episode_dir)
    if not ep_dir.is_dir():
        print(f"[FAIL] episode dir missing: {ep_dir}")
        return 1

    # 1. manifest — load state + build
    state_path = ep_dir / args.state
    if not state_path.is_file():
        state_path = Path(args.state)
    if not state_path.is_file():
        print(f"[FAIL] no resume state at {state_path}")
        return 1
    state = json.loads(state_path.read_text(encoding="utf-8"))
    shots = state.get("shots") or state.get("shot_list") or []
    title_events = state.get("title_events") or state.get("events") or []
    audio_mix = args.audio or str(ep_dir / "mix.wav")
    if not Path(audio_mix).is_file():
        audio_mix = ""
    manifest = render_manifest.build_manifest(
        shots, title_events, audio_mix, str(REMOTION_DIR / "manifest_input.json"),
        args.width, args.height, args.fps, ep_dir,
    )

    # 2. optional parallax clips
    if args.parallax:
        shots_json = REMOTION_DIR / "manifest_shots.json"
        shots_json.write_text(json.dumps(manifest["shots"], indent=2), encoding="utf-8")
        pdir = ep_dir / "parallax"
        cmd = [
            sys.executable, str(HERE / "parallax_clips.py"),
            "--shots", str(shots_json),
            "--out-dir", str(pdir),
            "--fps", str(args.fps),
            "--width", str(args.width),
            "--height", str(args.height),
            "--model", "large",
        ]
        if args.skip_parallax_existing:
            cmd.append("--skip-existing")
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=7200)
        print(r.stdout[-1000:])
        if r.returncode != 0:
            print(r.stderr[-500:])
            print("[PARALLAX] failed - continuing with Ken Burns fallback")

        # 2b. chapter card artwork parallax (chapter cards should also be parallax)
        chap_dir = ep_dir / "parallax_chapters"
        chap_dir.mkdir(parents=True, exist_ok=True)
        for ev in manifest.get("events", []):
            if ev.get("kind") != "chapter" or not ev.get("artwork"):
                continue
            src = ev["artwork"]
            if not os.path.isfile(src):
                continue
            cnum = ev.get("chapterNum", 0)
            out = chap_dir / f"chap_{cnum:02d}.mp4"
            if out.is_file() and out.stat().st_size > 2000:
                continue
            dur = max((ev.get("end") or ev.get("start", 0) + 5) - ev.get("start", 0), 2.0)
            ccmd = [
                sys.executable, str(HERE / "depthflow_render.py"), src,
                "--output", str(out),
                "--time", str(min(dur, 6.0)),  # cap chapter parallax at 6s
                "--fps", str(args.fps),
                "--width", str(args.width),
                "--height", str(args.height),
                "--model", "large",
                "--motion", "slide_left",
            ]
            cr = subprocess.run(ccmd, capture_output=True, text=True, timeout=900)
            if cr.returncode == 0 and out.is_file() and out.stat().st_size > 2000:
                ev["parallax_video"] = str(out)
                print(f"[PARALLAX] chapter {cnum} -> {out}")
            else:
                print(f"[PARALLAX] chapter {cnum} failed: {(cr.stdout + cr.stderr)[-300:]}")

        # rebuild manifest so shots reference the new clips
        manifest = render_manifest.build_manifest(
            shots, title_events, audio_mix, str(REMOTION_DIR / "manifest_input.json"),
            args.width, args.height, args.fps, ep_dir,
        )
        # restore parallax_video on chapter events (build_manifest rebuilds events)
        for ev in manifest.get("events", []):
            if ev.get("kind") == "chapter" and ev.get("chapterNum") is not None:
                pv = chap_dir / f"chap_{ev['chapterNum']:02d}.mp4"
                if pv.is_file() and pv.stat().st_size > 2000:
                    ev["parallax_video"] = str(pv)

    # 3. copy assets into public/ AND rewrite manifest paths to be
    #    staticFile-relative (the renderer serves them from public/)
    public_dir = REMOTION_DIR / "public"
    for i, shot in enumerate(manifest["shots"]):
        if shot.get("video"):
            _copy_into_public(public_dir, f"parallax/shot_{i:03d}.mp4", shot["video"])
            shot["video"] = f"parallax/shot_{i:03d}.mp4"
        if shot.get("image"):
            _copy_into_public(public_dir, f"shots/shot_{i:03d}.png", shot["image"])
            shot["image"] = f"shots/shot_{i:03d}.png"
    if manifest.get("audioMix"):
        _copy_into_public(public_dir, "audio/mix.wav", manifest["audioMix"])
        manifest["audioMix"] = "audio/mix.wav"
    # chapter card artwork (parallax clip if available, else static image)
    for ev in manifest.get("events", []):
        if ev.get("kind") == "chapter":
            pv = ev.get("parallax_video")
            if pv and os.path.isfile(pv):
                rel = f"artwork/chap_{ev.get('chapterNum', 0):02d}.mp4"
                _copy_into_public(public_dir, rel, pv)
                ev["artwork"] = rel
                ev["artwork_is_video"] = True
            elif ev.get("artwork") and os.path.isfile(ev["artwork"]):
                src = ev["artwork"]
                rel = f"artwork/chap_{ev.get('chapterNum', 0):02d}.png"
                _copy_into_public(public_dir, rel, src)
                ev["artwork"] = rel
    # SFX library
    sfx_src = HERE.parent / "cinematic_sounds"
    if sfx_src.is_dir():
        for f in os.listdir(sfx_src):
            _copy_into_public(public_dir, f"cinematic_sounds/{f}", str(sfx_src / f))
    # persist the rewritten manifest
    (REMOTION_DIR / "manifest_input.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8")

    # 4. remotion render
    out = args.out or str(ep_dir / f"ep{ep_dir.name[-3:]}_remotion.mp4")
    ok = _run_remotion(manifest, out, REMOTION_DIR)
    if ok:
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
