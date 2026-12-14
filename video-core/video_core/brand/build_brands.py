#!/usr/bin/env python3
"""Build the three GEKZ motion-director brand folders.

Hand-authored rather than scraped: there is no GEKZ website to intake, and the channel
look is Joe's call. One shared dark base, one accent per show, so the three shows read as
one family without being identical.

    python build_brands.py
"""
from __future__ import annotations

import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
OUT = HERE  # this script lives in the brand folder

BASE = {
    "ground": "#07070A",
    "ink": "#F5F3EE",
    "surface": "#12131A",
    "muted": "#8A8A96",
    "paper": "#EDE8DC",
}

SHOWS = {
    "gekz-radio": {
        "name": "GEKZ Radio",
        "domain": "gekz.tv/radio",
        "tagline": "The tech news that actually matters, every single day.",
        "headline": "Today's tech, without the spin.",
        "accent": "#FF4A1C",
        "accent2": "#FFC93C",
    },
    "the-sauce": {
        "name": "The Sauce",
        "domain": "gekz.tv/sauce",
        "tagline": "New open-source tools worth your attention.",
        "headline": "The good stuff, before everyone else finds it.",
        "accent": "#FFB020",
        "accent2": "#7DF9A6",
    },
    "iceberg-videos": {
        "name": "Iceberg Videos",
        "domain": "gekz.tv/iceberg",
        "tagline": "Eighteen layers down the tech rabbit hole.",
        "headline": "Ninety-nine percent never get this deep.",
        "accent": "#22D3EE",
        "accent2": "#8B9DFF",
    },
}


def make_mark(path: Path, accent: str) -> None:
    """Transparent GEKZ mark for the renderer's `mark` slot."""
    size = 512
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/bahnschrift.ttf", 210)
    except OSError:
        font = ImageFont.load_default()
    text = "GEKZ"
    bbox = draw.textbbox((0, 0), text, font=font)
    w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
    x = (size - w) / 2 - bbox[0]
    y = (size - h) / 2 - bbox[1]
    draw.text((x, y), text, font=font, fill=(245, 243, 238, 255))
    # accent underline
    draw.rectangle([x + 6, y + h + 22, x + w - 6, y + h + 34], fill=_rgba(accent))
    img.save(path)


def _rgba(hex_colour: str) -> tuple[int, int, int, int]:
    h = hex_colour.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), 255)


def make_logo(path: Path, accent: str, name: str) -> None:
    hexa = accent.lstrip("#")
    path.write_text(
        f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 200" width="640" height="200">
  <text x="0" y="128" font-family="Bahnschrift, Segoe UI, sans-serif" font-size="132"
        font-weight="700" letter-spacing="-2" fill="#F5F3EE">GEKZ</text>
  <rect x="6" y="146" width="196" height="12" rx="2" fill="#{hexa}"/>
  <text x="232" y="150" font-family="Consolas, monospace" font-size="34"
        letter-spacing="4" fill="#8A8A96">{name.upper()}</text>
</svg>
""",
        encoding="utf-8",
    )


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    for slug, cfg in SHOWS.items():
        d = OUT / slug
        d.mkdir(parents=True, exist_ok=True)
        (d / "screens").mkdir(exist_ok=True)
        (d / "photos").mkdir(exist_ok=True)

        brand = {
            "name": cfg["name"],
            "domain": cfg["domain"],
            "handle": "@DrGekoz",
            "tagline": cfg["tagline"],
            "headline": cfg["headline"],
            "colors": {
                **BASE,
                "accent": cfg["accent"],
                "accent2": cfg["accent2"],
            },
            "fonts": {
                "display": "Bahnschrift",
                "body": "Segoe UI",
                "mono": "Consolas",
            },
            "logo": "logo.svg",
            "mark": "mark.png",
            # No stats or example copy: inventing numbers would put fabricated claims on
            # screen, which the shows' fact-check gates exist to prevent.
            "stats": [],
            "screens": [],
            "people": [],
        }
        (d / "brand.json").write_text(json.dumps(brand, indent=2) + "\n", encoding="utf-8")
        make_mark(d / "mark.png", cfg["accent"])
        make_logo(d / "logo.svg", cfg["accent"], cfg["name"])
        print(f"built {d}")

    credits = {
        "fonts": ["Bahnschrift (Microsoft, system)", "Consolas (Microsoft, system)"],
        "motion": "motion-director by Sharbel (MIT) - HyperFrames renderer",
    }
    (OUT / "credits.json").write_text(json.dumps(credits, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
