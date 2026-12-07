#!/usr/bin/env python
"""Append the 2026-10-05 episodes to cache/Episode Queue.txt.

Sources (12 stories, every one measured against the live archive on 2026-10-05):

  * r/TheThorneRepository - all 6 posts, u/Titanicjoyrider, in posting order, the
    "Introduction to the Repository" post first as the series preamble.
  * the 4 linked creepy stories (CreepyPastas / scarystories / BloodcurdlingTales x2).
  * u/Hopeful-Indication-3's PISADEIRA and LOVELY, from the cleanest Reddit copies of
    the texts supplied in chat (no self-promo tail).

Word counts use the queue's own basis - whitespace split with URLs removed - which was
validated against the counts already recorded for EP13/EP18/EP20. Narration is
words * 0.4 s; est. total = narration + 147 s + 28 s per story.

CRLF: the queue is a CRLF file. `Path.read_text()` translates newlines, so the CRLF test
has to run on BYTES and the appended text has to be re-encoded to CRLF explicitly -
otherwise the file ends up mixed and every later diff is noise.

    python append_episodes_2026_10_05.py            # dry run
    python append_episodes_2026_10_05.py --apply
"""
from __future__ import annotations

import argparse
import datetime
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUEUE = ROOT / "cache" / "Episode Queue.txt"
NAR_MIN, OVERHEAD_S, PER_STORY_S = 0.4, 147, 28

# id -> title, author, subreddit, words, created_utc
SOURCES: dict[str, dict] = {
    # --- r/TheThorneRepository, u/Titanicjoyrider, in posting order ---
    "1whp07g": dict(title="Introduction to the Repository", author="Titanicjoyrider",
                    sub="TheThorneRepository", words=1056, ts=1789539397),
    "1whp3i2": dict(title="The Liminal Road", author="Titanicjoyrider",
                    sub="TheThorneRepository", words=4477, ts=1789539699),
    "1whp3u4": dict(title="The Train", author="Titanicjoyrider",
                    sub="TheThorneRepository", words=5441, ts=1789539730),
    "1wj82ig": dict(title="In Flight Meal", author="Titanicjoyrider",
                    sub="TheThorneRepository", words=6917, ts=1789683256),
    "1wn3wgz": dict(title="Crush Depth", author="Titanicjoyrider",
                    sub="TheThorneRepository", words=6208, ts=1790066486),
    "1wtowe4": dict(title="A Fare Price", author="Titanicjoyrider",
                    sub="TheThorneRepository", words=6191, ts=1790722868),
    # --- the linked stories ---
    "1v5r7c6": dict(title="I had a really weird nightmare, several times and it keeps getting worse.",
                    author="faeriequeenRK", sub="CreepyPastas", words=1597, ts=1784934622),
    "1w7ft3e": dict(title="Hide and Seek", author="TiareMBC", sub="BloodcurdlingTales",
                    words=1629, ts=1788553514),
    "1wubqmk": dict(title="Toloache", author="TiareMBC", sub="BloodcurdlingTales",
                    words=1862, ts=1790790694),
    "1wud00o": dict(title="I'm A Contracted Detective And, This One Case Still Haunts Me.",
                    author="Impressive-Level-971", sub="scarystories", words=4297, ts=1790793491),
    # --- u/Hopeful-Indication-3 (texts supplied in chat; clean Reddit copies) ---
    "1wrxl8c": dict(title="PISADEIRA", author="Hopeful-Indication-3", sub="HorrorBlogs",
                    words=187, ts=1790548003),
    "1wrevpl": dict(title="The Corruption of Venus (Lovely)", author="Hopeful-Indication-3",
                    sub="GNF_Horror", words=88, ts=1790497840),
}

# The two Hopeful-Indication-3 pieces are 275 words combined - under two minutes of
# narration - so they ride with linked stories rather than carrying an episode, and the
# linked set is split so no episode lands well past the ~52-55 min narration target.
# The Thorne series keeps its own episodes so posting order reads as a series.
PLANS: dict[int, tuple[str, list[str]]] = {
    34: ("linked creepy stories [new sources 2026-10-05]",
         ["1v5r7c6", "1w7ft3e", "1wrevpl", "1wrxl8c"]),
    35: ("linked creepy stories part 2 [new sources 2026-10-05]", ["1wubqmk", "1wud00o"]),
    36: ("TheThorneRepository 1 of 5 [new sources 2026-10-05]", ["1whp07g", "1whp3i2"]),
    37: ("TheThorneRepository 2 of 5 [new sources 2026-10-05]", ["1whp3u4"]),
    38: ("TheThorneRepository 3 of 5 [new sources 2026-10-05]", ["1wj82ig"]),
    39: ("TheThorneRepository 4 of 5 [new sources 2026-10-05]", ["1wn3wgz"]),
    40: ("TheThorneRepository 5 of 5 [new sources 2026-10-05]", ["1wtowe4"]),
}


