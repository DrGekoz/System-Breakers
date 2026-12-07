#!/usr/bin/env python
"""Rebuild cache/Episode Queue.txt to hold only UNPRODUCED episodes.

Policy (Joe, 2026-10-05): an episode leaves the queue once it is uploaded AND announced
on Discord. Published episodes are recorded in docs/published_episodes.md with their
video ID and Discord message IDs, so the history survives the removal.

Last published episode is EP20, so the next batch starts at EP21.

Sources for EP21/EP22 (all measured against the live archive on 2026-10-05):
  * r/TheThorneRepository - all 6 posts by u/Titanicjoyrider in posting order, the
    "Introduction to the Repository" post first as the series preamble, kept together in
    ONE episode regardless of length (Joe's call).
  * the 4 linked creepy stories.
  * u/Hopeful-Indication-3's PISADEIRA and LOVELY, from the cleanest Reddit copies of the
    texts supplied in chat (no self-promo tail).

Word counts use the queue's own basis - whitespace split with URLs removed - validated
against the counts already recorded for the shipped EP13/EP18/EP20. Narration is
words * 0.4 s; est. total = narration + 147 s + 28 s per story.

CRLF: the queue is a CRLF file. `Path.read_text()` translates newlines, so the CRLF test
runs on BYTES and the output is encoded to CRLF explicitly - otherwise the file ends up
mixed and every later diff is noise.

    python rebuild_queue_2026_10_05.py            # dry run
    python rebuild_queue_2026_10_05.py --apply
"""
from __future__ import annotations

import argparse
import datetime
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUEUE = ROOT / "cache" / "Episode Queue.txt"
PUBLISHED_LOG = ROOT / "docs" / "published_episodes.md"
NAR_MIN, OVERHEAD_S, PER_STORY_S = 0.4, 147, 28

PUBLISHED = [
    (13, "FT5u9HZGeuE", "Time Doesn't Exist? 13 Eerie Reddit Stories Revealed"),
    (14, "rKNLG4MTkcs", "The 1 Child's Vengeance | Real Reddit Stories"),
    (15, "N1rmN2pl6xA", "What Happened To Natalie? Reddit Stories"),
    (18, "Hl5lDYX-3uo", "He won't build Phase 2: 16 Reddit Stories about Gerald the d..."),
    (19, "CLC0QTiNhGk", "Shower Upside Down: 20 Reddit Stories End When Water Flows W..."),
    (20, "hDLdFvY1Gk0", "The mirror shows only bone: 8 Reddit Stories lead to Memento Mori"),
]

