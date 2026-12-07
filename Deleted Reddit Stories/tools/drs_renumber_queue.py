#!/usr/bin/env python
"""Renumber the DRS episode queue to start at EP28 onwards.

Joe, 2026-10-15: the queue was last repacked starting at EP61
(because the build-state registry had stamped EP61 `building`,
which pinned it and forced `start = max(pinned)+1 = 62`, and the
queue file itself already began at EP61). It must start at EP28 -
the episode after the last published one (EP27).

This is a PURE RENUMBERING: every episode's contents, kind, theme,
story order and round-robin position are preserved; only the episode
NUMBER changes. EP61 (the ad-hoc "Readers' Den" furniture-mover
episode) becomes EP28, EP62 -> EP29, ... EP131 -> EP98.

Also fixes the build-state registry:
  * EP28 was wrongly stamped `published` (it has no YouTube upload
    receipt - receipts only run to EP27). It is reset to `queued`
    so the slot is reusable.
  * The ad-hoc episode's `building` stamp is moved to its new
    number (EP28) so a repack cannot rewrite it mid-build.

Run:  python tools/drs_renumber_queue.py
"""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUEUE = ROOT / "cache" / "Episode Queue.txt"
STATE = ROOT / "cache" / "episode_build_state.json"
ADHOC_SRC = ROOT / "episodes" / "ep61_ad_hoc"
ADHOC_DST = ROOT / "episodes" / "episode_028"

LAST_PUBLISHED = 27          # last episode with a YouTube receipt
OLD_FIRST = 61               # current first episode in the queue
NEW_FIRST = LAST_PUBLISHED + 1   # 28
OFFSET = NEW_FIRST - OLD_FIRST   # -33


def renumber_header(line: str) -> str:
    m = re.match(r"^(##\s+EP)(\d+)(.*)$", line)
    if not m:
        return line
    old = int(m.group(2))
    new = old + OFFSET
    return f"{m.group(1)}{new:02d}{m.group(3)}"


def main() -> int:
    text = QUEUE.read_text(encoding="utf-8").replace("\r\n", "\n")
    # Split into the preamble and the episode blocks so we only
    # touch the `## EPnnn` headers (never story text, URLs or
    # the BACKLOG section, which carries no episode number).
    lines = text.split("\n")
    out = [renumber_header(ln) if ln.startswith("## EP") else ln
           for ln in lines]
    new_text = "\n".join(out)

    # Sanity: the renumbered queue must start at EP28 and keep the
    # same episode count.
    old_eps = re.findall(r"(?m)^##\s+EP(\d+)", text)
    new_eps = re.findall(r"(?m)^##\s+EP(\d+)", new_text)
    if len(old_eps) != len(new_eps):
        raise SystemExit(f"episode count changed: {len(old_eps)} -> {len(new_eps)}")
    if int(new_eps[0]) != NEW_FIRST:
        raise SystemExit(f"renumbered queue does not start at EP{NEW_FIRST}: {new_eps[0]}")

    QUEUE.write_text(new_text, encoding="utf-8")
    print(f"[RENUMB] queue {OLD_FIRST}..{OLD_FIRST+len(old_eps)-1} "
          f"-> {NEW_FIRST}..{NEW_FIRST+len(new_eps)-1} "
          f"({len(new_eps)} episodes)")

    # --- build-state registry ---------------------------------------
    data = json.loads(STATE.read_text(encoding="utf-8"))
    eps = data.get("episodes", {})
    fixed = {}
    for key, entry in eps.items():
        n = int(key)
        # EP28 was stamped `published` with no receipt - reset it so
        # the slot is reusable (it becomes the ad-hoc episode below).
        # EP61's `building` stamp moves to EP28 (its new number).
        if n == 28 and entry.get("state") == "published":
            continue
        new_n = n + OFFSET if n >= OLD_FIRST else n
        fixed[f"{new_n:03d}"] = entry
    # The ad-hoc episode is now EP28 and is still mid-build.
    fixed[f"{NEW_FIRST:03d}"] = {
        "state": "building",
        "since": int(__import__("time").time()),
        "who": "AdHoc-Readers-Den-renumbered",
    }
    data["episodes"] = fixed
    STATE.write_text(json.dumps(data, indent=2, ensure_ascii=False),
                     encoding="utf-8")
    print(f"[RENUMB] registry: EP28 reset to building (ad-hoc), "
          f"stale EP28 'published' removed")

    # --- ad-hoc episode folder --------------------------------------
    if ADHOC_SRC.is_dir() and not ADHOC_DST.is_dir():
        shutil.move(str(ADHOC_SRC), str(ADHOC_DST))
        print(f"[RENUMB] episodes/ep61_ad_hoc -> episodes/episode_028")
    elif ADHOC_DST.is_dir():
        print(f"[RENUMB] episodes/episode_028 already present")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