def mmss(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s // 60}m {s % 60:02d}s"


def url(pid: str) -> str:
    s = SOURCES[pid]
    return f"https://www.reddit.com/r/{s['sub']}/comments/{pid}/"


def block(ep: int, label: str, ids: list[str]) -> str:
    total = sum(SOURCES[i]["words"] for i in ids)
    narration = total * NAR_MIN
    est = narration + OVERHEAD_S + PER_STORY_S * len(ids)
    out = [f"## EP{ep} - {len(ids)} stories | narration {mmss(narration)} | "
           f"est. total {mmss(est)}  [{label}]", ""]
    for idx, pid in enumerate(ids, 1):
        s = SOURCES[pid]
        out.append(f"{idx}. **{s['author']}** - {s['title']}")
        out.append(f"   - {url(pid)}")
        out.append(f"   - {s['words']:,} words -> {mmss(s['words'] * NAR_MIN)}")
        out.append("")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    for ep, (_, ids) in sorted(PLANS.items()):
        ts = [SOURCES[i]["ts"] for i in ids]
        if ts != sorted(ts):
            print(f"[FAIL] EP{ep} is not in posting order")
            return 1
    used = [i for _, ids in PLANS.values() for i in ids]
    if sorted(used) != sorted(SOURCES):
        print(f"[FAIL] source set mismatch: unused={set(SOURCES) - set(used)} "
              f"dupes={[i for i in set(used) if used.count(i) > 1]}")
        return 1

    original = QUEUE.read_bytes()
    crlf = b"\r\n" in original
    raw = original.decode("utf-8")
    if crlf:
        raw = raw.replace("\r\n", "\n")

    new = "\n\n".join(block(ep, label, ids) for ep, (label, ids) in sorted(PLANS.items()))
    merged = (raw + "\n" + new).encode("utf-8")
    if crlf:
        merged = merged.replace(b"\n", b"\r\n")

    tmp = QUEUE.with_name(QUEUE.name + ".new")
    tmp.write_bytes(merged)

    sys.path.insert(0, str(ROOT / "python"))
    import episode_queue

    before = episode_queue.load(QUEUE)
    data = episode_queue.load(tmp)

    ok = True
    for ep, (_, ids) in sorted(PLANS.items()):
        got = data.get(ep) or []
        if len(got) != len(ids):
            print(f"[FAIL] EP{ep} parsed as {len(got)} items, expected {len(ids)}")
            ok = False
            continue
        for item, pid in zip(got, ids):
            if item["url"] != url(pid):
                print(f"[FAIL] EP{ep} url mismatch: {item['url']}")
                ok = False
            if item["words"] != SOURCES[pid]["words"]:
                print(f"[FAIL] EP{ep} words mismatch for {pid}: "
                      f"{item['words']} != {SOURCES[pid]['words']}")
                ok = False
    for ep, items in before.items():
        if ep not in PLANS and data.get(ep) != items:
            print(f"[FAIL] existing EP{ep} changed")
            ok = False
    # the appended region must be byte-identical to what we built
    if merged[:len(original)] != original:
        print("[FAIL] existing bytes were altered")
        ok = False
    if not ok:
        tmp.unlink(missing_ok=True)
        print("ABORTED - nothing written")
        return 1

    print(f"[OK] parsed {len(data)} episodes, existing bytes untouched, "
          f"CRLF {'preserved' if crlf else 'file was LF'}")
    grand = 0
    for ep, (_, ids) in sorted(PLANS.items()):
        total = sum(SOURCES[i]["words"] for i in ids)
        grand += total
        print(f"  EP{ep}: {len(ids)} stories, {total:>6,} words, narration "
              f"{mmss(total * NAR_MIN):>9s}, est total "
              f"{mmss(total * NAR_MIN + OVERHEAD_S + PER_STORY_S * len(ids)):>9s}")
    print(f"  TOTAL : {len(SOURCES)} stories, {grand:,} words, "
          f"narration {mmss(grand * NAR_MIN)}")

    if not args.apply:
        tmp.unlink(missing_ok=True)
        print("\nDRY RUN ONLY - pass --apply to write")
        return 0

    stamp = datetime.date.today().strftime("%Y%m%d")
    backup = QUEUE.with_name(f"{QUEUE.name}.bak_new_eps_{stamp}")
    backup.write_bytes(original)
    QUEUE.write_bytes(merged)
    print(f"\nAPPLIED. backup -> {backup.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
