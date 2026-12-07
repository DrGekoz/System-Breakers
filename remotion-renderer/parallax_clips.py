#!/usr/bin/env python3
"""
parallax_clips.py — 2.5D parallax clip generator for the Remotion pipeline.

Renders each shot image as a parallax animation using DepthFlow (BrokenSource)
with DepthAnythingV2 depth estimation + H.265 NVENC GPU encoding + TurboPipe
zero-copy frame piping.

All 4 slide motions (left, right, up, down) are concatenated into one clip per
shot, producing a rich parallax sequence that shows clear depth separation.

Output layout:
  <episode_dir>/parallax/<shot_index>.mp4

Usage:
  python parallax_clips.py --shots manifest_shots.json \
      --out-dir episodes/ep013/parallax \
      [--fps 24 --width 1920 --height 1080 --model large]

Env:
  PARALLAX_PYTHON — python interpreter with depthflow installed (default: the
  ComfyUI embedded python which already has depthflow + CUDA torch).
  DEPTHFLOW_MODEL — default depth model (small|base|large|giant, default: large).
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path


def _comfy_python() -> str:
    """The ComfyUI embedded python (has depthflow + torch + CUDA)."""
    cand = os.environ.get("PARALLAX_PYTHON", "")
    if cand and os.path.isfile(cand):
        return cand
    for p in [
        r"F:\ComfyUI_windows_portable\python_embeded\python.exe",
    ]:
        if os.path.isfile(p):
            return p
    return sys.executable


# Path to depthflow_render.py (same directory as this file)
_RENDERER = Path(__file__).parent / "depthflow_render.py"
_PY = _comfy_python()

DEFAULT_MODEL = os.environ.get("DEPTHFLOW_MODEL", "large")


def render_shot_clip(image_path: str, out_clip: str, duration: float,
                     fps: int = 24, width: int = 2560, height: int = 1440,
                     model: str = DEFAULT_MODEL, motion: str = "slide_left") -> bool:
    """Render one shot's parallax clip via depthflow_render.py.

    motion: single slide direction (slide_left/right/up/down). The caller
    cycles through motions across shots for variety.
    """
    if not os.path.isfile(image_path):
        print(f"  [PARALLAX] image missing: {image_path}")
        return False
    cmd = [
        _PY, str(_RENDERER), image_path,
        "--output", out_clip,
        "--time", str(max(float(duration), 0.10)),
        "--fps", str(fps),
        "--width", str(width),
        "--height", str(height),
        "--model", model,
        "--motion", motion,
    ]
    os.makedirs(os.path.dirname(out_clip), exist_ok=True)
    print(f"  [PARALLAX] depthflow {os.path.basename(image_path)} "
          f"{duration:.1f}s model={model} motion={motion}")
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    except subprocess.TimeoutExpired:
        print("  [PARALLAX] shot timed out (900s)")
        return False
    if r.returncode == 0 and os.path.isfile(out_clip) and os.path.getsize(out_clip) > 2000:
        # Hard duration gate: parallax must end exactly with its matching TTS.
        exact = out_clip + ".exact.mp4"
        norm = subprocess.run(["ffmpeg","-y","-v","error","-i",out_clip,
                               "-t",f"{float(duration):.6f}","-an",
                               "-c:v","hevc_nvenc","-preset","p4","-rc","cbr",
                               "-pix_fmt","yuv420p",exact],capture_output=True,text=True,timeout=600)
        if norm.returncode != 0 or not os.path.isfile(exact):
            print(f"  [PARALLAX] exact-duration normalization failed: {norm.stderr[-300:]}")
            return False
        os.replace(exact,out_clip)
        probe = subprocess.run(["ffprobe","-v","error","-show_entries","format=duration",
                                "-of","default=noprint_wrappers=1:nokey=1",out_clip],capture_output=True,text=True)
        actual = float(probe.stdout.strip() or 0)
        if abs(actual - float(duration)) > (1.0 / max(fps, 1)):
            print(f"  [PARALLAX] duration mismatch target={duration:.6f} actual={actual:.6f}")
            return False
        if motion == "perfect_loop":
            normalized = out_clip + ".30s.mp4"
            trim = subprocess.run(["ffmpeg","-y","-i",out_clip,"-t","30.000","-an","-c:v","hevc_nvenc","-preset","p4","-cq","19","-rc","cbr","-pix_fmt","yuv420p",normalized],capture_output=True,text=True,timeout=300)
            if trim.returncode != 0 or not os.path.isfile(normalized):
                print(f"  [PARALLAX] 30s normalization failed: {(trim.stdout+trim.stderr)[-400:]}")
                return False
            os.replace(normalized,out_clip)
        return True
    print(f"  [PARALLAX] shot fail: {(r.stdout + r.stderr)[-400:]}")
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--shots", required=True, help="JSON list of {image, duration}")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--width", type=int, default=2560,
                    help="output width (default: 2560 = 1440p landscape)")
    ap.add_argument("--height", type=int, default=1440,
                    help="output height (default: 1440 = 1440p landscape)")
    ap.add_argument("--model", default=DEFAULT_MODEL,
                    choices=("small", "base", "large", "giant"),
                    help="DepthAnythingV2 model size (default: DEPTHFLOW_MODEL or large)")
    ap.add_argument("--limit", type=int, default=0, help="0=all, N=first N shots")
    ap.add_argument("--skip-existing", action="store_true")
    ap.add_argument("--perfect-loop", action="store_true",
                    help="render a 30-second closed circular loop instead of shot-length motion")
    args = ap.parse_args()

    shots = json.loads(Path(args.shots).read_text(encoding="utf-8"))
    os.makedirs(args.out_dir, exist_ok=True)

    # Cycle through the 4 slide motions across shots (variety without 4-way mashup)
    MOTION_CYCLE = ["slide_left", "slide_right", "slide_up", "slide_down"]

    ok = 0
    fail = 0
    for i, shot in enumerate(shots):
        if args.limit and i >= args.limit:
            break
        img = shot.get("image") or shot.get("image_path") or ""
        if not os.path.isfile(img):
            print(f"  [{i}] skip missing image {img}")
            fail += 1
            continue
        dur = float(shot.get("duration") or shot.get("tts_duration") or
                    _audio_duration(shot) or 3.0)
        if args.perfect_loop:
            dur = 30.0
        out = os.path.join(args.out_dir, f"shot_{i:03d}.mp4")
        if args.skip_existing and os.path.isfile(out) and os.path.getsize(out) > 2000:
            print(f"  [{i}] exists, skip")
            ok += 1
            continue
        motion = "perfect_loop" if args.perfect_loop else MOTION_CYCLE[i % len(MOTION_CYCLE)]
        if render_shot_clip(img, out, dur, args.fps, args.width,
                            args.height, args.model, motion):
            ok += 1
        else:
            fail += 1
    print(f"[PARALLAX] done: {ok} ok, {fail} failed")
    return 0 if fail == 0 else 1


def _audio_duration(shot: dict) -> float | None:
    """Try to read WAV duration from tts_path (falls back gracefully)."""
    p = shot.get("tts_path")
    if not p or not os.path.isfile(p):
        return None
    try:
        import wave
        with wave.open(p, "rb") as w:
            return w.getnframes() / max(w.getframerate(), 1)
    except Exception:
        return None


if __name__ == "__main__":
    sys.exit(main())
