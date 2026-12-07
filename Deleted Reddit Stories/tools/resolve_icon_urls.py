#!/usr/bin/env python
"""Resolve a subreddit icon url from the canonical scraper for a sub whose name search
returns nothing (or whose stored url has gone stale).

Strategy, all inside Arctic Shift:
  1. `subreddits/search?subreddit=<name>` - the normal route.
  2. `subreddits/ids?ids=<t5 id>` - the id comes from the subreddit_id recorded on the
     episode's own archived post payload (`episodes/episode_NNN/reddit_raw/source_NN.json`),
     so a name the search index misses is still resolvable.
Then it tests each candidate icon url with a HEAD/GET so a stale signed url is caught here
rather than becoming a silent missing icon later.

    python resolve_icon_urls.py creepcast TheThorneRepository DreadNet GNF_Horror
"""
from __future__ import annotations

import html
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) DeletedRedditStories/1.0"
API = "https://arctic-shift.photon-reddit.com/api"


def curl(url: str, timeout: int = 40) -> bytes:
    return subprocess.check_output(
        ["curl", "-sS", "--fail", "-L", "--max-time", str(timeout), "-A", UA, url])


def get_json(url: str, tries: int = 4) -> dict:
    """The archive rate-limits with HTTP 422 'Timeout. Maybe slow down a bit'."""
    last = ""
    for attempt in range(tries):
        try:
            return json.loads(curl(url))
        except subprocess.CalledProcessError as exc:
            last = f"rc={exc.returncode}"
            time.sleep(2.0 * (attempt + 1))
    raise RuntimeError(f"{url}: {last}")


def t5_from_episodes(sub: str) -> str | None:
    for f in sorted(ROOT.glob("episodes/episode_*/reddit_raw/source_*.json")):
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            p = d[0]["data"]["children"][0]["data"]
        except Exception:
            continue
        if str(p.get("subreddit", "")).lower() == sub.lower():
            return p.get("subreddit_id")
    return None


def urls_from_row(row: dict) -> list[str]:
    out = []
    for key in ("community_icon", "icon_img", "banner_img", "primary_color"):
        val = row.get(key)
        if val and key != "primary_color":
            out.append(html.unescape(str(val)))
    return out


def probe(url: str) -> tuple[bool, int]:
    try:
        r = subprocess.run(["curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}",
                            "-L", "--max-time", "30", "-A", UA, url],
                           capture_output=True, text=True, check=False)
        code = int((r.stdout or "0").strip() or 0)
        return 200 <= code < 300, code
    except Exception:
        return False, 0


def main(subs: list[str]) -> int:
    for sub in subs:
        print(f"=== {sub}")
        rows: list[dict] = []
        try:
            j = get_json(f"{API}/subreddits/search?subreddit={sub}&limit=100")
            rows = j.get("data") or []
            print(f"  search rows: {len(rows)}")
        except Exception as exc:
            print(f"  search failed: {exc}")
        if not rows:
            t5 = t5_from_episodes(sub)
            print(f"  subreddit_id from episode payloads: {t5}")
            if t5:
                try:
                    j = get_json(f"{API}/subreddits/ids?ids={t5}")
                    rows = j.get("data") or []
                    print(f"  ids rows: {len(rows)}")
                except Exception as exc:
                    print(f"  ids failed: {exc}")
        for row in rows[:2]:
            print(f"  row display_name={row.get('display_name')} "
                  f"subscribers={row.get('subscribers')}")
            for u in urls_from_row(row):
                ok, code = probe(u)
                print(f"    {'LIVE' if ok else 'DEAD'} [{code}] {u[:120]}")
        time.sleep(1.5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:] or ["creepcast"]))
