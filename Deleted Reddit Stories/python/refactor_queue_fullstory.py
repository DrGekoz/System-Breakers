#!/usr/bin/env python
"""Refactor `cache/Episode Queue.txt` after a full-version / duplicate correction.

The queue is plain text and every downstream stage reads it through
`python/episode_queue.py`, so the refactor is a text rebuild: keep the preamble, rebuild the
episode blocks that changed, recompute each header, leave every other episode byte-identical.

Episode header formula (reverse-engineered from the shipped queue, holds for EP13-EP37):
    narration   = words * 0.4 s
    est. total  = narration + 147 s + 28 s per story

Edits are declared in EDITS (post-id keyed) so the same tool can apply a comment-note removal
or a truncated -> full version replacement:

    {"id": "<post id>", "action": "remove" | "replace",
     "replace_with": {"author": ..., "title": ..., "url": ..., "words": ...},
     "reason": ...}

    python python/refactor_queue_fullstory.py --dry-run
    python python/refactor_queue_fullstory.py --apply
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
QUEUE = ROOT / "cache" / "Episode Queue.txt"
REPORT = ROOT / "cache" / "fullstory_refactor_report.json"

SECONDS_PER_WORD = 0.4
FIXED_OVERHEAD_S = 147.0
PER_STORY_OVERHEAD_S = 28.0

# Decisions applied by this tool (episodes 16+ only: EP13-EP15 are already produced).
EDITS: list[dict] = [
    {
        "id": "1v9xda2",
        "action": "remove",
        "reason": (
            "Queued item is the 169-word micro teaser of 'The divorce'. The author's own comment "
            "on the post reads 'Read full story here: r/Odd_directions/comments/1hmslsf/the_divorce/'. "
            "The full 4,507-word story is already queued at EP16 #5 as r/TalesFromTheCreeps "
            "1wn5ubw (99.98% text match with the linked copy), so the teaser is removed rather "
            "than duplicated."
        ),
    },
    {
        "id": "1w7wbor",
        "action": "remove",
        "reason": (
            "Second micro teaser (193 words, r/microhorrorstories, 'The two ghosts that are "
            "haunting this house, are divorcing each other...') of the same story as 1v9xda2. "
            "No comments of its own, but it shares the full story's distinctive closing phrase "
            "'the two divorcing ghosts' with 1wn5ubw 'The divorce' (4,507 words, already queued "
            "at EP16), which the sibling copy's comment links to by URL. A containment-only "
            "match was rejected as too weak to act on (see the 1w90ysh near-miss, a different "
            "story that passed containment but shares no distinctive phrasing)."
        ),
    },
]

_ITEM = re.compile(r"^(\d+)\.\s+\*\*(.+?)\*\*\s+-\s+(.*)$")


def fmt_seconds(seconds: float) -> str:
    m, s = divmod(int(round(seconds)), 60)
    return f"{m}m {s:02d}s"


def fmt_item_seconds(seconds: float) -> str:
    """Match the shipped queue's per-item formatting exactly (2m 60s and all)."""
    m = int(seconds // 60)
    s = int(round(seconds - m * 60))
    return f"{m}m {s:02d}s"


def parse(text: str):
    """Return (preamble, [(episode_number, header_meta, [items])])."""
    parts = re.split(r"(?m)^(##\s+EP\d+.*)$", text)
    preamble = parts[0]
    episodes = []
    for i in range(1, len(parts), 2):
        header = parts[i]
        body = parts[i + 1] if i + 1 < len(parts) else ""
        ep = int(re.match(r"##\s+EP(\d+)", header).group(1))
        items, cur = [], None
        for line in body.split("\n"):
            m = _ITEM.match(line.strip())
            if m:
                cur = {"num": int(m.group(1)), "author": m.group(2).strip(),
                       "title": m.group(3).strip(), "url": "", "local": "", "words": 0}
                items.append(cur)
                continue
            if cur is None:
                continue
            s = line.strip()
            mu = re.match(r"^-\s+(https?://\S+)$", s)
            ml = re.match(r"^-\s+local source:\s*(.+)$", s)
            mw = re.match(r"^-\s+([\d,]+)\s+words?\s*->", s)
            if mu:
                cur["url"] = mu.group(1)
            elif ml:
                cur["local"] = ml.group(1).strip()
            elif mw:
                cur["words"] = int(mw.group(1).replace(",", ""))
        episodes.append((ep, items))
    return preamble, episodes


def render_item(num: int, it: dict) -> list[str]:
    out = [f"{num}. **{it['author']}** - {it['title']}"]
    if it.get("url"):
        out.append(f"   - {it['url']}")
    if it.get("local"):
        out.append(f"   - local source: {it['local']}")
    secs = it["words"] * SECONDS_PER_WORD
    out.append(f"   - {format(it['words'], ',')} words -> ~{fmt_item_seconds(secs)}")
    return out


def episode_header(ep: int, items: list[dict]) -> str:
    words = sum(i["words"] for i in items)
    narration = words * SECONDS_PER_WORD
    est = narration + FIXED_OVERHEAD_S + PER_STORY_OVERHEAD_S * len(items)
    return (f"## EP{ep} - {len(items)} stories | narration {fmt_seconds(narration)} "
            f"| est. total {fmt_seconds(est)}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    raw = QUEUE.read_bytes()
    newline = "\r\n" if b"\r\n" in raw else "\n"
    text = raw.decode("utf-8").replace("\r\n", "\n")
    preamble, episodes = parse(text)
    edits = {e["id"]: e for e in EDITS}
    changes: list[dict] = []

    new_episodes = []
    for ep, items in episodes:
        out_items, touched = [], False
        for it in items:
            m = re.search(r"/comments/([a-z0-9]+)", it.get("url") or "")
            pid = m.group(1) if m else ""
            edit = edits.get(pid)
            if not edit or ep < 16:
                out_items.append(it)
                continue
            touched = True
            if edit["action"] == "remove":
                changes.append({"episode": ep, "action": "remove", "id": pid,
                                "author": it["author"], "title": it["title"],
                                "words": it["words"], "reason": edit["reason"]})
            elif edit["action"] == "replace":
                rep = edit["replace_with"]
                changes.append({"episode": ep, "action": "replace", "id": pid,
                                "from": {"author": it["author"], "title": it["title"],
                                         "url": it.get("url"), "words": it["words"]},
                                "to": rep, "reason": edit["reason"]})
                it = {**it, **rep}
                out_items.append(it)
        for n, it in enumerate(out_items, 1):
            it["num"] = n
        if touched or ep in {14, 15}:
            new_episodes.append((ep, out_items))
        else:
            new_episodes.append((ep, out_items))

    blocks = []
    for ep, items in new_episodes:
        blocks.append(episode_header(ep, items) + "\n\n" +
                      "\n".join("\n".join(render_item(n, it)) for n, it in enumerate(items, 1)) + "\n")
    new_text = preamble + "\n".join(blocks) + "\n"

    if args.dry_run or not args.apply:
        print(f"changes: {len(changes)}")
        for c in changes:
            print(" ", json.dumps(c, ensure_ascii=False)[:300])
        print(f"text length {len(text)} -> {len(new_text)}")
        return 0

    backup = QUEUE.with_suffix(".txt.bak_pre_fullstory_refactor")
    if not backup.exists():
        shutil.copy2(QUEUE, backup)
    with open(QUEUE, "w", encoding="utf-8", newline="") as fh:
        fh.write(new_text.replace("\n", newline))
    REPORT.write_text(json.dumps(changes, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"applied {len(changes)} changes; backup: {backup}")
    for c in changes:
        print(" ", json.dumps(c, ensure_ascii=False)[:200])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