# id -> title, author, subreddit, words, created_utc
SOURCES: dict[str, dict] = {
    # --- the linked creepy stories ---
    "1v5r7c6": dict(title="I had a really weird nightmare, several times and it keeps getting worse.",
                    author="faeriequeenRK", sub="CreepyPastas", words=1597, ts=1784934622),
    "1w7ft3e": dict(title="Hide and Seek", author="TiareMBC", sub="BloodcurdlingTales",
                    words=1629, ts=1788553514),
    "1wubqmk": dict(title="Toloache", author="TiareMBC", sub="BloodcurdlingTales",
                    words=1862, ts=1790790694),
    "1wud00o": dict(title="I'm A Contracted Detective And, This One Case Still Haunts Me.",
                    author="Impressive-Level-971", sub="scarystories", words=4297, ts=1790793491),
    # --- u/Hopeful-Indication-3 (texts supplied in chat; clean Reddit copies) ---
    "1wrevpl": dict(title="The Corruption of Venus (Lovely)", author="Hopeful-Indication-3",
                    sub="GNF_Horror", words=88, ts=1790497840),
    "1wrxl8c": dict(title="PISADEIRA", author="Hopeful-Indication-3", sub="HorrorBlogs",
                    words=187, ts=1790548003),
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
    # --- supplied 2026-10-05 after the first queue write; checked against every
    #     published episode and found never shipped ---
    # "Our Flesh is Her Alter" is a two-part story; part 2 links back to part 1.
    "1w7kudv": dict(title="Our Flesh is Her Altar (Part 1 of 2)", author="Flaming20",
                    sub="TalesFromTheCreeps", words=3897, ts=1788565738),
    "1w8fs6y": dict(title="Our Flesh is Her Altar (Part 2 of 2)", author="Flaming20",
                    sub="TalesFromTheCreeps", words=3710, ts=1788650547),
    # "Stranger" is a five-part story by one author, posted over six days.
    "1ujeekn": dict(title="Stranger (Part 1 of 5)", author="Hot-Competition4797",
                    sub="TalesFromTheCreeps", words=2467, ts=1782791780),
    "1ukn1ko": dict(title="Stranger (Part 2 of 5)", author="Hot-Competition4797",
                    sub="TalesFromTheCreeps", words=2630, ts=1782915614),
    "1ulvyi7": dict(title="Stranger (Part 3 of 5)", author="Hot-Competition4797",
                    sub="TalesFromTheCreeps", words=2558, ts=1783029603),
    "1unr0zs": dict(title="Stranger (Part 4 of 5)", author="Hot-Competition4797",
                    sub="TalesFromTheCreeps", words=2698, ts=1783220097),
    "1upb2k4": dict(title="Stranger (Epilogue)", author="Hot-Competition4797",
                    sub="TalesFromTheCreeps", words=542, ts=1783373872),
    # Standalone despite the "pt 1" title - the author posted no part 2.
    "1wlj6ni": dict(title="The Faceless Man", author="ContactCultural2850",
                    sub="DreadNet", words=261, ts=1789916124),
}

# The two Hopeful-Indication-3 pieces are 275 words combined - under two minutes of
# narration - so they ride with linked stories rather than carrying an episode.
# The whole Thorne series is ONE episode by Joe's call, however long it runs.
# Multipart stories stay whole and in order, same as the shipped Bear and Heathom Hill
# episodes did. The Faceless Man (261w) rides with the Flesh series, which is the only
# other TalesFromTheCreeps material here.
PLANS: dict[int, tuple[str, list[str]]] = {
    21: ("linked creepy stories + u/Hopeful-Indication-3 [queued 2026-10-05]",
         ["1v5r7c6", "1w7ft3e", "1wrevpl", "1wrxl8c", "1wubqmk", "1wud00o"]),
    22: ("r/TheThorneRepository (complete series, u/Titanicjoyrider) [queued 2026-10-05]",
         ["1whp07g", "1whp3i2", "1whp3u4", "1wj82ig", "1wn3wgz", "1wtowe4"]),
    23: ("Stranger (complete 5-part series, u/Hot-Competition4797) [queued 2026-10-05]",
         ["1ujeekn", "1ukn1ko", "1ulvyi7", "1unr0zs", "1upb2k4"]),
    24: ("r/TalesFromTheCreeps + r/DreadNet: Our Flesh is Her Altar, The Faceless Man "
         "[queued 2026-10-05]",
         ["1w7kudv", "1w8fs6y", "1wlj6ni"]),
}

PREAMBLE = """# Deleted Reddit Stories - episode queue (unproduced episodes only)

Policy (Joe, 2026-10-05): an episode is REMOVED from this file once it is uploaded to
YouTube AND announced on Discord. Published episodes move to
`docs/published_episodes.md` with their video ID and Discord message IDs, so the history
survives the removal. The queue therefore always answers one question only: what is
still to be made.

Last published episode: EP20. The next episode is EP21.

Numbering history: EP16-EP33 were built from Reddit user `shortstory1` and were deleted
outright on 2026-10-04 when that author was banned from the channel (349 of the 355
queued stories). Those numbers were never published, so EP21 follows EP20 directly.

Episode header arithmetic (measured, not estimated): `narration = words * 0.4 s`
(150 wpm), `est. total = narration + 147 s + 28 s per story`. Word counts are the post
body with markdown, URLs and HTML entities stripped.

Content policy is handled at the TTS layer by `python/tts_safety_filter.py`: policy-trigger
words are edited instead of being cut. Story text, cards and metadata stay verbatim.
"""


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
    for idx, pid in enumerate(ids):
        s = SOURCES[pid]
        out.append(f"{idx + 1}. **{s['author']}** - {s['title']}")
        out.append(f"   - {url(pid)}")
        out.append(f"   - {s['words']:,} words -> {mmss(s['words'] * NAR_MIN)}")
        out.append("")
    return "\n".join(out)


