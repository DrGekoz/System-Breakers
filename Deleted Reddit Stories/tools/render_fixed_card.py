"""Render one prepared narration card to an explicitly chosen episode folder."""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

WIDTH, HEIGHT = 2560, 1440
FONT_PATH = Path(r"C:\Windows\Fonts\arial.ttf")


def _wrap(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int) -> list[str]:
    lines: list[str] = []
    line = ""
    for word in text.split():
        candidate = f"{line} {word}".strip()
        if line and draw.textbbox((0, 0), candidate, font=font)[2] > max_width:
            lines.append(line)
            line = word
        else:
            line = candidate
    if line:
        lines.append(line)
    return lines


def render_card(episode: Path, part: int, output: Path | None = None) -> Path:
    episode = episode.resolve()
    manifest_path = episode / "tts_manifest.json"
    if not manifest_path.is_file():
        raise FileNotFoundError(f"missing narration manifest: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    rows = [row for row in manifest.get("parts", []) if int(row.get("part", -1)) == part]
    if len(rows) != 1:
        raise ValueError(f"expected exactly one manifest row for part {part}; found {len(rows)}")
    row = rows[0]
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", str(row.get("card_text") or row.get("spoken_text") or "")).replace("\n", " ").strip()
    if not text:
        raise ValueError(f"part {part} has no card/spoken text")

    image = Image.new("RGB", (WIDTH, HEIGHT), (12, 13, 16))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((622, 220, 1938, 1220), radius=18,
                           fill=(36, 36, 40), outline=(90, 90, 96), width=3)
    font = ImageFont.truetype(str(FONT_PATH), 30) if FONT_PATH.is_file() else ImageFont.load_default()
    lines = _wrap(draw, text, font, 1100)
    line_height = 44
    y = (HEIGHT - len(lines) * line_height) / 2
    for line in lines:
        draw.text((700, y), line, font=font, fill=(220, 224, 228))
        y += line_height

    destination = (output or episode / "cards" / f"part_{part:03d}_fixed.png").resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    image.save(destination)
    return destination


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--episode", required=True, type=Path, help="episode directory containing tts_manifest.json")
    parser.add_argument("--part", required=True, type=int, help="manifest part number")
    parser.add_argument("--output", type=Path, help="optional output PNG path")
    args = parser.parse_args()
    result = render_card(args.episode, args.part, args.output)
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
