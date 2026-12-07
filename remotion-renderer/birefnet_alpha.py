"""BiRefNet alpha mask generator for parallax foreground/background separation.

Loads the BiRefNet model bundled with ComfyUI, generates a high-quality alpha
mask for an input image, and saves:
  - <out>.png      — grayscale alpha mask (0=bg, 1=fg)
  - <out>_comp.png — foreground composited on checker/black for inspection

Usage:
  F:/ComfyUI_windows_portable/python_embeded/python.exe birefnet_alpha.py \
      INPUT.png [--out mask.png] [--size 1024]
"""
import argparse
import os
import sys
from pathlib import Path

import numpy as np
import torch

sys.path.insert(0, r"F:\ComfyUI_windows_portable\ComfyUI")


def load_model(ckpt="models/background_removal/birefnet.safetensors",
               base=r"F:\ComfyUI_windows_portable\ComfyUI"):
    from comfy.bg_removal_model import load
    ckpt = os.path.join(base, ckpt) if not os.path.isabs(ckpt) else ckpt
    return load(ckpt)


def alpha_mask(model, image: np.ndarray, size: int = 1024) -> np.ndarray:
    """Return HxW float mask (0..1) for the input HxWx3 image."""
    from PIL import Image
    img = Image.fromarray(image).convert("RGB")
    # Resize to model's expected size while keeping aspect
    img.thumbnail((size, size), Image.LANCZOS)
    arr = np.array(img).astype(np.float32) / 255.0
    t = torch.from_numpy(arr).unsqueeze(0)  # NHWC: 1,H,W,3
    with torch.no_grad():
        mask = model.encode_image(t)  # 1,H,W
    mask = mask[0].cpu().numpy()
    # Resize back to original
    from PIL import Image as I2
    m_img = I2.fromarray((mask * 255).astype(np.uint8)).resize(
        (image.shape[1], image.shape[0]), I2.BICUBIC)
    return np.array(m_img).astype(np.float32) / 255.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("input")
    ap.add_argument("--out", default=None)
    ap.add_argument("--size", type=int, default=1024)
    ap.add_argument("--show", action="store_true", help="save _comp composite")
    args = ap.parse_args()

    from PIL import Image
    img = Image.open(args.input).convert("RGB")
    arr = np.array(img)

    print(f"[BIREFNET] loading model...")
    model = load_model()
    print(f"[BIREFNET] generating alpha mask for {args.input}...")
    mask = alpha_mask(model, arr, args.size)
    print(f"[BIREFNET] mask shape {mask.shape}, range "
          f"[{mask.min():.3f}, {mask.max():.3f}]")

    out = args.out or (str(Path(args.input).with_suffix(".alpha.png")))
    mask_img = Image.fromarray((mask * 255).astype(np.uint8))
    mask_img.save(out)
    print(f"[BIREFNET] mask saved: {out}")

    if args.show:
        comp = np.zeros_like(arr)
        comp = arr * mask[..., None].astype(np.float32)
        comp = np.clip(comp + (1 - mask[..., None]) * 255, 0, 255).astype(np.uint8)
        comp_path = str(Path(out).with_suffix(".comp.png"))
        Image.fromarray(comp).save(comp_path)
        print(f"[BIREFNET] composite saved: {comp_path}")


if __name__ == "__main__":
    main()
