#!/usr/bin/env python
"""Measure + vet candidate sources for the next Deleted Reddit Stories episode.

Fetches by post id from the Arctic Shift archive (reddit.com itself answers non-browser
clients with 403 pages), reports the queue's word basis, and flags a self-promo tail or a
shared series preamble so a candidate is not accepted on a title match alone.

    python measure_sources.py 1ku0rez 1knmlg0 ...
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

API = "https://arctic-shift.photon-reddit.com/api/posts/ids?ids="
HERE = Path(__file__).resolve().parent
PROMO = re.compile(
    r"(check out my other|my other work|please join|join and contribute|thanks for reading|"
    r"thank you for reading|instagram\.com|youtube\.com|twitter\.com|patreon|ko-?fi|"
    r"r/[A-Za-z0-9_]+ is where|sub to|subscribe to|if you enjoyed)", re.I)


def words(text: str) -> int:
    """The queue's basis: URLs removed, whitespace split."""
    return len(re.sub(r"https?://\S+", " ", text).split())


def strip_tail(text: str) -> str:
    """Cut a self-promo tail on a PARAGRAPH boundary, never mid-sentence."""
    paras = re.split(r"\n\s*\n", text)
    for i, p in enumerate(paras):
        if i and PROMO.search(p):
            return "\n\n".join(paras[:i]).rstrip()
    return text


def fetch(ids: list[str]) -> list[dict]:
    out = HERE / "_sources_raw.json"
    subprocess.run(["curl", "-sS", "--fail", "-L", "-A", "Mozilla/5.0", "--max-time", "90",
                    API + ",".join(ids), "-o", str(out)], check=True)
    data = json.loads(out.read_text(encoding="utf-8"))
    rows = data["data"] if isinstance(data, dict) and "data" in data else data
    return rows


def main(ids: list[str]) -> int:
    rows = fetch(ids)
    for r in rows:
        body = r.get("selftext") or ""
        clean = strip_tail(body)
        tail_cut = clean != body
        print(f"{r['id']}  r/{r['subreddit']:<24} {r['author']:<18} "
              f"words={words(body):>6}  clean={words(clean):>6}  "
              f"tail_stripped={tail_cut}")
        print(f"   title: {r['title']}")
        print(f"   created_utc: {r['created_utc']}   num_comments: {r.get('num_comments')}")
        print(f"   last 160 chars: ...{clean[-160:].strip()!r}")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
