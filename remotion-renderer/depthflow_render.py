"""DepthFlow parallax clip renderer with GPU encoding (H.265 NVENC).

Replaces parallax-maker. Uses DepthAnythingV2 (Large model for high-quality
depth maps, artifact-free edges) + H.265 NVENC hardware encoding.

Motion styles (all 4 slides — zooms dropped per user feedback that zoom-only
doesn't show parallax separation):
  - slide_left:  lateral pan left (foreground slides right)
  - slide_right: lateral pan right
  - slide_up:    vertical tilt up
  - slide_down:  vertical tilt down
  - perfect_loop: smooth circular camera orbit; frame 0 and final frame match

Usage (called by parallax_clips.py or directly):
  python depthflow_render.py IMAGE --output out.mp4 --time DUR [--motion all|slide_left|slide_right|slide_up|slide_down] [--model small|small|large|giant]

The `all` motion mode renders all 4 slides and concatenates them into one
clip (each style takes 1/N of the total duration), producing richer parallax
animation in a single clip.
"""
import argparse
import math
import os
import subprocess
import sys
from pathlib import Path
from typing import Literal

# Direct launches from the system Python must re-exec in the ComfyUI embedded
# environment, which contains DepthFlow, CUDA torch, and the depth model stack.
_COMFY_PYTHON = os.environ.get("PARALLAX_PYTHON", r"F:\ComfyUI_windows_portable\python_embeded\python.exe")
if os.path.isfile(_COMFY_PYTHON) and sys.executable.lower() != _COMFY_PYTHON.lower() and not os.environ.get("DSSC_DEPTHFLOW_REEXEC"):
    env = os.environ.copy(); env["DSSC_DEPTHFLOW_REEXEC"] = "1"
    raise SystemExit(subprocess.call([_COMFY_PYTHON, __file__, *sys.argv[1:]], env=env))

from attrs import define
from depthflow.scene import DepthScene
from depthflow.estimators.anything import DepthAnythingV2


SLIDE_MOTIONS = ["slide_left", "slide_right", "slide_up", "slide_down"]

MOTION_LABELS = {
    "slide_left":  ("slide-left",   (-1, 0)),
    "slide_right": ("slide-right",  ( 1, 0)),
    "slide_up":    ("slide-up",     ( 0, -1)),
    "slide_down":  ("slide-down",   ( 0,  1)),
}


def _make_model(size: str):
    """Return a DepthAnythingV2 estimator with the requested model size."""
    m = DepthAnythingV2()
    if hasattr(m, "Model"):
        model_enum = m.Model
        size_map = {"small": model_enum.Small, "base": model_enum.Base,
                    "large": model_enum.Large, "giant": model_enum.Giant}
        if size in size_map:
            m.model = size_map[size]
    return m


@define
class SlideScene(DepthScene):
    """DepthScene subclass with 4-directional slide animation + parallax.

    Duration-adaptive motion (Joe 2026-08-23): the offset travels the SAME
    full amplitude regardless of shot length, using an ease-in-out curve.
    A 5s shot and a 15s shot both sweep the full travel distance, so the
    perceived acceleration is uniform across shots. Guardrails:
      - ease-in-out curve (no hard start/stop -> no jerk artifacts)
      - amplitude scaled down slightly for very short shots (<3s)
      - amplitude capped for very long shots (>30s) to avoid over-travel
    """
    motion: str = "slide_left"
    amp: float = float(os.environ.get("DEPTHFLOW_AMP", "0.70"))
    parallax_height: float = float(os.environ.get("DEPTHFLOW_HEIGHT", "0.15"))

    def _ease_in_out(self, p: float) -> float:
        """Smoothstep (ease-in-out): 0 at p=0, 1 at p=1, gentle at both ends."""
        p = max(0.0, min(1.0, p))
        return p * p * (3.0 - 2.0 * p)

    def update(self) -> None:
        t = self.runtime if self.runtime > 0 else 1.0
        # tau is normalized time 0..1 (cycle = tau * 2pi — NOT elapsed seconds)
        p = self.tau

        # Duration-aware amplitude guardrails
        amp = self.amp
        if t < 3.0:
            amp *= 0.6          # very short shots: less travel (avoid jerk)
        elif t > 30.0:
            amp *= 0.7          # very long shots: cap travel (avoid over-motion)

        # Set parallax intensity once
        self.state.height = self.parallax_height

        if self.motion in ("perfect_loop", "circular_loop"):
            # One complete closed orbit. tau is normalized [0,1), so the
            # first and final encoded frame both land at the same camera state.
            angle = 2.0 * math.pi * p
            self.state.offset = (amp * math.sin(angle), amp * 0.62 * math.cos(angle) - amp * 0.62)
            return

        # Ease-in-out sweep so motion is uniform regardless of duration
        e = self._ease_in_out(p)

        if self.motion == "slide_left" or self.motion == "all_left":
            self.state.offset = (-amp * e, 0.0)
        elif self.motion == "slide_right" or self.motion == "all_right":
            self.state.offset = (amp * e, 0.0)
        elif self.motion == "slide_up" or self.motion == "all_up":
            self.state.offset = (0.0, -amp * e)
        elif self.motion == "slide_down" or self.motion == "all_down":
            self.state.offset = (0.0, amp * e)


