"""DepthFlow parallax test — 6 motion variants (zoom in/out, slide L/R/U/D).

Renders the same shot image with 6 different DepthFlow animations so Joe can
pick which motion style he likes. Outputs to the ep003 parallax folder.

Usage:
  F:/ComfyUI_windows_portable/python_embeded/python.exe depthflow_test.py \
      <image> <out_dir> [--time 5] [--fps 24] [--model small]
"""
import argparse
import math
import sys
from pathlib import Path
from typing import Literal

from attrs import define
from depthflow.scene import DepthScene


@define
class MotionScene(DepthScene):
    motion: Literal["zoomin", "zoomout", "slideleft", "slideright", "slideup", "slidedown"] = "zoomin"
    # amplitude of the camera push (parallax intensity)
    amp: float = 0.35

    def update(self) -> None:
        c = self.cycle  # scene time (0..duration)
        t = self.runtime  # total duration
        p = c / t  # progress 0..1
        if self.motion == "zoomin":
            # zoom + slight diagonal drift so depth separation is visible
            self.state.height = 0.5  # stronger parallax intensity
            self.state.zoom = 1.0 + 0.15 * p
            self.state.offset = (0.06 * p, -0.04 * p)
        elif self.motion == "zoomout":
            self.state.height = 0.5
            self.state.zoom = 1.15 - 0.15 * p
            self.state.offset = (-0.06 * p, 0.04 * p)
        elif self.motion == "slideleft":
            self.state.offset = (-self.amp * p, 0.0)
        elif self.motion == "slideright":
            self.state.offset = (self.amp * p, 0.0)
        elif self.motion == "slideup":
            self.state.offset = (0.0, -self.amp * p)
        elif self.motion == "slidedown":
            self.state.offset = (0.0, self.amp * p)


def render_one(image: str, out: str, motion: str, duration: float,
               fps: int, width: int, height: int, model: str):
    scene = MotionScene(backend="headless")
    scene.ffmpeg.h264(preset="veryfast")
    scene.input(image=image)
    scene.motion = motion
    try:
        scene.main(
            output=out,
            time=duration,
            fps=fps,
            width=width,
            height=height,
        )
    finally:
        # Release OpenGL context + textures so the next scene can create fresh ones
        try:
            scene.opengl.release()
        except Exception:
            pass
        try:
            scene.close()
        except Exception:
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("out_dir")
    ap.add_argument("--time", type=float, default=5.0)
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--width", type=int, default=1920)
    ap.add_argument("--height", type=int, default=1080)
    ap.add_argument("--model", default="small", choices=("small", "base", "large"))
    args = ap.parse_args()

    motions = ["zoomin", "zoomout", "slideleft", "slideright", "slideup", "slidedown"]
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for m in motions:
        out = out_dir / f"test_{m}.mp4"
        print(f"[DEPTHFLOW] rendering {m} -> {out}")
        render_one(args.image, str(out), m, args.time, args.fps,
                   args.width, args.height, args.model)
        print(f"[DEPTHFLOW] done {m}")


if __name__ == "__main__":
    main()
