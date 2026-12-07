"""Option A test: BiRefNet alpha-masked DepthFlow parallax.

Approach: BiRefNet gives a crisp foreground mask. DepthFlow renders parallax
from a depth map. To prevent edge artifacts (halo/bleed at object boundaries):
  depth_final = normalize(DA2_depth) blended with alpha sharpening:
    - foreground pixels (alpha high): pull depth toward near (boost contrast)
    - background pixels (alpha low): push toward far
  This makes foreground edges pop cleanly against the background.

Renders one image with each of the 4 slide motions using the alpha-sharpened
depth map. Outputs test_optA_<motion>.mp4.

Usage:
  F:/ComfyUI_windows_portable/python_embeded/python.exe depthflow_optA_test.py \
      IMAGE ALPHA --out-dir DIR [--time 4] [--model large]
"""
import argparse
import math
import sys
from pathlib import Path
from typing import Literal

import numpy as np
import torch
from attrs import define
from PIL import Image

sys.path.insert(0, r"F:\ComfyUI_windows_portable\ComfyUI")

from depthflow.scene import DepthScene
from depthflow.estimators.anything import DepthAnythingV2


MOTIONS = ["slide_left", "slide_right", "slide_up", "slide_down"]


def load_depth_estimator(size: str):
    m = DepthAnythingV2()
    if hasattr(m, "Model"):
        size_map = {"small": m.Model.Small, "base": m.Model.Base,
                    "large": m.Model.Large, "giant": m.Model.Giant}
        if size in size_map:
            m.model = size_map[size]
    return m


def estimate_depth(estimator, image_np: np.ndarray) -> np.ndarray:
    """Return HxW float depth map (0..1)."""
    depth = estimator.estimate(image_np)
    d = depth.astype(np.float32)
    d = (d - d.min()) / max(d.max() - d.min(), 1e-6)
    return d


def sharpen_with_alpha(depth: np.ndarray, alpha: np.ndarray,
                       strength: float = 0.6) -> np.ndarray:
    """Pull depth toward near (1.0) where alpha is high, keep bg far.

    alpha: HxW float 0..1. strength: how aggressively foreground pops.
    """
    h, w = depth.shape
    a = alpha.astype(np.float32)
    if a.shape != (h, w):
        a = np.array(Image.fromarray((a * 255).astype(np.uint8)).resize((w, h)))
        a = a.astype(np.float32) / 255.0
    # foreground near bias
    fg = 0.85 + 0.15 * a          # foreground depth floor (near-ish)
    bg = 0.10 + 0.15 * (1 - a)    # background depth floor (far-ish)
    sharp = fg * a + bg * (1 - a)
    # blend with original depth
    return depth * (1 - strength) + sharp * strength


@define
class SlideScene(DepthScene):
    motion: str = "slide_left"
    amp: float = 0.60
    parallax_height: float = 0.65

    def update(self) -> None:
        c = self.cycle
        t = self.runtime if self.runtime > 0 else 1.0
        p = c / t
        self.state.height = self.parallax_height
        if self.motion == "slide_left":
            self.state.offset = (-self.amp * p, 0.0)
        elif self.motion == "slide_right":
            self.state.offset = (self.amp * p, 0.0)
        elif self.motion == "slide_up":
            self.state.offset = (0.0, -self.amp * p)
        elif self.motion == "slide_down":
            self.state.offset = (0.0, self.amp * p)


def render(image_path: str, depth_path: str, out: str, motion: str,
           duration: float, fps: int, width: int, height: int):
    scene = SlideScene(backend="headless")
    scene.ffmpeg.h265_nvenc(preset="p4", cq=19, rate_control="cbr")
    scene.input(image=image_path, depth=depth_path)
    scene.motion = motion
    scene.main(output=out, time=duration, fps=fps, width=width, height=height)
    try: scene.opengl.release()
    except Exception: pass
    try: scene.close()
    except Exception: pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("alpha")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--time", type=float, default=4.0)
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--width", type=int, default=1280)
    ap.add_argument("--height", type=int, default=720)
    ap.add_argument("--model", default="large",
                    choices=("small", "base", "large", "giant"))
    ap.add_argument("--strength", type=float, default=0.6,
                    help="alpha sharpening strength 0..1")
    args = ap.parse_args()

    # Load image + alpha
    img = Image.open(args.image).convert("RGB")
    arr = np.array(img).astype(np.float32) / 255.0
    alpha = np.array(Image.open(args.alpha).convert("L")).astype(np.float32) / 255.0
    if alpha.shape != arr.shape[:2]:
        alpha = np.array(Image.fromarray((alpha * 255).astype(np.uint8)).resize(
            (arr.shape[1], arr.shape[0]))).astype(np.float32) / 255.0

    # Estimate depth (DA2 Large)
    print("[OPT-A] estimating depth...")
    est = load_depth_estimator(args.model)
    depth = estimate_depth(est, (arr * 255).astype(np.uint8))

    # Sharpen with alpha
    print(f"[OPT-A] sharpening depth with alpha (strength={args.strength})...")
    sharp = sharpen_with_alpha(depth, alpha, args.strength)

    # Save depth maps
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    Image.fromarray((depth * 255).astype(np.uint8)).save(out_dir / "depth_raw.png")
    Image.fromarray((sharp * 255).astype(np.uint8)).save(out_dir / "depth_alpha.png")

    # Save depth as temp files for DepthFlow
    depth_tmp = out_dir / "_depth_alpha_tmp.png"
    Image.fromarray((sharp * 255).astype(np.uint8)).save(depth_tmp)

    # Render 4 slides
    for m in MOTIONS:
        out = out_dir / f"test_optA_{m}.mp4"
        print(f"[OPT-A] rendering {m} -> {out}")
        render(args.image, str(depth_tmp), str(out), m, args.time,
               args.fps, args.width, args.height)
        print(f"[OPT-A] done {m}")

    depth_tmp.unlink(missing_ok=True)
    print("[OPT-A] complete")


if __name__ == "__main__":
    main()
