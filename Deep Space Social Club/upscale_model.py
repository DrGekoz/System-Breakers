#!/usr/bin/env python3
"""Standalone 4xFaceUpDAT tile upscaler used by Crayon Lore.

The model runs with BF16 and channels-last CUDA inference on small overlapping
source tiles. The tiles are mosaicked, lightly seam-blurred, and fitted to an
exact target size. This keeps 1440p hero upscales within the available VRAM.

Usage:
  python upscale_model.py <model> <input> <output> [--target W H]
"""
from __future__ import annotations

import os
import sys
import time
from pathlib import Path

DEFAULT_TARGET_W = 2560
DEFAULT_TARGET_H = 1440


def upscale_to(model, device, in_path: str, out_path: str,
               target_w: int, target_h: int,
               tile: int = 512, tile_overlap: int = 64) -> bool:
    import numpy as np
    import torch
    from PIL import Image, ImageFilter, ImageOps

    started = time.time()
    image = Image.open(in_path).convert("RGB")
    source_w, source_h = image.size
    scale = int(getattr(model, "scale", 4) or 4)
    output_w, output_h = source_w * scale, source_h * scale
    canvas = Image.new("RGB", (output_w, output_h))
    tile = max(int(tile), 64)
    overlap = max(int(tile_overlap), 16)
    step = tile - overlap
    xs = list(range(0, source_w, step))
    ys = list(range(0, source_h, step))
    total = len(xs) * len(ys)
    done = 0

    with torch.inference_mode():
        for y0 in ys:
            for x0 in xs:
                x1 = min(x0 + tile, source_w)
                y1 = min(y0 + tile, source_h)
                tile_image = image.crop((x0, y0, x1, y1))
                array = np.asarray(tile_image, dtype=np.uint8)
                input_tensor = (
                    torch.from_numpy(array.copy())
                    .permute(2, 0, 1)
                    .unsqueeze(0)
                    .to(device)
                    .bfloat16()
                    / 255.0
                )
                input_tensor = input_tensor.to(memory_format=torch.channels_last)
                output = model(input_tensor)
                if isinstance(output, (tuple, list)):
                    output = output[0]
                elif hasattr(output, "output"):
                    output = output.output
                output_u8 = (output.clamp(0, 1) * 255.0).round().to(torch.uint8)
                result = (
                    output_u8.squeeze(0)
                    .permute(1, 2, 0)
                    .contiguous()
                    .cpu()
                    .numpy()
                )
                canvas.paste(Image.fromarray(result), (x0 * scale, y0 * scale))
                done += 1
                print(f"[UPSCALE] tile {done}/{total}", flush=True)

    canvas = canvas.filter(ImageFilter.GaussianBlur(1))
    final_image = ImageOps.fit(canvas, (target_w, target_h), Image.LANCZOS)
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    final_image.save(out_path)
    print(
        f"[UPSCALE] {os.path.basename(in_path)} {source_w}x{source_h} -> "
        f"{target_w}x{target_h} ({scale}x neural, tiled) in "
        f"{time.time() - started:.1f}s ({os.path.getsize(out_path) // 1024}KB)",
        flush=True,
    )
    return True


def load_model(model_path: str):
    import torch
    from spandrel import ModelLoader

    print(f"[UPSCALE] Model {os.path.basename(model_path)} ...", flush=True)
    if model_path.lower().endswith(".safetensors"):
        from safetensors.torch import load_file
        state_dict = load_file(model_path)
    else:
        state_dict = torch.load(model_path, map_location="cpu", weights_only=False)
        if "params-ema" in state_dict:
            state_dict = state_dict["params-ema"]
        if "params" in state_dict and isinstance(state_dict["params"], dict):
            state_dict = state_dict["params"]

    model = ModelLoader().load_from_state_dict(state_dict).eval()
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model = model.to(device)
    if torch.cuda.is_available():
        model = model.bfloat16()
        model.model.to(memory_format=torch.channels_last)
    torch.set_grad_enabled(False)
    print(
        f"[UPSCALE] device={device} bf16={torch.cuda.is_available()} "
        f"scale={getattr(model, 'scale', 'unknown')}",
        flush=True,
    )
    return model, device


def main() -> int:
    if len(sys.argv) < 4:
        print("usage: upscale_model.py <model> <input> <output> [--target W H]")
        return 1
    model_path, input_path, output_path = sys.argv[1:4]
    target_w, target_h = DEFAULT_TARGET_W, DEFAULT_TARGET_H
    if "--target" in sys.argv:
        index = sys.argv.index("--target")
        try:
            target_w = int(sys.argv[index + 1])
            target_h = int(sys.argv[index + 2])
        except (IndexError, ValueError):
            print("[FAIL] --target requires integer width and height")
            return 1
    if not os.path.isfile(model_path):
        print(f"[FAIL] model not found: {model_path}")
        return 1
    if not os.path.isfile(input_path):
        print(f"[FAIL] input not found: {input_path}")
        return 1
    try:
        model, device = load_model(model_path)
        return 0 if upscale_to(model, device, input_path, output_path,
                               target_w, target_h) else 1
    except Exception as exc:
        print(f"[FAIL] {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
