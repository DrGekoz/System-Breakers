#!/usr/bin/env python3
"""Generate the definitive white-background Joe ref set.

6 expressions x 3 outfits + 2 pointing poses = 20 refs, each built from the
renamed original photo that matches its expression.

Resumable: an existing, validated output is skipped. A failed validation is
regenerated once, then reported.
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

from PIL import Image
import numpy as np

HOME = Path(__file__).resolve().parent
OUT = HOME / "refs_whitebg"
OUT.mkdir(parents=True, exist_ok=True)
WRAPPER = Path("C:/Users/josep/.hermes/scripts/rygel-imagegen.py")
REPORT = OUT / "_report.json"

# expression -> the original photo that carries that expression
SOURCE = {
    "surprised": "joe_surprised.jpeg",
    "angry": "joe_angry.jpeg",
    "smug": "joe_smug.jpeg",
    "thinking": "joe_thinking.jpeg",
    "smiling": "joe_smiling.jpeg",
    "neutral": "joe_neutral_point_right.jpeg",
}

EXPRESSION_TEXT = {
    "surprised": "Expression: SURPRISED - eyebrows raised high, eyes wide, mouth open in genuine shock.",
    "angry": "Expression: ANGRY - eyebrows pulled down and together, jaw tight, lips pressed, glaring straight at the camera.",
    "smug": "Expression: SMUG - one eyebrow slightly raised, half-smile, chin slightly up, knowing look at the camera.",
    "thinking": "Expression: THINKING - brow faintly furrowed, eyes focused slightly off-centre, mouth closed and neutral, as if weighing something up.",
    "smiling": "Expression: WARM SMILE - relaxed genuine smile with teeth just showing, eyes crinkled, friendly and open.",
    "neutral": "Expression: NEUTRAL - calm flat expression, mouth closed and relaxed, steady eye contact with the camera, no smile and no frown.",
}

OUTFIT_TEXT = {
    "tee": "He wears a plain black crew-neck t-shirt.",
    "hoodie": "He wears a dark charcoal hooded sweatshirt, hood down, slightly scruffy hacker look.",
    "collared": "He wears a plain light-grey collared short-sleeve shirt.",
}

POINTERS = {
    "pointing_left": "Pose: he points with his right index finger toward the LEFT side of the frame, arm extended away from his body, hand fully inside the frame. ",
    "pointing_right": "Pose: he points with his left index finger toward the RIGHT side of the frame, arm extended away from his body, hand fully inside the frame. ",
}

BASE = (
    "Studio reference photograph of the exact same man shown in the reference image: "
    "identical face, identical full brown beard and moustache, nose ring, short slightly "
    "tousled brown hair. {pose}Pure white seamless studio background, soft even key lighting, "
    "framed chest-up, shoulders square to camera, looking directly down the lens. {expression} "
    "{outfit} Photorealistic, sharp focus on the eyes, natural skin texture. "
    "Only one person in the image. No props, no text, no logos, no watermark, no other people, "
    "no duplicate face, no cropped head, no visible hand gesture." 
)

HANDS_FREE = "no visible hand gesture"


def prompt_for(expression: str, outfit: str, pose_text: str = "") -> str:
    p = BASE.format(
        pose=pose_text,
        expression=EXPRESSION_TEXT[expression],
        outfit=OUTFIT_TEXT[outfit],
    )
    if pose_text:
        p = p.replace(", no visible hand gesture.", ".")
        p = p.replace("no visible hand gesture.", "")
    return " ".join(p.split())


def build_specs() -> list[dict]:
    specs = []
    for expression in EXPRESSION_TEXT:
        for outfit in OUTFIT_TEXT:
            specs.append(
                {
                    "name": f"{expression}__{outfit}",
                    "expression": expression,
                    "outfit": outfit,
                    "pose": "",
                    "ref": SOURCE[expression],
                    "aspect": "portrait",
                    "prompt": prompt_for(expression, outfit),
                }
            )
    for name, pose_text in POINTERS.items():
        expression = "neutral"
        outfit = "hoodie"
        specs.append(
            {
                "name": f"{name}__{outfit}",
                "expression": expression,
                "outfit": outfit,
                "pose": name,
                "ref": SOURCE[expression],
                "aspect": "portrait",
                "prompt": prompt_for(expression, outfit, pose_text),
            }
        )
    return specs


def validate(path: Path, aspect: str = "portrait") -> tuple[bool, str]:
    if not path.is_file() or path.stat().st_size < 50_000:
        return False, "missing or tiny"
    try:
        with Image.open(path) as im:
            im.load()
            w, h = im.size
            rgb = im.convert("RGB")
    except Exception as exc:  # noqa: BLE001
        return False, f"unreadable: {exc}"
    if w < 800 or h < 1000:
        return False, f"too small {w}x{h}"
    target = 1024 / 1536 if aspect == "portrait" else 1536 / 1024
    if abs((w / h) - target) > 0.12:
        return False, f"wrong aspect {w}x{h} (wanted {aspect})"

    # Background whiteness: a chest-up portrait fills the bottom edge with shoulders, so
    # sample the top band and the two upper quadrants, which must be seamless white.
    arr = np.asarray(rgb, dtype=np.uint8)
    band = arr[0: max(8, int(h * 0.03)), :, :].reshape(-1, 3)
    quad_l = arr[0: int(h * 0.3), 0: int(w * 0.25), :].reshape(-1, 3)
    quad_r = arr[0: int(h * 0.3), int(w * 0.75):, :].reshape(-1, 3)
    means = (float(band.mean()), float(quad_l.mean()), float(quad_r.mean()))
    mean = min(means)
    if mean < 235:
        return False, f"background not white (top band/quads {means[0]:.0f}/{means[1]:.0f}/{means[2]:.0f})"

    # Subject present: centre region must not be pure white.
    centre = arr[int(h * 0.25): int(h * 0.75), int(w * 0.3): int(w * 0.7), :]
    lum = centre.mean(axis=2)
    if float(lum.max() - lum.min()) < 40:
        return False, "no subject contrast in centre"

    return True, f"ok {w}x{h} bg={mean:.0f}"


def generate(spec: dict) -> tuple[bool, str]:
    target = OUT / f"{spec['name']}.png"
    if target.is_file():
        ok, why = validate(target, spec.get("aspect", "portrait"))
        if ok:
            return True, f"skipped (valid: {why})"
    cmd = [
        sys.executable,
        str(WRAPPER),
        spec["prompt"],
        "--model", "gpt-image-2.5-sunburst",
        "--quality", "max",
        "--opaque",
        "--size", "1024x1536",
        "-r", str(HOME / spec["ref"]),
        "-n", spec["name"],
        "-o", str(OUT),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        return False, f"wrapper rc={r.returncode}: {(r.stderr or r.stdout)[-300:]}"
    produced = sorted(OUT.glob(f"{spec['name']}*.png"), key=lambda p: p.stat().st_mtime)
    if not produced:
        return False, "no output produced"
    got = produced[-1]
    if got != target:
        got.replace(target)
    for extra in OUT.glob(f"{spec['name']} (*).png"):
        extra.unlink(missing_ok=True)
    return validate(target, spec.get("aspect", "portrait"))


def main() -> int:
    specs = build_specs()
    results = []
    if REPORT.is_file():
        try:
            results = json.loads(REPORT.read_text())
        except json.JSONDecodeError:
            results = []
    done = {r["name"]: r for r in results}

    total = len(specs)
    for i, spec in enumerate(specs, 1):
        started = time.time()
        ok, why = generate(spec)
        if not ok:
            ok, why = generate(spec)  # one regeneration attempt
        elapsed = time.time() - started
        done[spec["name"]] = {
            "name": spec["name"],
            "expression": spec["expression"],
            "outfit": spec["outfit"],
            "pose": spec["pose"],
            "aspect": spec.get("aspect", "portrait"),
            "ok": ok,
            "detail": why,
            "seconds": round(elapsed, 1),
        }
        REPORT.write_text(json.dumps(sorted(done.values(), key=lambda d: d["name"]), indent=2))
        print(f"[{i:2d}/{total}] {'OK  ' if ok else 'FAIL'} {spec['name']:26s} {elapsed:6.1f}s  {why}", flush=True)

    bad = [r for r in done.values() if not r["ok"]]
    print(f"\n{total - len(bad)}/{total} validated", flush=True)
    if bad:
        for b in bad:
            print(f"  FAILED {b['name']}: {b['detail']}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
