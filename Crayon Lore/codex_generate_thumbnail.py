#!/usr/bin/env python3
"""Generate exactly one Crayon Lore YouTube thumbnail with Codex.

The caller supplies the final prompt and validated local refs. This script adds
the repo-wide hard rules and the on-image-text contract to whatever prompt
arrives, routes the single generation through ``yt_thumbnail_rules`` (the one
sanctioned Codex Image Gen route - artwork AND typography in the same call),
keeps the output episode-local and records the exact invocation inputs in a
manifest.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent          # Crayon Lore/
_REPO_ROOT = _HERE.parent                        # System Breakers/
for _p in (str(_HERE), str(_REPO_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from episodes.python.codex_generate_images import isolated_codex_home  # noqa: E402

import yt_thumbnail_rules as R  # noqa: E402  (shared hard-rule module)

STYLE = "Stylized painterly 3D animation, bold inked outlines, cel-shaded graphic-novel texture, gritty weathered surfaces, dramatic rim lighting, saturated slightly-dirty colors, cinematic video-game concept art finish, no watermarks, no logos, exact 16:9 landscape composition"

TEXT_CONTRACT = f"""ON-IMAGE TEXT CONTRACT (non-negotiable):
  * Any words in the thumbnail are rendered BY YOU, inside this same image, as
    part of the artwork. There is no later text step - no PIL, no ffmpeg
    drawtext, no overlay pass, no second generation pass for type.
  * At most {R.MAX_WORDS} words, ideally one or two, quoted exactly as supplied
    below. Perfect spelling, all letterforms drawn cleanly.
  * Those words must NEVER repeat the episode title and must never restate what
    the title already says - add a question, an emotion or an outcome instead.
  * No text is a valid answer: if no words are supplied below, render none and
    let the picture carry the idea. No captions, labels, numbers, UI or
    watermarks anywhere.
  * If a letter cannot be rendered cleanly, render fewer letters rather than
    inventing or misspelling words."""

# Words that mark a quoted string following them as on-image text.
_OVERLAY_HINTS = ("text", "headline", "overlay", "typography", "lettering",
                  "caption", "on-image", "on image", "word")

_QUOTE_RE = re.compile(
    r'"([^"\n]{1,120})"'                     # "double"
    r"|“([^”\n]{1,120})”"                    # “curly”
    r"|(?<![\w])'([^'\n]{1,120})'(?![\w])"   # 'single', not an apostrophe
)


def _quoted_spans(prompt: str) -> list[tuple[str, int]]:
    """Every quoted span in the prompt, with its start offset."""
    out: list[tuple[str, int]] = []
    for m in _QUOTE_RE.finditer(prompt or ""):
        span = next((g for g in m.groups() if g), "").strip()
        if span:
            out.append((span, m.start()))
    return out


def _overlay_spans(prompt: str) -> list[str]:
    """Quoted strings the prompt means to render as thumbnail text.

    A span counts as on-image text when it is short and either follows one of
    the overlay keywords, or is typed in caps the way thumbnail words actually
    are. Everything else is treated as scene description and left alone.
    """
    spans: list[str] = []
    for span, start in _quoted_spans(prompt):
        words = R.words_of(span)
        if not words or len(words) > 8:
            continue
        context = (prompt or "")[max(0, start - 70):start].lower()
        typed = not any(ch.islower() for ch in span)
        if typed or any(h in context for h in _OVERLAY_HINTS):
            spans.append(span)
    return spans


def _guard_overlay_text(title: str, prompt: str) -> None:
    """Refuse a prompt whose quoted overlay text breaks the hard rules."""
    if not title:
        return
    for span in _overlay_spans(prompt):
        try:
            R.check_phrase(title, span, max_words=R.MAX_WORDS)
        except R.PhraseRejected as exc:
            raise SystemExit(
                f"[FAIL] on-image text rejected: {exc}\n"
                f"       Quoted overlay text may not repeat the episode title and "
                f"may be at most {R.MAX_WORDS} words - or drop the text entirely "
                f"and let the picture carry the idea.")


def _compose_prompt(raw_prompt: str, title: str) -> str:
    """The caller's prompt with the repo-wide rules and text contract added."""
    parts = [
        raw_prompt.strip(),
        "",
        "HARD RULES for this thumbnail:",
        R.HARD_RULES.rstrip(),
        "",
        TEXT_CONTRACT,
    ]
    if title:
        parts += [
            "",
            "EPISODE TITLE (already shown next to the thumbnail - never repeat it "
            f"as text in the image): {title}",
        ]
    parts += [
        "",
        STYLE,
        "Premium 16:9 YouTube thumbnail composition, one clear focal hierarchy, "
        "readable intentional title treatment only if supplied above. Generate "
        "exactly one PNG and no alternates, variants, crops, contact sheets, or "
        "duplicate files.",
    ]
    return "\n".join(parts)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("episode", type=int)
    ap.add_argument("--prompt", required=True)
    ap.add_argument("--ref", action="append", default=[])
    ap.add_argument("--title", default="",
                    help="episode title; on-image text must never repeat it")
    ap.add_argument("--output", type=Path)
    args = ap.parse_args()

    root = _HERE
    ep = root / "episodes" / f"ep{args.episode:03d}"
    out = Path(args.output) if args.output else ep / "thumbnail" / "thumbnail_codex.png"
    out = out.expanduser().resolve()
    out.parent.mkdir(parents=True, exist_ok=True)

    ref_paths = [Path(x).expanduser().resolve() for x in args.ref]
    for ref in ref_paths:
        if not ref.is_file() or ref.stat().st_size < 1000:
            raise SystemExit(f"[FAIL] invalid ref: {ref}")
    refs = [{
        "path": str(ref),
        "role": "identity",
        "note": (f"{ref.stem}: this is that character's exact face, build and "
                 f"colours - keep them identical. Do not copy any text, "
                 f"lettering, logo or caption that appears inside the reference."),
    } for ref in ref_paths]

    title = (args.title or "").strip()
    if title:
        _guard_overlay_text(title, args.prompt)
    prompt = _compose_prompt(args.prompt, title)

    # Keep generation inside the isolated Codex profile the rest of the Crayon
    # Lore tooling uses, so a thumbnail run cannot touch the real profile.
    home = isolated_codex_home()
    previous_home = os.environ.get("CODEX_HOME")
    if home and Path(home).is_dir():
        os.environ["CODEX_HOME"] = str(home)
    try:
        try:
            R.generate(prompt, out, refs=refs, aspect="16:9",
                       name=out.stem, timeout=900)
        except R.ThumbnailError as exc:
            raise SystemExit(f"[FAIL] Codex thumbnail generation: {exc}")
        info = R.validate(out, "16:9")
        from PIL import Image
        with Image.open(out) as im:
            if im.width / im.height < 1.7 or im.width / im.height > 1.9:
                raise SystemExit(f"[FAIL] thumbnail is not 16:9: {im.size}")
        manifest = {
            "episode": args.episode,
            "title": title,
            "prompt": prompt,
            "refs": [str(x) for x in ref_paths],
            "output": str(out),
            "dimensions": [info["width"], info["height"]],
            "aspect": "16:9",
            "provider": "codex",
            "model": R.MODEL,
            "quality": R.QUALITY,
            "route": "yt_thumbnail_rules.generate",
            "codex_home": str(home),
        }
        (out.parent / "thumbnail_manifest.json").write_text(
            json.dumps(manifest, indent=2), encoding="utf-8")
        print(f"[OK] thumbnail: {out}")
    finally:
        if previous_home is None:
            os.environ.pop("CODEX_HOME", None)
        else:
            os.environ["CODEX_HOME"] = previous_home


if __name__ == "__main__":
    main()
