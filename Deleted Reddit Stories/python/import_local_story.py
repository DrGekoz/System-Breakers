"""Import a local story file as a Deleted Reddit Stories source.

Custom episodes (no Reddit URL to scrape) still have to enter the pipeline
through the same door as a scraped post, so this writes a Reddit-shaped source
JSON into ``reddit_raw/`` that ``convert_reddit_sources`` then consumes
unchanged. Author, display subreddit and title come from the episode brief.

Usage:
  python import_local_story.py --episode episodes/episode_014 \
      --text-file "C:/Users/josep/Downloads/<file>.txt" \
      --title "The Children I Murdered as a Teenager Have Come Back for Their Revenge" \
      --author sammie_eve69 --subreddit TalesFromTheCreeps
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]


def build_source(text: str, title: str, author: str, subreddit: str, index: int,
                original_drgekoz: bool = False) -> dict:
    """Wrap plain story text in the expected post shape with explicit provenance."""
    now = int(time.time())
    post_id = f"local{index:02d}"
    provenance = "original-drgekoz" if original_drgekoz else "local_file"
    return [{
        "kind": "t3",
        "data": {
            "children": [{
                "kind": "t3",
                "data": {
                    "_meta": {"retrieved_on": now, "source": provenance,
                              "provenance": provenance,
                              "original_work": bool(original_drgekoz)},
                    "author": author,
                    "created": now,
                    "created_utc": now,
                    "id": post_id,
                    "is_self": True,
                    "num_comments": 0,
                    "over_18": False,
                    "permalink": f"/r/{subreddit}/comments/{post_id}/",
                    "score": 0,
                    "selftext": text,
                    "subreddit": subreddit,
                    "subreddit_name_prefixed": f"r/{subreddit}",
                    "title": title,
                    "ups": 0,
                    "upvote_ratio": 1.0,
                    "url": f"https://www.reddit.com/r/{subreddit}/comments/{post_id}/",
                },
            }],
        },
    }, {
        # Reddit returns [post listing, comments listing] and convert_reddit_sources
        # reads data[1] for the comment tree. A custom story has no comments, so
        # ship an empty listing rather than a single-element file.
        "kind": "Listing",
        "data": {"after": None, "dist": 0, "children": [], "before": None},
    }]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True, type=Path)
    ap.add_argument("--text-file", required=True, type=Path)
    ap.add_argument("--title", required=True)
    ap.add_argument("--author", required=True)
    ap.add_argument("--subreddit", required=True, help="display subreddit, no r/ prefix")
    ap.add_argument("--index", type=int, default=1)
    ap.add_argument("--original-drgekoz", action="store_true",
                    help="mark the synthetic r/nosleep display item as original Split Node fiction")
    args = ap.parse_args()

    if args.original_drgekoz and args.subreddit.casefold().removeprefix("r/") != "nosleep":
        raise SystemExit("--original-drgekoz synthetic sources must display r/nosleep")
    ep = args.episode if args.episode.is_absolute() else (ROOT / args.episode)
    text_path = args.text_file
    if not text_path.exists():
        raise SystemExit(f"source text not found: {text_path}")
    text = text_path.read_text(encoding="utf-8", errors="replace").strip()
    if len(text.split()) < 500:
        raise SystemExit(f"source text looks too short ({len(text.split())} words): {text_path}")

    raw = ep / "reddit_raw"
    raw.mkdir(parents=True, exist_ok=True)
    out = raw / f"source_{args.index:02d}.json"
    out.write_text(
        json.dumps(build_source(text, args.title, args.author, args.subreddit, args.index,
                                original_drgekoz=args.original_drgekoz), ensure_ascii=False),
        encoding="utf-8",
    )
    print(json.dumps({
        "wrote": str(out),
        "title": args.title,
        "author": args.author,
        "subreddit": args.subreddit,
        "words": len(text.split()),
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
