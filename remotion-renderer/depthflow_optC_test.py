"""Option C test: BiRefNet foreground/background split + separate depth parallax.

Approach (highest quality, most artifact-free):
  1. BiRefNet alpha mask → split image into foreground (fg) and background (bg)
  2. Estimate depth for fg and bg SEPARATELY (each layer's depth is clean)
  3. Render parallax on each layer separately with DepthFlow (same slide motion)
  4. Composite: parallax_fg over parallax_bg using the alpha mask

This doubles depth estimation + render time but eliminates edge halos because
each layer's parallax is computed on clean content.

Usage:
  F:/ComfyUI_windows_portable/python_embeded/python.exe depthflow_optC_test.py \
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


def split_layers(image: np.ndarray, alpha: np.ndarray):
    """Split image into fg (alpha) and bg (alpha-blended) layers."""
    a = alpha[..., None].astype(np.float32)
    fg = image * a
    # bg: fill removed fg with a soft blurred version (avoid hard edges)
    bg = image * (1 - a) + 0.5 * a  # neutral gray under fg
    return fg, bg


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
    args = ap.parse_args()

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    # Load image + alpha
    img = Image.open(args.image).convert("RGB")
    arr = np.array(img).astype(np.float32) / 255.0
    alpha = np.array(Image.open(args.alpha).convert("L")).astype(np.float32) / 255.0
    if alpha.shape != arr.shape[:2]:
        alpha = np.array(Image.fromarray((alpha * 255).astype(np.uint8)).resize(
            (arr.shape[1], arr.shape[0]))).astype(np.float32) / 255.0

    # Split layers
    fg, bg = split_layers(arr, alpha)
    fg_img = Image.fromarray((fg * 255).astype(np.uint8))
    bg_img = Image.fromarray((bg * 255).astype(np.uint8))
    fg_path = out_dir / "_optc_fg.png"
    bg_path = out_dir / "_optc_bg.png"
    fg_img.save(fg_path)
    bg_img.save(bg_path)

    # Estimate depths
    print("[OPT-C] estimating fg depth...")
    est = load_depth_estimator(args.model)
    fg_depth = estimate_depth(est, np.array(fg_img))
    print("[OPT-C] estimating bg depth...")
    bg_depth = estimate_depth(est, np.array(bg_img))
    fg_depth_path = out_dir / "_optc_fg_depth.png"
    bg_depth_path = out_dir / "_optc_bg_depth.png"
    Image.fromarray((fg_depth * 255).astype(np.uint8)).save(fg_depth_path)
    Image.fromarray((bg_depth * 255).astype(np.uint8)).save(bg_depth_path)

    # Render each motion: fg parallax + bg parallax -> composite
    for m in MOTIONS:
        fg_clip = out_dir / f"_optc_fg_{m}.mp4"
        bg_clip = out_dir / f"_optc_bg_{m}.mp4"
        final = out_dir / f"test_optC_{m}.mp4"
        print(f"[OPT-C] rendering fg {m}")
        render(str(fg_path), str(fg_depth_path), str(fg_clip), m,
               args.time, args.fps, args.width, args.height)
        print(f"[OPT-C] rendering bg {m}")
        render(str(bg_path), str(bg_depth_path), str(bg_clip), m,
               args.time, args.fps, args.width, args.height)
        print(f"[OPT-C] compositing {m}")
        _composite(fg_clip, bg_clip, alpha, final, args.fps,
                   args.width, args.height)
        print(f"[OPT-C] done {m}")

    # Cleanup temp files
    for p in (fg_path, bg_path, fg_depth_path, bg_depth_path):
        p.unlink(missing_ok=True)
    print("[OPT-C] complete")


def _composite(fg_clip: Path, bg_clip: Path, alpha: np.ndarray,
               final: Path, fps: int, width: int, height: int):
    """Composite fg clip over bg clip using alpha mask via ffmpeg.

    fg is a full-frame video with the foreground on black; alpha is a
    grayscale HxW mask. Use the alpha to cut the fg video, then overlay.
    """
    import subprocess
    alpha_path = final.with_name("_optc_alpha.png")
    Image.fromarray((alpha * 255).astype(np.uint8)).save(alpha_path)

    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-i", str(fg_clip), "-i", str(bg_clip), "-i", str(alpha_path),
        "-filter_complex",
        f"[2:v]scale={width}:{height},format=gray[al];"
        "[0:v]format=yuva420p[fgv];"
        "[fgv][al]alphamerge[fg];"
        "[1:v][fg]overlay[out]",
        "-map", "[out]",
        "-c:v", "hevc_nvenc", "-preset", "p4", "-cq", "19",
        "-pix_fmt", "yuv420p",
        str(final),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        print(f"[OPT-C] composite failed: {(r.stdout + r.stderr)[-300:]}")
    alpha_path.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
