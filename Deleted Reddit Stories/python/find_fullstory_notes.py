#!/usr/bin/env python
"""Find queued stories whose comments carry a note pointing at the full text.

Signals: "Read full story here: <url>", "Based on my horror fiction of the same name: <url>",
"read the rest", "continues here", "part 2 ...", plus any comment containing a post URL.
The queued body and the linked post are compared so the queue rebuild can decide whether the
queued item is a teaser of the linked story.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent          # <project>/python
ROOT = HERE.parent                              # <project>
SCAN = ROOT / "cache" / "comment_fullstory_scan"
sys.path.insert(0, str(HERE))
import episode_queue  # noqa: E402

NOTE = re.compile(
    r"(read (?:the )?(?:full|whole|entire|complete)\s+(?:story|version|thing)"
    r"|full story (?:here|link|below|at|on|in|is)"
    r"|read (?:the )?rest"
    r"|continu(?:es|ing|ation) (?:here|at|on|below)"
    r"|based on my"
    r"|(?:part|chapter) (?:2|two|ii|3|three) (?:here|below|link|in)"
    r"|originally posted"
    r"|full (?:story|text|version))", re.I)
URL = re.compile(r"https?://[^\s\)\]\"'<>]+")


def walk(nodes, depth=0):
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        d = node.get("data", node)
        if d.get("body"):
            yield depth, d
        reps = d.get("replies")
        if isinstance(reps, dict):
            reps = reps.get("data", {}).get("children", [])
        yield from walk(reps, depth + 1)


def main() -> int:
    queue = episode_queue.load()
    targets = {}
    for ep in sorted(queue):
        if ep < 16:
            continue
        for idx, it in enumerate(queue[ep], 1):
            m = re.search(r"/comments/([a-z0-9]+)", it.get("url") or "")
            if m:
                targets[m.group(1)] = (ep, idx, it)

    rows, comments_total, posts_with_comments = [], 0, 0
    for pid, (ep, idx, it) in sorted(targets.items()):
        p = SCAN / "raw" / f"{pid}.json"
        if not p.exists():
            continue
        d = json.loads(p.read_text(encoding="utf-8"))
        post = d.get("post") or {}
        n = 0
        for depth, c in walk(d.get("comments")):
            body = (c.get("body") or "").strip()
            if not body or body in ("[deleted]", "[removed]"):
                continue
            n += 1
            comments_total += 1
            note = bool(NOTE.search(body))
            urls = [u.rstrip(".,;") for u in URL.findall(body)]
            if not note and not urls:
                continue
            rows.append({
                "episode": ep, "index": idx, "id": pid,
                "queued_author": it.get("author"), "queued_title": it.get("title"),
                "queued_words": it.get("words"), "post_author": post.get("author"),
                "post_words": len((post.get("selftext") or "").split()),
                "comment_author": c.get("author"), "note": note,
                "body": body[:600], "links": urls,
            })
        if n:
            posts_with_comments += 1

    (SCAN / "notes.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"queued posts scanned: {len(targets)} | posts with comments: {posts_with_comments} "
          f"| comments read: {comments_total} | notes/links: {len(rows)}\n")
    for r in rows:
        print(f"EP{r['episode']} #{r['index']} [{r['id']}] {r['queued_author']} - {r['queued_title'][:70]}")
        print(f"    queued {r['queued_words']} words | scraped body {r['post_words']} words | note={r['note']}")
        print(f"    [{r['comment_author']}] {r['body'][:240]}")
        for u in r["links"]:
            print(f"      -> {u}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
