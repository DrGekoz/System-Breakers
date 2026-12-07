#!/usr/bin/env python
"""Scan a Reddit user's comment history and classify every story submission
as: DELIVERED (author already got a YouTube link), SHIPPED-NOT-NOTIFIED
(story is in a published episode but the author never got the link),
QUEUED (already in the episode queue), or NEW (not shipped, not queued).

Used by the deleted-reddit-stories pipeline to find story submitters who
still need their narration link, and to discover new stories for the queue.

Method (see the reddit-data-retrieval skill for the traps):
  * Reddit itself 403s non-browser clients, so all data comes from the
    Arctic Shift archive API (arctic-shift.photon-reddit.com).
  * comments/search has no `sort` param and rate-limits (422 "Timeout.
    Maybe slow down a bit") - retry with backoff and paginate with
    `after=<max created_utc + 1>`.
  * Share links (/r/<sub>/s/<id>) are resolved by following the redirect
    with a full browser User-Agent; the post id sits in the final URL.
  * The comment tree endpoint (/api/comments/tree?link_id=t3_<id>) gives
    parent chains, so each of the channel owner's delivery replies can be
    attributed to the submitter it answers.

Classification:
  DELIVERED            owner replied to the submitter with a YouTube link
  SHIPPED-NOT-NOTIFIED story post id appears in an episode story_*.json
                       (i.e. uploaded) but no delivery reply exists
  QUEUED               post id appears in cache/Episode Queue.txt
  NEW                  none of the above -> queue candidate

Outputs a JSON report and prints a human-readable summary.

Usage:
    python scan_reddit_author.py <username> [--project <path>]
                                   [--out <report.json>] [--json]
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://arctic-shift.photon-reddit.com/api"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")

# Channel owner's Reddit username - the account that replies with YouTube links.
OWNER = "Ads_Doctor_Melbourne"


def http_json(url: str, retries: int = 5, delay: float = 4.0) -> dict | list | None:
    """GET JSON with browser UA and exponential backoff (422 = archive slow)."""
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:
            sys.stderr.write(f"  [retry {i+1}] {str(e)[:100]}\n")
            time.sleep(delay * (i + 1))
    return None


def search_comments(author: str) -> list[dict]:
    """All comments by an author, paginated forward via `after`."""
    out: list[dict] = []
    after = None
    while True:
        q = {"author": author, "limit": "100"}
        if after:
            q["after"] = str(after)
        url = f"{API}/comments/search?{urllib.parse.urlencode(q)}"
        d = http_json(url)
        data = (d or {}).get("data", []) if isinstance(d, dict) else (d or [])
        out.extend(data)
        if len(data) < 100:
            break
        after = max(c["created_utc"] for c in data) + 1
        time.sleep(3)
    return out


def comment_tree(link_id: str) -> list[dict]:
    d = http_json(f"{API}/comments/tree?link_id=t3_{link_id}&limit=25000")
    return (d or {}).get("data", []) if isinstance(d, dict) else (d or [])


def flatten(nodes: list) -> dict[str, dict]:
    """Walk a comment tree into {comment_id: node} with depth/parent kept."""
    flat: dict[str, dict] = {}

    def walk(node, depth=0):
        if not isinstance(node, dict):
            return
        d = node.get("data", node)
        if not isinstance(d, dict):
            return
        cid = d.get("id")
        if cid:
            d.setdefault("depth", depth)
            flat[cid] = d
        reps = d.get("replies")
        if isinstance(reps, dict):
            data = reps.get("data", {})
            children = data.get("children", []) if isinstance(data, dict) else []
            if isinstance(children, list):
                for ch in children:
                    walk(ch, depth + 1)

    for n in nodes:
        walk(n)
    return flat


def resolve_share(url: str) -> str | None:
    """Follow a reddit.com/.../s/<share-id> redirect to the real post id."""
    try:
        out = subprocess.run(
            ["curl", "-sS", "-L", "-A", UA, "-H", "Accept: text/html",
             "--max-time", "30", "-o", "/dev/null", "-w", "%{url_effective}", url],
            capture_output=True, text=True, timeout=45).stdout
        m = re.search(r"/comments/([a-z0-9]+)/", out)
        return m.group(1) if m else None
    except Exception:
        return None


def extract_urls(text: str) -> list[str]:
    urls = re.findall(r"https?://[^\s)\]]+", text or "")
    # strip markdown link syntax wrapping
    return [u.rstrip(".,;:!") for u in urls]


def youtube_id(text: str) -> str | None:
    m = re.search(r"(?:youtu\.be/|youtube\.com/(?:watch\?v=|shorts/))([A-Za-z0-9_-]{6,})", text or "")
    return m.group(1) if m else None


def shipped_ids(project: Path) -> dict[str, dict]:
    """{post_id: first episode record} from every episode's story_*.json."""
    shipped: dict[str, dict] = {}
    for d in sorted(glob.glob(str(project / "episodes" / "episode_*"))):
        ep = os.path.basename(d)
        # episode's YouTube video id (from the upload receipt)
        vid = None
        up = os.path.join(d, "youtube_upload_result.json")
        if os.path.exists(up):
            try:
                vid = json.load(open(up, encoding="utf-8")).get("video_id")
            except Exception:
                pass
        for f in glob.glob(os.path.join(d, "story_*.json")):
            try:
                data = json.load(open(f, encoding="utf-8"))
            except Exception:
                continue
            pid = data.get("post_id") or data.get("source_post_id")
            if pid:
                shipped.setdefault(pid, {"episode": ep, "title": data.get("title"),
                                         "author": data.get("author"),
                                         "url": data.get("source_url"),
                                         "video_id": vid})
    return shipped