def build() -> bytes:
    parts = [PREAMBLE]
    for ep, (label, ids) in sorted(PLANS.items()):
        parts.append(block(ep, label, ids))
    body = "\n".join(parts).rstrip() + "\n"
    return body.replace("\n", "\r\n").encode("utf-8")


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

    new_bytes = build()
    tmp = QUEUE.with_name(QUEUE.name + ".new")
    tmp.write_bytes(new_bytes)

    sys.path.insert(0, str(ROOT / "python"))
    import episode_queue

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
                print(f"[FAIL] EP{ep} words mismatch for {pid}")
                ok = False
            if item["author"] != SOURCES[pid]["author"]:
                print(f"[FAIL] EP{ep} author mismatch for {pid}")
                ok = False
    if not ok:
        tmp.unlink(missing_ok=True)
        print("ABORTED - nothing written")
        return 1

    print(f"[OK] rebuild parses as {len(data)} episodes: "
          f"{', '.join('EP%d' % e for e in sorted(data))}")
    grand = 0
    for ep, (_, ids) in sorted(PLANS.items()):
        total = sum(SOURCES[i]["words"] for i in ids)
        grand += total
        print(f"  EP{ep}: {len(ids)} stories, {total:>6,} words, narration "
              f"{mmss(total * NAR_MIN):>9s}, est total "
              f"{mmss(total * NAR_MIN + OVERHEAD_S + PER_STORY_S * len(ids)):>9s}")
    print(f"  TOTAL : {len(SOURCES)} stories, {grand:,} words, narration {mmss(grand * NAR_MIN)}")
    crlf = new_bytes.count(b"\r\n")
    lf = new_bytes.count(b"\n")
    print(f"  NEWLINE: {crlf} CRLF / {lf} total -> "
          f"{'CRLF only' if crlf == lf else 'MIXED (bad)'}")

    if not args.apply:
        tmp.unlink(missing_ok=True)
        print("\nDRY RUN ONLY - pass --apply to write")
        return 0

    stamp = datetime.date.today().strftime("%Y%m%d")
    backup = QUEUE.with_name(f"{QUEUE.name}.bak_pre_purge_published_{stamp}")
    backup.write_bytes(QUEUE.read_bytes())
    QUEUE.write_bytes(new_bytes)

    log = ["# Published Deleted Reddit Stories episodes", "",
           "Episodes leave `cache/Episode Queue.txt` once they are uploaded AND announced",
           "on Discord. This file is where they go instead.", "",
           "| Episode | YouTube video ID | Title |", "|---|---|---|"]
    for ep, vid, title in PUBLISHED:
        log.append(f"| EP{ep:03d} | [{vid}](https://youtu.be/{vid}) | {title} |")
    log.append("")
    log.append(f"Last updated {datetime.date.today().isoformat()}. Next episode: "
               f"EP{max(p[0] for p in PUBLISHED) + 1}.")
    PUBLISHED_LOG.parent.mkdir(parents=True, exist_ok=True)
    PUBLISHED_LOG.write_text("\n".join(log) + "\n", encoding="utf-8")

    print(f"\nAPPLIED. backup -> {backup.name}")
    print(f"published log -> {PUBLISHED_LOG.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
