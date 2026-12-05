"""RETIRED - do not use for thumbnails.

This module used to keep a generated image and paint the caption over it with
PIL because the image model garbled the letters. Joe's hard rule (2026-12-05)
makes that illegal: thumbnail typography is rendered BY the image model inside
the one prompt that also makes the artwork. PIL text, ffmpeg ``drawtext`` and
any post-hoc overlay are banned, because a patched thumbnail is no longer the
image the model composed - it is a sticker pasted on top of it.

If the words in a generated thumbnail are wrong, the whole thumbnail is
regenerated:

    python python/thumbnail_codex.py --episode EP --force

The file is kept (not deleted) only so a stale import cannot crash a run: any
call to ``overlay()`` now exits with that instruction instead of drawing text.
PIL is still imported so the module stays import-safe where it always was.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

RETIRED_MESSAGE = (
    "thumbnail_text_overlay.py is RETIRED (Joe's hard rule, 2026-12-05).\n"
    "Thumbnail text is rendered by the image model inside the one Codex prompt;\n"
    "PIL/ffmpeg overlays are banned. Regenerate the whole thumbnail instead:\n"
    "    python python/thumbnail_codex.py --episode EP --force\n"
    "If the generated letters are wrong, fix thumbnail_prompt_analysis.json\n"
    "(0-3 words that never repeat the title) and re-run with --force."
)


_FONT_CANDIDATES = [
    "C:/Windows/Fonts/impact.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
    "C:/Windows/Fonts/arialblack.ttf",
    "C:/Windows/Fonts/bahnschrift.ttf",
    "C:/Windows/Fonts/verdanab.ttf",
]


def _load_font(size: int):
    for path in _FONT_CANDIDATES:
        p = Path(path)
        if p.exists():
            try:
                return ImageFont.truetype(str(p), size)
            except Exception:
                continue
    return ImageFont.load_default()


def _wrap(draw: ImageDraw.ImageDraw, text: str,
          font: ImageFont.FreeTypeFont, max_w: int) -> list[str]:
    words = text.split()
    lines: list[str] = []
    cur = ""
    for w in words:
        trial = (cur + " " + w).strip()
        if draw.textlength(trial, font=font) <= max_w:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def overlay(episode_dir: Path, text: str) -> Path:
    """Refuse: thumbnails are regenerated whole, never patched with text."""
    raise SystemExit(RETIRED_MESSAGE)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("usage: thumbnail_text_overlay.py EPISODE_DIR \"TEXT\" "
                         "(RETIRED - use thumbnail_codex.py --episode EP --force)")
    ep = Path(sys.argv[1])
    text = re.sub(r"\s+", " ", " ".join(sys.argv[2:])).strip()
    try:
        overlay(ep, text)
    except SystemExit as exc:
        print(json.dumps({"status": "retired", "episode": str(ep),
                          "message": str(exc)}, ensure_ascii=False))
        raise
