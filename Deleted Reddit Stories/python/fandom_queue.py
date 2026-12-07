#!/usr/bin/env python
"""Stage CreepyPasta Fandom Wiki stories as DRS episodes.

Bridges `fandom_scraper.py` (which discovers + de-duplicates the wiki's
45-minute-plus Pasta of the Month / Spotlighted stories) into the
episode queue.

Joe, 2026-10-15:
  * one story per video (a fandom story is already 45min+, so it is a
    whole episode on its own - the packer's ~60m target is not applied
    to it; a single story never gets merged with another)
  * PotM stories first, then Spotlighted
  * never reuse a story that already has an episode (fandom_scraper's
    `cache/fandom_seen.json` ledger is the authority for that)
  * the episode is written into the SAME authoritative queue file with
    a `kind=creepypasta_fandom_wiki` header, so it takes its turn in
    the existing round-robin instead of jumping the line
  * the story's wiki URL rides along on the item, so the YouTube
    description carries the correct story link

The actual queue write goes through `queue_admin.do_repack(apply=True)`
so every existing invariant (alternation gate, pinned episodes, dedup
against published stories, the episode-numbering continuation) is
preserved. Fandom items carry `source=creepypasta_fandom_wiki`, which
do_repack recognises: they are pre-vetted by the wiki's own PotM /
Spotlight editorial gate, so they bypass the Reddit author-link proof
gate and the Reddit LLM story gate, but they still flow through the
round-robin packer and the alternation gate like every other kind.

Usage:
    python python/fandom_queue.py --plan            # what WOULD be added
    python python/fandom_queue.py --add --apply     # add + repack the queue
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import fandom_scraper as FS  # noqa: E402


def fandom_items(mark_seen: bool = False) -> list[dict]:
    """Stage qualifying fandom stories as queue items, longest-first
    inside each priority tier (PotM first).

    `mark_seen` stamps each story in the de-dup ledger. It is ONLY set
    after the episode queue has been written successfully, so a failed
    write cannot silently lose stories (they would otherwise be marked
    seen without ever getting an episode)."""
    stories = FS.scan(apply_seen=mark_seen)
    items: list[dict] = []
    for s in stories:
        items.append({
            "author": "CreepyPasta Wiki",
            "title": s["title"],
            "url": s["url"],
            "words": s["words"],
            "video_type": "creepypasta_fandom_wiki",
            "source": "creepypasta_fandom_wiki",
            "tier": s["tier"],
            "body": s["story"],          # cleaned wiki text for the TTS lane
            # Side-notes / author-notes / concept blurbs - sent to the
            # LLM as INTRO-PHASE CONTEXT for the fandom wiki video type,
            # but NEVER read aloud by the TTS (Joe, 2026-10-15).
            "notes": s.get("notes", ""),
        })
    return items


def _header_for(items: list[dict]) -> str:
    """One episode header line per fandom item (1 story = 1 episode)."""
    return items


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--plan", action="store_true",
                    help="report what would be added (no write)")
    ap.add_argument("--add", action="store_true",
                    help="add fandom episodes to the queue")
    ap.add_argument("--apply", action="store_true",
                    help="write the queue (else dry run)")
    ap.add_argument("--max", type=int, default=0,
                    help="cap how many fandom episodes to stage (0 = all)")
    args = ap.parse_args()

    # PLAN never stamps the de-dup ledger - only a successful queue
    # write does (see below). A dry run therefore stays repeatable.
    items = fandom_items(mark_seen=False)
    if args.max:
        items = items[:args.max]

    import queue_admin as QA
    import episode_queue as EQ

    # Next episode number = after the last queued episode.
    existing = sorted(EQ.episodes_available())
    next_ep = (existing[-1] + 1) if existing else 1

    print(f"[FANDOM-QUEUE] {len(items)} qualifying fandom story(ies) to stage")
    for i, it in enumerate(items):
        mins = it["words"] * 0.4 / 60
        tag = "PotM" if it.get("tier") == "potm" else "SPL"
        print(f"  EP{next_ep + i}  {it['words']:>6}w ~{mins:>4.0f}m  [{tag}] "
              f"{it['title']}")
        print(f"         {it['url']}")

    if not args.add:
        if not args.plan:
            ap.print_help()
        print("\nDRY RUN - pass --add --apply to write")
        return 0

    if not args.apply:
        print("\nDRY RUN - pass --apply to write the queue")
        return 0

    # Hand the fandom items to do_repack's add_story_items path, which
    # routes them through the round-robin packer + alternation gate and
    # writes the canonical queue. do_repack recognises
    # source=creepypasta_fandom_wiki and exempts them from the Reddit
    # author-proof and LLM story gates.
    QA.do_repack(apply=True, add_story_items=items)

    # Persist the side-notes / author-notes for each staged story so the
    # episode BUILD step can hand them to the intro-phase LLM as context
    # (fandom wiki video type only). They are NEVER read aloud by the TTS
    # (Joe, 2026-10-15). Keyed by story title so prepare_episode_story_json
    # can look them up when it writes story_NN.json.
    _notes_path = ROOT / "cache" / "fandom_notes.json"
    _notes = {}
    if _notes_path.exists():
        try:
            _notes = json.loads(_notes_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            _notes = {}
    for it in items:
        if it.get("notes"):
            _notes[it["title"]] = it["notes"]
    _notes_path.write_text(json.dumps(_notes, ensure_ascii=False, indent=1),
                           encoding="utf-8")

    # The queue write succeeded, so NOW stamp the de-dup ledger - but
    # ONLY for the stories actually added this run. A --max 1 scrape
    # must NOT mark the other qualifying stories as seen, or they would
    # never get their own episode later (Joe: each story = exactly one
    # episode, ever, and the cron scrapes one per round-robin turn).
    FS.mark_seen(items)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