def _norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (t or "").lower())


def shipped_lookup(shipped: dict, post_id: str,
                   author: str | None = None,
                   title: str | None = None) -> tuple[str | None, dict | None]:
    """Exact post-id match first. The archive keeps cross-post
    duplicates (same story, different id, empty selftext), so
    fall back to author + normalized-title matching."""
    if post_id in shipped:
        return post_id, shipped[post_id]
    if author and title:
        nt = _norm_title(title)
        for pid, rec in shipped.items():
            if rec.get("author") == author and _norm_title(rec.get("title")) == nt:
                return pid, rec
    return None, None


def queue_ids(project: Path) -> set[str]:
    text = (project / "cache" / "Episode Queue.txt").read_text(encoding="utf-8")
    return set(re.findall(r"reddit\.com/r/[\w]+/comments/([a-z0-9]+)/", text))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("username", help="Reddit username to scan")
    ap.add_argument("--project", default=r"F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories")
    ap.add_argument("--out", help="write JSON report to this path")
    ap.add_argument("--json", action="store_true", help="print JSON only")
    args = ap.parse_args()

    project = Path(args.project)

    # 1. owner's comment history -> delivery replies + megathreads
    owner_comments = search_comments(OWNER)

    # 2. target user's comment history -> their story submissions
    user_comments = search_comments(args.username)

    # 3. flatten the threads the TARGET user touched - that is
    #    where their submissions and the owner's replies to them
    #    live. Owner-only megathreads need no tree.
    user_thread_ids = sorted({c["link_id"].replace("t3_", "")
                                for c in user_comments})
    flats: dict[str, dict[str, dict]] = {}
    for tid in user_thread_ids:
        flats[tid] = flatten(comment_tree(tid))
        time.sleep(2)

    # 4. delivery replies: owner comments containing a YouTube link
    deliveries = []          # one row per delivery reply
    delivered_parents = {}   # submission comment id -> [video ids]
    for c in owner_comments:
        vid = youtube_id(c.get("body"))
        if not vid:
            continue
        parent = c.get("parent_id") or ""
        deliveries.append({
            "comment_id": c["id"],
            "thread": c["link_id"].replace("t3_", ""),
            "subreddit": c.get("subreddit"),
            "video_id": vid,
            "video_url": f"https://youtu.be/{vid}",
            "parent_id": parent,
            "comment_permalink": f"https://www.reddit.com{c.get('permalink', '')}",
            "body": (c.get("body") or "")[:300],
            "created_utc": c.get("created_utc"),
        })
        if parent.startswith("t1_"):
            delivered_parents.setdefault(parent[3:], []).append(vid)

    # 5. submissions = target user's comments carrying reddit links.
    #    Submissions are the submitter's own comments (top-level on
    #    the owner's megathread or replies inside it), so filter on
    #    link content, never on parent type.
    submissions = []
    for c in user_comments:
        urls = extract_urls(c.get("body"))
        reddit_urls = [u for u in urls if "reddit.com" in u]
        if not reddit_urls:
            continue
        parent = c.get("parent_id") or ""
        flat = flats.get(c["link_id"].replace("t3_", ""), {})
        parent_author = None
        if parent.startswith("t1_"):
            pc = flat.get(parent.replace("t1_", ""))
            parent_author = (pc or {}).get("author")
        post_ids = []
        for u in reddit_urls:
            m = re.search(r"/comments/([a-z0-9]+)/", u)
            if m:
                post_ids.append(m.group(1))
            elif "/s/" in u:
                pid = resolve_share(u)
                if pid:
                    post_ids.append(pid)
                time.sleep(1)
        submissions.append({
            "comment_id": c["id"],
            "submitter": c.get("author"),
            "thread": c["link_id"].replace("t3_", ""),
            "subreddit": c.get("subreddit"),
            "submission_permalink": f"https://www.reddit.com{c.get('permalink', '')}",
            "post_ids": post_ids,
            "delivered": c["id"] in delivered_parents,
            "video_ids": delivered_parents.get(c["id"], []),
            "parent_author": parent_author,
        })

    # 6. classify each submission's post ids
    shipped = shipped_ids(project)
    queued = queue_ids(project)

    for s in submissions:
        # the archive's cross-post duplicate ids mean the id in a
        # share link may not be the id in story_*.json - match on
        # author + title as fallback, so fetch the post metadata
        post_meta = {}
        for pid in s["post_ids"]:
            post_meta[pid] = None
        # classify
        best = None
        for pid in s["post_ids"]:
            if pid in queued and not best:
                best = ("QUEUED", None)
            matched_pid, rec = shipped_lookup(shipped, pid)
            if rec:
                best = ("DELIVERED" if s["delivered"] else "SHIPPED-NOT-NOTIFIED", rec)
                break
        if best:
            s["status"] = best[0]
            if best[1]:
                s["episode"] = best[1]["episode"]
                s["shipped_title"] = best[1]["title"]
                s["shipped_url"] = best[1]["url"]
                s["shipped_video_id"] = best[1].get("video_id")
                s["shipped_video_url"] = (f"https://youtu.be/{best[1]['video_id']}"
                                           if best[1].get("video_id") else None)
        else:
            s["status"] = "NEW"

    report = {
        "scanned_user": args.username,
        "owner": OWNER,
        "owner_comments": len(owner_comments),
        "user_comments": len(user_comments),
        "deliveries": deliveries,
        "submissions": submissions,
        "shipped_episodes": {pid: r["episode"] for pid, r in shipped.items()},
    }

    if args.out:
        Path(args.out).write_text(json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8")

    if args.json:
        print(json.dumps(report, indent=1, ensure_ascii=False))
        return 0

    # human summary
    print(f"== {OWNER} comment history: {len(owner_comments)} comments ==")
    print(f"== {args.username} comment history: {len(user_comments)} comments ==")
    print(f"== {len(deliveries)} delivery replies (YouTube links sent) ==")
    print()
    print("STORY SUBMISSIONS:")
    for s in submissions:
        vids = ",".join(s["video_ids"]) if s["video_ids"] else "-"
        print(f"  [{s['status']:22s}] {s['submitter']} thread {s['thread']} "
              f"posts={s['post_ids']} video={vids}")
        print(f"      reply-to-comment: {s['submission_permalink']}")
        if s.get("shipped_video_url"):
            print(f"      YouTube: {s['shipped_video_url']} ({s.get('episode')})")
        elif s.get("shipped_url"):
            print(f"      shipped: {s['shipped_url']} ({s.get('episode')})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
