#!/usr/bin/env python
"""Scan Reddit comments on queued stories for author "read the full story here" notes.

A story posted as a teaser (or a truncated cross-post) usually carries a comment from
the author pointing at the complete text, e.g.::

    Read full story here: https://www.reddit.com/r/Odd_directions/comments/1hoov7s/the_skibidi_man/

Those stories must not be narrated from the teaser body: the queue has to carry the
full version instead. This tool does the detection pass and writes one JSON record per
queued story so the queue rebuild can act on it.

    python python/scan_comment_fullstory.py --from 16 --to 37
    python python/scan_comment_fullstory.py --from 16 --to 21 --no-fetch   # cached only
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent))

import episode_queue  # noqa: E402

CACHE = ROOT / "cache" / "comment_fullstory_scan"
RAW = CACHE / "raw"
OUT = CACHE / "scan.json"

# Phrases that mean "the posted text is not the whole story".
PATTERNS = [
    r"read\s+(?:the\s+)?full\s+story",
    r"read\s+(?:the\s+)?full\s+(?:version|thing|part|tale)",
    r"read\s+(?:the\s+)?(?:whole|entire|complete)\s+story",
    r"full\s+story\s+(?:here|link|below|at|on|in)",
    r"(?:the\s+)?full\s+story\s+is\s+(?:here|below|at|linked)",
    r"read\s+(?:the\s+)?(?:rest|remainder)\s+(?:here|of)",
    r"continue\s+reading\s+(?:here|at|on)",
    r"read\s+(?:it\s+)?(?:here|more\s+here)",
    r"part\s+(?:two|2|ii)\s+(?:here|below|link)",
    r"rest\s+of\s+the\s+story\s+(?:here|below|in)",
    r"full\s+(?:story|text)\s*(?:->|:|\()",
    r"story\s+continues\s+(?:here|at|below)",
]
PAT = re.compile("|".join(PATTERNS), re.I)
URL_RE = re.compile(r"https?://[^\s\)\]\"'<>]+")


def _curl_json(url: str, attempts: int = 3, timeout: int = 60) -> str:
    last = ""
    for attempt in range(1, attempts + 1):
        r = subprocess.run(["curl", "-sS", "--fail", "-L", "--max-time", str(timeout),
                            "-A", "Mozilla/5.0", url],
                           capture_output=True, text=True, timeout=timeout + 30)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout
        last = (r.stderr or "").strip()[-200:]
        if attempt < attempts:
            time.sleep(min(20, 4 * attempt))
    raise RuntimeError(f"curl failed: {last}")


def fetch_post_comments(pid: str) -> dict:
    """Fetch post + full comment tree from Arctic Shift, cached on disk."""
    RAW.mkdir(parents=True, exist_ok=True)
    out = RAW / f"{pid}.json"
    if out.exists() and out.stat().st_size > 100:
        try:
            return json.loads(out.read_text(encoding="utf-8"))
        except Exception:
            pass
    post = json.loads(_curl_json(
        f"https://arctic-shift.photon-reddit.com/api/posts/ids?ids={pid}")).get("data", [])
    comments = json.loads(_curl_json(
        f"https://arctic-shift.photon-reddit.com/api/comments/tree?link_id=t3_{pid}&limit=25000"))
    payload = {"post": post[0] if post else None,
               "comments": comments.get("data", []) if isinstance(comments, dict) else []}
    out.write_text(json.dumps(payload), encoding="utf-8")
    return payload


def walk_comments(nodes, depth=0):
    for node in nodes or []:
        if not isinstance(node, dict):
            continue
        if node.get("kind") == "more":
            continue
        d = node.get("data", node)
        if d.get("body"):
            yield depth, d
        if d.get("replies"):
            reps = d["replies"]
            if isinstance(reps, dict):
                reps = reps.get("data", {}).get("children", [])
            yield from walk_comments(reps, depth + 1)


def scan_item(item: dict) -> dict:
    url = item.get("url") or ""
    m = re.search(r"/comments/([a-z0-9]+)", url, re.I)
    rec = {"author": item.get("author"), "title": item.get("title"), "url": url,
           "words": item.get("words", 0), "id": m.group(1) if m else "",
           "hit": False, "matches": [], "links": []}
    if not rec["id"]:
        return rec
    try:
        payload = fetch_post_comments(rec["id"])
    except Exception as exc:  # noqa: BLE001
        rec["error"] = f"{type(exc).__name__}: {exc}"[:200]
        return rec
    post = payload.get("post") or {}
    rec["num_comments"] = post.get("num_comments")
    rec["post_body_chars"] = len(post.get("selftext") or "")
    for depth, d in walk_comments(payload.get("comments")):
        body = (d.get("body") or "").strip()
        if not body:
            continue
        if PAT.search(body):
            links = URL_RE.findall(body)
            links = [u.rstrip(".,;") for u in links]
            rec["matches"].append({"author": d.get("author"), "depth": depth,
                                   "body": body[:400], "links": links})
            rec["links"].extend(links)
    rec["hit"] = bool(rec["matches"])
    if rec["hit"]:
        rec["links"] = sorted(set(rec["links"]))
    return rec


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="start", type=int, default=16)
    ap.add_argument("--to", dest="end", type=int, default=99)
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--no-fetch", action="store_true", help="only score cached raw payloads")
    args = ap.parse_args()

    queue = episode_queue.load()
    jobs = []
    for ep in sorted(queue):
        if ep < args.start or ep > args.end:
            continue
        for idx, item in enumerate(queue[ep], 1):
            if not item.get("url"):
                continue
            jobs.append((ep, idx, item))

    def run(job):
        ep, idx, item = job
        rec = scan_item(item)
        rec["episode"] = ep
        rec["index"] = idx
        return rec

    records = []
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        for rec in pool.map(run, jobs):
            records.append(rec)
            flag = "HIT " if rec.get("hit") else ("ERR " if rec.get("error") else "ok  ")
            print(f"[{flag}] EP{rec['episode']} #{rec['index']} {rec['author']} - {rec['title'][:60]}", flush=True)

    CACHE.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(records, indent=1, ensure_ascii=False), encoding="utf-8")
    hits = [r for r in records if r.get("hit")]
    errs = [r for r in records if r.get("error")]
    print(f"\nscanned {len(records)} | hits {len(hits)} | errors {len(errs)}")
    for r in hits:
        print(f"  EP{r['episode']} #{r['index']} {r['author']} - {r['title'][:70]}")
        for mt in r["matches"]:
            print(f"      [{mt['author']}] {mt['body'][:150]}")
            for u in mt["links"]:
                print(f"        -> {u}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
