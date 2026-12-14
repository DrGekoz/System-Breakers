"""Coloured console lines for the Breeze launcher.

The launcher needs a handful of coloured headers, and cmd's escape-variable
trick is not reliable here: `for /f %%a in ('echo prompt $E ^| cmd')` produced
ESC followed by a SPACE (codepoints 27 and 32), so `%ESC%[96m...` came out as a
malformed sequence and printed the literal "[96m". Python can enable VT on the
console properly, so the launcher calls this instead.

    python breeze_console.py <style> "text"

Styles: head, ok, warn, bad, dim, info. Falls back to plain text when VT is
unavailable or NO_COLOR / BREEZE_COLOR=0 is set.
"""
from __future__ import annotations

import ctypes
import os
import sys

STYLES = {
    "head": "96",   # cyan  - section headers
    "ok": "92",     # green - healthy
    "warn": "93",   # yellow
    "bad": "91",    # red   - failures
    "dim": "90",    # grey  - secondary
    "info": "97",   # white
}


def enable_vt() -> bool:
    if os.environ.get("NO_COLOR") or os.environ.get("BREEZE_COLOR", "1") == "0":
        return False
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)
        mode = ctypes.c_ulong()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:
        return False


def main(argv: list[str]) -> int:
    if not argv:
        return 1
    style = STYLES.get(argv[0], STYLES["info"])
    text = argv[1] if len(argv) > 1 else ""
    if enable_vt():
        print(f"\033[{style}m{text}\033[0m", flush=True)
    else:
        print(text, flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