def render_clip(image: str, out: str, motion: str, duration: float,
                fps: int, width: int, height: int, model_size: str):
    """Render a single parallax clip using DepthFlow + H.265 NVENC."""
    scene = SlideScene(backend="headless")
    scene.ffmpeg.h265_nvenc(preset="p4", cq=19, rate_control="cbr")
    scene.input(image=image)
    scene.estimator = _make_model(model_size) if model_size != "small" else scene.estimator
    scene.motion = motion
    scene.state.height = scene.parallax_height
    scene.state.sticky = True
    scene.main(
        output=out,
        time=duration,
        fps=fps,
        width=width,
        height=height,
        ssaa=1.0,
    )
    _release(scene)


def _release(scene):
    try: scene.opengl.release()
    except Exception: pass
    try: scene.close()
    except Exception: pass


def render_all_slides(image: str, out: str, duration: float, fps: int,
                      width: int, height: int, model_size: str):
    """Render all 4 slide motions concatenated into one clip.

    Each slide gets duration/4 seconds. Clips are joined via ffmpeg.
    """
    import tempfile, subprocess, json

    total = duration
    seg_dur = total / 4.0
    tmp = Path(tempfile.mkdtemp(prefix="df_seg_"))
    seg_paths = []

    for i, m in enumerate(SLIDE_MOTIONS):
        seg_out = str(tmp / f"seg_{i}.mp4")
        print(f"  [DEPTHFLOW] {MOTION_LABELS[m][0]} ({seg_dur:.1f}s)")
        render_clip(image, seg_out, m, seg_dur, fps, width, height, model_size)
        seg_paths.append(seg_out)

    # Concatenate with h265_nvenc
    import shutil
    list_file = str(tmp / "concat.txt")
    with open(list_file, "w") as f:
        for sp in seg_paths:
            f.write(f"file '{sp}'\n")

    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error",
        "-f", "concat", "-safe", "0", "-i", list_file,
        "-c:v", "hevc_nvenc", "-preset", "p4", "-cq", "19",
        "-rc", "cbr", "-pix_fmt", "yuv420p",
        out, "-y",
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        print(f"  [DEPTHFLOW] concat failed: {(r.stdout + r.stderr)[-400:]}")
        # Fallback: just copy the first segment
        shutil.copy(seg_paths[0], out)
    shutil.rmtree(tmp, ignore_errors=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--output", "-o", required=True)
    ap.add_argument("--time", "-t", type=float, default=5.0)
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--width", type=int, default=2560,
                    help="output width (default: 2560 = 1440p landscape)")
    ap.add_argument("--height", type=int, default=1440,
                    help="output height (default: 1440 = 1440p landscape)")
    ap.add_argument("--model", default="large",
                    choices=("small", "base", "large", "giant"),
                    help="DepthAnythingV2 model size (default: large)")
    ap.add_argument("--motion", default="all",
                    choices=("all", "perfect_loop", "circular_loop") + tuple(SLIDE_MOTIONS),
                    help="Motion style (default: all 4 slides concatenated)")
    args = ap.parse_args()

    if args.motion == "all":
        render_all_slides(args.image, args.output, args.time, args.fps,
                          args.width, args.height, args.model)
    else:
        render_clip(args.image, args.output, args.motion, args.time,
                    args.fps, args.width, args.height, args.model)

    print(f"[DEPTHFLOW] output: {args.output}")


if __name__ == "__main__":
    main()
