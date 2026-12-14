#!/usr/bin/env python3
"""terminal_theme_selector.py — interactive terminal color theme picker.

Loads terminal_themes.json (the SAME hex values the Remotion render uses)
and shows every theme with a live color preview using ANSI truecolor
(24-bit) escapes — the preview text is literally colored with the theme's
main hex code, so what you see IS what ships in the video.

Usage:
    from terminal_theme_selector import pick_terminal_theme
    theme = pick_terminal_theme()          # interactive
    theme = pick_terminal_theme("blue")    # non-interactive (CLI arg)
"""
import json
import sys
from pathlib import Path

THEMES_FILE = Path(__file__).parent / "terminal_themes.json"

# ANSI truecolor: fg = ESC[38;2;r;g;bm , bg = ESC[48;2;r;g;bm
def _rgb(hexcode: str) -> tuple:
    h = hexcode.lstrip("#")
    return tuple(int(h[i : i + 2], 16) for i in (0, 2, 4))


def _fg(hexcode: str) -> str:
    r, g, b = _rgb(hexcode)
    return f"\x1b[38;2;{r};{g};{b}m"


def _bg(hexcode: str) -> str:
    r, g, b = _rgb(hexcode)
    return f"\x1b[48;2;{r};{g};{b}m"


RESET = "\x1b[0m"
BOLD = "\x1b[1m"
DIM = "\x1b[2m"


def _load_themes() -> dict:
    if not THEMES_FILE.exists():
        print(f"[FAIL] theme catalog missing: {THEMES_FILE}")
        sys.exit(1)
    return json.loads(THEMES_FILE.read_text(encoding="utf-8"))


def _swatch(name: str, theme: dict) -> str:
    """One preview line: colored name + hex codes, all in the theme's own
    main color so the selection itself shows the real render color."""
    main = theme["main"]
    dim = theme["dim"]
    bright = theme["bright"]
    accent = theme["accent"]
    line = (
        f"{_fg(main)}{name:<16}{RESET}"
        f"  {_bg(main)}{'  '}{RESET}"
        f"  {_fg(main)}main {main}{RESET}"
        f"  {_fg(dim)}dim {dim}{RESET}"
        f"  {_fg(bright)}bright {bright}{RESET}"
        f"  {_fg(accent)}accent {accent}{RESET}"
    )
    return line


def pick_terminal_theme(preferred: str | None = None) -> str:
    """Return a theme NAME (key into terminal_themes.json / TS catalog).
    If preferred is given and valid, use it without prompting."""
    themes = _load_themes()
    names = list(themes.keys())

    if preferred:
        # Friendly alias used by CP setup: "pink" is the canonical
        # magenta-pink palette in the shared theme catalog.
        preferred = {"pink": "magenta-pink"}.get(preferred.lower(), preferred.lower())
        if preferred in themes:
            return preferred
        print(f"[warn] unknown theme '{preferred}', showing picker")

    print()
    print(f"{BOLD}TERMINAL COLOR THEME{RESET}  (the preview shows the actual")
    print(f"{BOLD}hex colors used in the render — the text is colored with")
    print(f"{BOLD}each theme's main code){RESET}")
    print()
    for i, name in enumerate(names):
        t = themes[name]
        num = f"{i:2d})"
        print(f"  {num} {_swatch(name, t)}")
    print()
    while True:
        raw = input(f"  Select theme [0-{len(names) - 1}] or name (default green): ").strip().lower()
        if not raw:
            return "green"
        if raw.isdigit() and 0 <= int(raw) < len(names):
            return names[int(raw)]
        if raw in themes:
            return raw
        print(f"  {DIM}invalid — pick 0-{len(names) - 1} or a theme name{RESET}")


def list_themes_plain() -> None:
    """Non-color fallback (for logs / non-tty)."""
    themes = _load_themes()
    for name, t in themes.items():
        print(f"  {name:<16} main={t['main']} dim={t['dim']} bright={t['bright']} accent={t['accent']}")


if __name__ == "__main__":
    pref = sys.argv[1] if len(sys.argv) > 1 else None
    if pref == "--plain":
        list_themes_plain()
    else:
        chosen = pick_terminal_theme(pref)
        print(f"{RESET}chosen: {chosen}")
