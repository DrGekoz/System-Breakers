#!/usr/bin/env python
"""Ingest the H4V30N1YH311 story parts (Joe, 2026-10-15, override
permission received) into the DRS queue as `submitted_stories`.

Joe linked 7 "hub" posts. The hub posts themselves are NOT used -
only the story-part links INSIDE them. Each /s/ shortlink resolves
to a real post in r/TalesFromTheCreeps (the author's archive,
retrieved via Arctic Shift). The shortlink -> post-id mapping was
built by matching each hub's labelled link to the author's archive
post titles (verified by reading each post's selftext header).

Stories are added as plain `submitted_stories` (video_type=None),
so they join the round-robin as ordinary Submitted Stories and are
prioritised right after the furniture-mover stories.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "python") not in sys.path:
    sys.path.insert(0, str(ROOT / "python"))

import queue_admin as QA

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

# shortlink -> real post id (r/TalesFromTheCreeps)
SHORTLINK_MAP = {
    # Wendigoon (hub 1ughhgo) - parts 1, 2, 3
    "oO3snUW8ud": "1rogrh5",   # part 1
    "49kQIlp4TG": "1rparn3",   # part 2
    "quVoaMLNWg": "1rq6jce",   # part 3 (final)
    # The god of hunger (hub 1ughc9q) - 15 parts, top to bottom
    "M6Fq4kcpGj": "1rlltey",   # part 1  (Magician)
    "kOIHc5TSak": "1rmnbx5",   # part 2  (high priestess)
    "ofNz1lzZx6": "1rncopi",   # part 3  (Reversed death)
    "chZS0ca2vO": "1ro6oiu",   # part 4  (emperor)
    "Wa1Du5zBR7": "1rp11gu",   # part 5  (Reversed tower)
    "fZdNakP8lB": "1rqwdu1",   # part 6  (Reversed revolver)
    "SIWQ0stMAR": "1rspb83",   # part 7  (chariot)
    "wrbawEV5UZ": "1s1013p",   # part 8  (Strength)
    "GW73Yinpo7": "1s5pso6",   # part 9  (hermit)
    "Oer7GSKHXU": "1se8m7y",   # part 10 (Reversed hanged)
    "0W2PCTUBR3": "1sby3ss",   # part 11 (wheel of fortune / reversed 0)
    "QmcIwgtKtj": "1sjqx1v",   # part 12 (Justice / cause and effect)
    "SGXEDqlI0Z": "1t5dk69",   # part 13 (hanged man, first half)
    "ZHc2N2sUxm": "1t6aavq",   # part 14 (hanged man, second half)
    "ws6CEwhdQB": "1ufcnvb",   # part 15 (Death, END)
    # One off stories (hub 1ugfxam)
    "cyjMjVGffX": "1rkyo2o",   # Cats and Dogs are Angels
    "Q4GF6rB6CL": "1rrbh67",   # I edit haunted photos and videos
    "UClIFRMvQR": "1rt9wpp",   # vending machine at my new job
    "mjByPqwT36": "1scn1wz",   # Eight-legged dreams
    "ZKQcK2PJL9": "1tdglie",   # The gift of the new, the promise of the old
    "CgsiQnuG5Z": "1tpdsge",   # Empty paper for empty eyes
    # Challenge writing (hub 1ugg8l4)
    "F91nXw1d0K": "1sd3xyk",   # Pink Rabbit (April submission)
    "6HGMaPcL1Y": "1t793ww",   # The dancing doll TV show (May submission)
    "FUAqrYdrxR": "1u5te8o",   # "H-Hello" (June submission)
    # My grandfather was a miner (hub 1wi3a7l) - parts 1, 2
    "1wisub7": "1wisub7",      # part 1
    "1wjpdjm": "1wjpdjm",      # part 2
    # Glass god (hub 1w0qi2q)
    "1w0qgdj": "1w0qgdj",      # part 1
    # Tales From Over the Edge (hub 1uhdzkj)
    "1uis3mz": "1uis3mz",      # Genesis
    "1uox3hr": "1uox3hr",      # Shekach
    "1uy2bd5": "1uy2bd5",      # Dragon of the east
    "1vywkf4": "1vywkf4",      # 63tt1n6 c10s3r
}


def arctic_posts(ids: list[str]) -> dict:
    """Fetch posts by id via Arctic Shift."""
    out = {}
    for i in range(0, len(ids), 25):
        chunk = ids[i:i + 25]
        u = ("https://arctic-shift.photon-reddit.com/api/posts/ids?ids="
             + ",".join("t3_" + x for x in chunk))
        req = urllib.request.Request(u, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = json.load(r)
        for p in data.get("data", []):
            out[p.get("id")] = p
    return out


def story_item(post: dict) -> dict:
    """Build a submitted-story queue item from an Arctic Shift post."""
    selftext = post.get("selftext", "") or ""
    title = (post.get("title", "") or "").strip()
    permalink = post.get("permalink", "") or ""
    url = "https://www.reddit.com" + permalink if permalink.startswith("/") else permalink
    words = len(selftext.split())
    return {
        "author": post.get("author", ""),
        "title": title,
        "url": url,
        "words": words,
        "body": selftext,
        "video_type": None,          # plain submitted story
        "source": "reddit_submission",
        "tier": "h4v30n1y311_linked",
    }


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--plan", action="store_true",
                    help="dry run: show the stories that would be added")
    ap.add_argument("--apply", action="store_true",
                    help="add to the queue and repack")
    a = ap.parse_args()
    if not (a.plan or a.apply):
        ap.error("pass --plan or --apply")

    posts = arctic_posts(list(SHORTLINK_MAP.values()))
    print(f"fetched {len(posts)} story posts via Arctic Shift")

    items = []
    seen_urls = set()
    # Preserve the hub ordering: wendigoon, god of hunger, one-off,
    # challenge, miner, glass god, over the edge.
    order = (
        ["oO3snUW8ud", "49kQIlp4TG", "quVoaMLNWg"]
        + ["M6Fq4kcpGj", "kOIHc5TSak", "ofNz1lzZx6", "chZS0ca2vO",
           "Wa1Du5zBR7", "fZdNakP8lB", "SIWQ0stMAR", "wrbawEV5UZ",
           "GW73Yinpo7", "Oer7GSKHXU", "0W2PCTUBR3", "QmcIwgtKtj",
           "SGXEDqlI0Z", "ZHc2N2sUxm", "ws6CEwhdQB"]
        + ["cyjMjVGffX", "Q4GF6rB6CL", "UClIFRMvQR", "mjByPqwT36",
           "ZKQcK2PJL9", "CgsiQnuG5Z"]
        + ["F91nXw1d0K", "6HGMaPcL1Y", "FUAqrYdrxR"]
        + ["1wisub7", "1wjpdjm"]
        + ["1w0qgdj"]
        + ["1uis3mz", "1uox3hr", "1uy2bd5", "1vywkf4"]
    )
    for sl in order:
        pid = SHORTLINK_MAP[sl]
        post = posts.get(pid)
        if not post:
            print(f"  [SKIP] {sl} -> {pid}: not in archive")
            continue
        item = story_item(post)
        if item["url"] in seen_urls:
            continue
        seen_urls.add(item["url"])
        items.append(item)

    print(f"\nstaged {len(items)} linked stories (H4V30N1YH311):")
    for it in items:
        print(f"  {it['words']:>6}w  {it['title'][:55]}")

    if a.plan:
        return 0

    # Add via do_repack's add_story_items path (routes through the
    # round-robin packer + alternation gate). These are plain
    # submitted stories, so they pass the Reddit author-proof and
    # content gates normally.
    QA.do_repack(apply=True, add_story_items=items, quiet=False)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
