#!/usr/bin/env python
"""Daily Reddit story delivery sweep (Deleted Reddit Stories channel).

Two jobs, both against the Arctic Shift archive (never reddit.com,
which 403s non-browser clients):

  1. NOTIFY CHECK - for every story already uploaded to YouTube,
     find its author and check whether the channel owner ever
     replied with that video's link. Authors who never received
     the link are listed with:
        - the exact YouTube link to send
        - the megathread post URL where they submitted
        - the exact permalink of their submission comment
     so the owner can copy-paste a reply.

  2. QUEUE CHECK - scan the owner's story megathreads for story
     submissions that are NOT yet shipped and NOT in the episode
     queue, and add them through queue_admin. Cross-posts are checked
     by source ID, author/title, and high-confidence body fingerprints,
     so changed subreddit/author/title copies are rejected too.

Classification per submission:
  DELIVERED             owner replied with a video link (any video)
  SHIPPED-NOT-NOTIFIED  story shipped but no link reply exists
  QUEUED                story is in the episode queue
  NEW                   not shipped, not queued -> auto-queued
  BANNED                author banned from the channel (shortstory1)

Method notes (traps all encountered in production):
  * link_title in archive comment records is unreliable (often
    None) - megathreads are detected by fetching the POST
    metadata via /posts/ids and matching author + title.
  * delivery replies can be NESTED (owner replies to their own
    intermediate reply) - resolve the target by walking up the
    parent chain through owner comments until a non-owner
    comment. Direct-parent matching misses those.
  * the owner also delivers links as replies directly on the
    story POST (t3_ parent) - attribute those to the post author.
  * the archive keeps cross-post duplicates of the same story
    (different id, same author, near-identical title, often one
    with empty selftext) - match by author + normalized title
    prefix so a shipped story never re-queues.

Outputs cache/reddit_delivery_report.json and prints the Telegram
message to stdout (the cron job delivers it verbatim).

Usage:
    python daily_story_delivery.py            # scan + queue + report
    python daily_story_delivery.py --dry-run  # no queue writes
"""
from __future__ import annotations

import argparse
import glob
import html
import json
import video_types as VT
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

# Windows: cron captures stdout through a pipe; without UTF-8 mode the
# locale (cp1252) codec crashes on the smart quotes present in some
# Reddit titles. Force UTF-8 with replacement so the sweep never dies
# mid-message.
for _stream in (sys.stdout, sys.stderr):
    try:
        if (_stream.encoding or "").lower() not in ("utf-8", "utf8"):
            _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

PROJECT = Path(r"F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories")
OWNER = "Ads_Doctor_Melbourne"
# Joe's second Reddit profile (2026-10-14): its story-submission call
# posts are scanned exactly like the primary profile's. Replies that
# link a story are queued through the same submission path, and the
# profile's posts also count as owner posts for author-history proof.
OWNER_PROFILES = ["Ads_Doctor_Melbourne", "GekozMeleonz"]
# Joe's own usernames (primary + second profile). A comment by any of these
# is the owner speaking; used everywhere the scanner previously compared
# against OWNER alone.
OWNER_NAMES = {u.strip().casefold() for u in OWNER_PROFILES if u.strip()}


def is_owner_name(a) -> bool:
    return bool(a) and str(a).strip().casefold() in OWNER_NAMES
API = "https://arctic-shift.photon-reddit.com/api"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
BANNED_AUTHORS = {"shortstory1"}
# Joe's own subreddit: any story post here is a direct submission to the channel
# owner, so it is self-proving (no owner-post comment link required).
SPLITNODE_SUB = "SplitNode_Horror"
# Non-story posts in the owner subreddit (announcements, submission calls, meta)
# are never story candidates.
_META_POST_RE = re.compile(
    r"behind[- ]the[- ]scenes|welcome to|introduce yourself|read first|"
    r"submit your story|submissions? (?:are )?open|announcement|"
    r"house ?keeping|rules?\b|guidelines", re.I)
CACHE = PROJECT / "cache"
REPORT_PATH = CACHE / "reddit_delivery_report.json"
RESOLVED_CACHE = CACHE / "reddit_resolved_links.json"
MEGATHREAD_RE = re.compile(r"narrat|submit\s+your\s+story|get\s+featured|submit.*story",
                           re.I)
# Subreddits where the owner posts story-submission threads. Used together with
# MEGATHREAD_RE so his tech/AI posts never get scanned as submission threads.
STORY_SUBREDDITS = {
    "dreading", "creepcast_submissions", "hauntedrouter", "scarystories",
    "creepypastas", "bloodcurdlingtales", "libraryofshadows", "darktales",
    "talesfrommidnight", "dreadnet", "creepypasta", "thedarkgathering",
    "talesfromthecreeps", "stayawake", "odd_directions", "shortstories",
    "stories", "themidnightarchives", "nosleep", "letsnotmeet",
    "scaryghoststories", "thetruthishere", "paranormal", "creepyencounters",
    "nonsleep", "writewithai", "writingprompts",
}
YT_RE = re.compile(r"(?:youtu\.be/|youtube\.com/(?:watch\?v=|shorts/))"
                   r"([A-Za-z0-9_-]{6,})")


def log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}",
          file=sys.stderr, flush=True)


def http_json(url: str, retries: int = 4, delay: float = 4.0):
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:
            sys.stderr.write(f"  [retry {i+1}] {str(e)[:90]}\n")
            time.sleep(delay * (i + 1))
    return None


def norm(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", (t or "").lower())


def body_tokens(text: str) -> list[str]:
    text=html.unescape(re.sub(r"https?://\S+", " ", str(text or "")))
    text=re.sub(r"<[^>]+>|```.*?```|`[^`]*`", " ", text, flags=re.S)
    return re.findall(r"[a-z0-9]+",text.casefold())


def duplicate_body(a: str,b: str) -> bool:
    """High-confidence crosspost detection independent of ID, author, or title."""
    wa,wb=body_tokens(a),body_tokens(b)
    if len(wa)<100 or len(wb)<100:return False
    if wa==wb:return True
    if min(len(wa),len(wb))/max(len(wa),len(wb))<0.90:return False
    def grams(w):return set(zip(w,w[1:],w[2:],w[3:],w[4:]))
    ga,gb=grams(wa),grams(wb)
    return bool(ga and gb) and len(ga&gb)/len(ga|gb)>=0.90


_WORD_RE = re.compile(r"[a-z0-9']+")
_ROMAN = {"i": 1, "ii": 2, "iii": 3, "iv": 4, "v": 5, "vi": 6, "vii": 7,
          "viii": 8, "ix": 9, "x": 10, "xi": 11, "xii": 12, "xiii": 13,
          "xiv": 14, "xv": 15, "xvi": 16, "xvii": 17, "xviii": 18,
          "xix": 19, "xx": 20, "xxi": 21, "xxii": 22}
_PART_RE = re.compile(
    r"\b(?:part|pt|chapter|ch|episode|ep|book|vol)\s*\.?\s*(\d+|[ivxlcdm]+)\b",
    re.I)


def _part_nums(t: str) -> set:
    out = set()
    for m in _PART_RE.finditer(t or ""):
        tok = m.group(1).lower()
        out.add(_ROMAN.get(tok, int(tok) if tok.isdigit() else tok))
    return out


def _title_match(a: str, b: str) -> bool:
    """Fuzzy title match for archive cross-post duplicates and
    retitles ('[HR] I've been thinking...' vs 'Ive been thinking...',
    'Josie... still remember' vs '...can remember',
    'murdered AS a teenager' vs 'murdered WHEN I WAS a teenager').
    Prefix/containment on normalized titles plus a word-level
    Jaccard fallback (same author required by every caller).

    Guards: (1) containment needs a 75% length ratio so a short title
    sitting inside a long different title does NOT match ("Stop
    Scrolling" vs "I Think I Scrolled My Life Away; Stop Scrolling...",
    ratio 0.21); (2) explicit different part numbers block the match
    entirely ("...Part 2" vs "...Part 3", "Fangs of Dracula VII" vs
    "...XVIII") so series entries never dedupe against each other."""
    pa, pb = _part_nums(a), _part_nums(b)
    if pa and pb and pa != pb:
        return False
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return False
    short, long_ = (na, nb) if len(na) <= len(nb) else (nb, na)
    if len(short) >= 12 and short in long_ and len(short) / len(long_) >= 0.75:
        return True
    if na[:30] == nb[:30]:
        return True
    wa = set(_WORD_RE.findall((a or "").lower()))
    wb = set(_WORD_RE.findall((b or "").lower()))
    if len(wa) >= 4 and len(wb) >= 4:
        inter = wa & wb
        union = wa | wb
        if len(inter) >= 6 and len(inter) / len(union) >= 0.6:
            return True
    return False


def fetch_owner_comments() -> list[dict]:
    out, after = [], None
    while True:
        q = {"author": OWNER, "limit": "100"}
        if after:
            q["after"] = str(after)
        d = http_json(f"{API}/comments/search?{urllib.parse.urlencode(q)}")
        data = (d or {}).get("data", []) if isinstance(d, dict) else (d or [])
        out.extend(data)
        if len(data) < 100:
            break
        after = max(c["created_utc"] for c in data) + 1
        time.sleep(3)
    return out


def fetch_profile_comments(username: str) -> list[dict]:
    """Comment history for one profile (any owner profile), paginated."""
    out, after = [], None
    while True:
        q = {"author": username, "limit": "100"}
        if after:
            q["after"] = str(after)
        d = http_json(f"{API}/comments/search?{urllib.parse.urlencode(q)}")
        data = (d or {}).get("data", []) if isinstance(d, dict) else (d or [])
        out.extend(data)
        if len(data) < 100:
            break
        after = max(c["created_utc"] for c in data) + 1
        time.sleep(3)
    return out


def fetch_owner_posts(limit: int = 300) -> list[dict]:
    """Every post the OWNER has made, newest first, fetched fresh from the archive.

    Discovery used to come only from the owner's COMMENT history, so a submission
    thread the owner never replied inside was completely invisible to the scanner
    (proved 2026-10-09: four "[Guaranteed!] Submit your story = get featured"
    threads with real submissions were missed). The owner's own posts are the real
    index of submission threads - nothing else can find one that has no owner
    comment in it.
    """
    out: list[dict] = []
    seen: set[str] = set()
    before: int | None = None
    while len(out) < limit:
        q = {"author": OWNER, "limit": "100", "sort": "desc"}
        if before:
            q["before"] = str(before)
        try:
            d = http_json(f"{API}/posts/search?{urllib.parse.urlencode(q)}")
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"owner-post history fetch failed: {str(exc)[:120]}") from exc
        if d is None: raise RuntimeError("owner-post history fetch returned no response")
        data = d.get("data", []) if isinstance(d, dict) else d
        if not isinstance(data,list): raise RuntimeError("owner-post history response has invalid data shape")
        fresh = [p for p in data if p.get("id") not in seen]
        for p in fresh:
            seen.add(p["id"])
        out.extend(fresh)
        # Do NOT stop on `len(data) < limit`: the archive caps a page well below the
        # requested limit (50 for limit=100), so that test ended pagination after a
        # single page and silently hid every older post.
        if not fresh:
            break
        before = min(int(p.get("created_utc") or 0) for p in fresh) or None
        if not before:
            break
        time.sleep(2)
    if len(out)>=limit: raise RuntimeError(f"owner-post history hit safety cap ({limit}); completeness unknown")
    return out


def fetch_profile_posts(username: str, limit: int = 300) -> list[dict]:
    """Every post one owner-profile has made (same rules as fetch_owner_posts)."""
    out: list[dict] = []
    seen: set[str] = set()
    before: int | None = None
    while len(out) < limit:
        q = {"author": username, "limit": "100", "sort": "desc"}
        if before:
            q["before"] = str(before)
        try:
            d = http_json(f"{API}/posts/search?{urllib.parse.urlencode(q)}")
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"profile-post history fetch failed for u/{username}: {str(exc)[:120]}") from exc
        if d is None: raise RuntimeError(f"profile-post history fetch for u/{username} returned no response")
        data = d.get("data", []) if isinstance(d, dict) else d
        if not isinstance(data, list): raise RuntimeError(f"profile-post history for u/{username} has invalid data shape")
        fresh = [p for p in data if p.get("id") not in seen]
        for p in fresh:
            seen.add(p["id"])
        out.extend(fresh)
        if not fresh:
            break
        before = min(int(p.get("created_utc") or 0) for p in fresh) or None
        if not before:
            break
        time.sleep(2)
    if len(out) >= limit:
        raise RuntimeError(f"profile-post history for u/{username} hit safety cap ({limit}); completeness unknown")
    return out


def fetch_posts(ids: list[str]) -> dict[str, dict]:
    posts = {}
    ids = [i for i in dict.fromkeys(ids) if i]  # dedupe, keep order
    for i in range(0, len(ids), 100):
        chunk = ids[i:i + 100]
        d = http_json(f"{API}/posts/ids?ids={','.join(chunk)}")
        data = (d.get("data", d) if isinstance(d, dict) else d) or []
        for p in data:
            posts[p["id"]] = p
        time.sleep(1.5)
    return posts


def fetch_tree(tid: str) -> dict[str, dict]:
    d = http_json(f"{API}/comments/tree?link_id=t3_{tid}&limit=25000")
    if d is None: raise RuntimeError(f"archive returned no response for comment tree {tid}")
    nodes = d.get("data") if isinstance(d, dict) else d
    if not isinstance(nodes,list): raise RuntimeError(f"archive returned invalid comment tree for {tid}")
    flat: dict[str, dict] = {}

    def walk(node, parent=None):
        if not isinstance(node, dict):
            return
        dd = node.get("data", node)
        if not isinstance(dd, dict):
            return
        cid = dd.get("id")
        if cid:
            dd["_parent"] = parent
            flat[cid] = dd
        reps = dd.get("replies")
        if isinstance(reps, dict):
            for ch in ((reps.get("data", {}) or {}).get("children", []) or []):
                walk(ch, cid)

    for n in nodes:
        walk(n)
    if len(flat) >= 25000:
        raise RuntimeError(f"comment tree {tid} reached 25,000-row cap; completeness unknown")
    return flat


def resolve_share(url: str, cache: dict) -> str | None:
    if cache.get(url):
        return cache[url]
    try:
        out = subprocess.run(
            ["curl", "-sS", "-L", "-A", UA, "-H", "Accept: text/html",
             "--max-time", "30", "-o", "/dev/null", "-w", "%{url_effective}",
             url], capture_output=True, text=True, timeout=45).stdout
        m = re.search(r"/comments/([a-z0-9]+)/", out)
        pid = m.group(1) if m else None
    except Exception:
        pid = None
    # NEVER persist a failure. A transient curl error used to store None in the
    # on-disk cache, and `if url in cache` then returned that None on every later
    # run - permanently poisoning the link. That is why three valid /s/ submissions
    # kept resurfacing as unclassifiable REVIEW-UNKNOWN items (2026-10-09).
    if pid:
        cache[url] = pid
    else:
        cache.pop(url, None)
    time.sleep(1)
    return pid


def ancestors(cid: str, flat: dict) -> list[str]:
    out = []
    node = flat.get(cid)
    hops = 0
    while node and node.get("_parent") and hops < 60:
        pid = node["_parent"]
        out.append(pid)
        node = flat.get(pid)
        hops += 1
    return out


def _queue_post_ids() -> set[str]:
    """Every Reddit post id currently in the canonical queue."""
    sys.path.insert(0, str(PROJECT / "python"))
    import episode_queue
    out: set[str] = set()
    for items in episode_queue.load().values():
        for it in items:
            m = re.search(r"/comments/([^/]+)", str(it.get("url") or ""))
            if m:
                out.add(m.group(1))
    return out


def _episodes_containing(pids: list[str]) -> str:
    """'26, 27' - which episodes the given Reddit post ids landed in.

    Read back from the queue AFTER a repack rather than assumed: repack places a
    new submission wherever it fits best, so the episode number is an outcome, not
    an input.
    """
    sys.path.insert(0, str(PROJECT / "python"))
    import episode_queue
    want = {str(p) for p in pids}
    hits: list[int] = []
    for ep, items in sorted(episode_queue.load().items()):
        for it in items:
            m = re.search(r"/comments/([^/]+)", str(it.get("url") or ""))
            if m and m.group(1) in want:
                hits.append(ep)
                break
    return ", ".join(str(e) for e in hits) or "not found"


def _already_published(item: dict) -> bool:
    """True when the COMPLETED-STORIES ledger says this story has been made.

    `find_shipped` only knows about local episode folders, so it cannot see an
    episode published before the current folder convention, nor a repost of the
    same story under a different subreddit/link. See published_stories.py.
    """
    try:
        sys.path.insert(0, str(PROJECT / "python"))
        import published_stories as PS
        return PS.is_completed(item)
    except Exception:  # noqa: BLE001 - never let the ledger break the sweep
        return False


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dry-run", action="store_true",
                    help="do not write to the episode queue")
    ap.add_argument("--thread", action="append", default=[],
                    help="explicit megathread URL or post id to scan (repeatable); "
                         "bypasses the owner-comment and title heuristics")
    args = ap.parse_args()

    resolved_cache = {}
    if RESOLVED_CACHE.exists():
        try:
            resolved_cache = json.loads(RESOLVED_CACHE.read_text(encoding="utf-8"))
        except Exception:
            resolved_cache = {}

    degraded = False

    # ------------------------------------------------------------------
    # 1. owner comments -> threads -> post metadata -> megathreads
    #    (comment history from EVERY owner profile, so a video-link
    #    delivery made from the second profile counts too)
    # ------------------------------------------------------------------
    log("fetching owner comment history")
    owner_comments = fetch_owner_comments()
    for _uname in [u for u in OWNER_PROFILES if u.casefold() != OWNER.casefold()]:
        try:
            _more = fetch_profile_comments(_uname)
            _ids = {c.get("id") for c in owner_comments}
            owner_comments.extend(c for c in _more if c.get("id") not in _ids)
            log(f"owner profile {_uname}: {len(_more)} comment(s)")
        except Exception as exc:  # noqa: BLE001
            log(f"comment history for u/{_uname} failed: {str(exc)[:120]}")
    OC_CACHE = CACHE / "reddit_owner_comments.json"
    if len(owner_comments) < 10:
        if OC_CACHE.exists():
            try:
                cached_oc = json.loads(OC_CACHE.read_text(encoding="utf-8"))
            except Exception:
                cached_oc = []
            if len(cached_oc) >= 10:
                log(f"archive fetch failed; using cached owner comments ({len(cached_oc)})")
                owner_comments = cached_oc
                degraded = True
    if len(owner_comments) < 10:
        log("ABORT: archive API unavailable and no usable cache")
        return 2
    OC_CACHE.write_text(json.dumps(owner_comments, ensure_ascii=False),
                        encoding="utf-8")
    log(f"owner: {len(owner_comments)} comments")

    thread_ids = sorted({c["link_id"].replace("t3_", "")
                         for c in owner_comments if c.get("link_id")})

    explicit: set[str] = set()
    for ref in (args.thread or []):
        m = re.search(r"/comments/([A-Za-z0-9]+)", ref)
        tid = m.group(1) if m else ref.strip()
        if tid:
            explicit.add(tid)

    # --- 1. THE OWNER'S PROFILE(S) -> their posts (fresh every run) ----------------
    # Sorted by recency so the newest submissions are scanned even if a later step
    # is rate-limited. Joe's second profile (u/GekozMeleonz) is scanned exactly like
    # the primary: its story-submission call posts and their replies feed the same
    # submission/queue path (Joe, 2026-10-14).
    owner_posts = sorted(fetch_owner_posts(),
                         key=lambda p: -int(p.get("created_utc") or 0))
    log(f"owner profile {OWNER}: {len(owner_posts)} post(s)")
    extra_posts: list[dict] = []
    for _uname in [u for u in OWNER_PROFILES if u.casefold() != OWNER.casefold()]:
        try:
            _uposts = sorted(fetch_profile_posts(_uname),
                             key=lambda p: -int(p.get("created_utc") or 0))
            extra_posts.extend(_uposts)
            log(f"owner profile {_uname}: {len(_uposts)} post(s)")
        except Exception as exc:  # noqa: BLE001
            # A failed second-profile scan must not kill the sweep; the
            # primary profile still runs. Record it loudly.
            log(f"ABORT-ISH: u/{_uname} post history scan failed: {str(exc)[:120]}")
            extra_posts.append({"id": f"__scan_failed_{_uname}", "author": _uname})
    owner_posts_all = owner_posts + [p for p in extra_posts if p.get("id")]
    log(f"owner profiles combined: {len(owner_posts_all)} post(s)")

    # --- 2. WHICH POSTS TO PULL COMMENTS FOR ------------------------------------
    # `num_comments` from the archive CANNOT be trusted for a recent post: it
    # reported 0 for all four "[Guaranteed!] Submit your story" threads that were
    # in fact full of submissions (2026-10-09). So a post is a candidate when the
    # archive says it has comments, OR its title looks like a submission thread, OR
    # it was named explicitly - and the freshly fetched TREE decides whether it is
    # actually scanned.
    # Candidates now include every owner profile's posts, so a submission call on
    # the second profile pulls its comment tree the same way.
    candidates = {p["id"]: p for p in owner_posts_all}
    for tid in thread_ids:
        candidates.setdefault(tid, {"id": tid})
    for tid in explicit:
        candidates.setdefault(tid, {"id": tid})
    posts_meta = fetch_posts(sorted(candidates))
    posts_meta.update({p["id"]: p for p in owner_posts_all if p.get("id") in posts_meta})

    def _is_submission_thread(meta: dict) -> bool:
        """True for a post that collects story submissions.

        Scanning EVERY owner post with comments pulled in tech/AI threads (PcBuild,
        ShowMeYourSaaS, hermesagent...), where an arbitrary reddit link in the
        comments was then treated as a story submission ("i made ai strategist that
        disagrees with you", "Generative AI disclosure is now required..."). A
        thread qualifies when its title reads like a submission call OR it sits in a
        story subreddit. `--thread` still overrides for anything unusual.
        """
        title = str(meta.get("title") or "")
        sub = str(meta.get("subreddit") or "").strip().lower()
        return bool(MEGATHREAD_RE.search(title)) or sub in STORY_SUBREDDITS

    to_scan: dict[str, dict] = {}
    skipped_empty = 0
    for tid, p in candidates.items():
        meta = posts_meta.get(tid) or p
        title = str(meta.get("title") or "")
        # NOT `has and ...`: the four "[Guaranteed!] Submit your story" threads carry
        # num_comments=0 in the archive while being full of submissions, so requiring
        # the declared count drops exactly the newest threads. The title/subreddit
        # test stands alone and the freshly fetched tree decides (step 3).
        if tid in explicit or _is_submission_thread(meta):
            to_scan[tid] = {"title": title or "(thread)",
                            "subreddit": meta.get("subreddit") or "",
                            "declared_comments": int(meta.get("num_comments") or 0)}
    log(f"{len(to_scan)} post(s) to pull comments for")
    if not to_scan:
        log("ABORT: no submission thread resolved (archive degraded?)")
        return 3

    # --- 3. FRESH COMMENTS -> drop any post that turns out to have none ---------
    # The tree is the source of truth for "has comments"; a post with 0 comments
    # cannot hold a submission, so it is ignored (Joe, 2026-10-09).
    megathreads: dict[str, dict] = {}
    trees_prefetched: dict[str, dict] = {}
    for tid in sorted(to_scan):
        try:
            tree = fetch_tree(tid)
        except Exception as exc:  # noqa: BLE001
            log(f"  tree {tid} failed: {str(exc)[:90]}")
            continue
        if not tree:
            skipped_empty += 1
            continue
        trees_prefetched[tid] = tree
        megathreads[tid] = dict(to_scan[tid], comments=len(tree))
        time.sleep(1.5)
    log(f"{len(megathreads)} submission thread(s) with comments "
        f"({skipped_empty} ignored: no comments)")
    if not megathreads:
        log("ABORT: every candidate thread had no comments")
        return 3

    # ------------------------------------------------------------------
    # 2. fetch trees for megathreads AND any thread where the owner
    #    delivered a video link (further story links may sit in replies
    #    to those delivery comments) + cache fallback
    # ------------------------------------------------------------------
    video_threads = {c["link_id"].replace("t3_", "") for c in owner_comments
                     if YT_RE.search(c.get("body") or "")}
    owner_post_ids = {str(p.get("id")) for p in owner_posts_all if p.get("id")
                      and not str(p.get("id")).startswith("__scan_failed_")}
    trees_needed = sorted(set(megathreads) | video_threads | owner_post_ids)
    log(f"trees needed: {len(trees_needed)} (megathreads + delivery threads)")
    TREE_CACHE = CACHE / "reddit_trees"
    TREE_CACHE.mkdir(exist_ok=True)
    flats = {}
    tree_meta = {}
    proof_scan_errors=[]
    for tid in trees_needed:
        flat = trees_prefetched.get(tid) or {}
        tf = TREE_CACHE / f"{tid}.json"
        fetched = tid in trees_prefetched
        fetch_failed = False
        if not flat:
            try:
                flat = fetch_tree(tid)
                fetched = True
            except Exception as e:
                fetch_failed = True
                sys.stderr.write(f"  tree fail {tid}: {str(e)[:80]}\n")
                if tid in owner_post_ids: proof_scan_errors.append(tid)
                if tf.exists():
                    try:
                        flat = json.loads(tf.read_text(encoding="utf-8"))
                        degraded = True
                    except Exception:
                        flat = {}
        # Save successful empty trees too. They are refreshed on the next run,
        # so a later first comment cannot be hidden by a stale empty cache.
        if tid in owner_post_ids and not fetch_failed:
            tf.write_text(json.dumps(flat, ensure_ascii=False), encoding="utf-8")
        elif flat and not fetch_failed:
            tf.write_text(json.dumps(flat, ensure_ascii=False), encoding="utf-8")
        flats[tid] = flat
        mp = megathreads.get(tid)
        pp = posts_meta.get(tid) or {}
        tree_meta[tid] = {
            "subreddit": (mp or {}).get("subreddit") or pp.get("subreddit"),
            "title": (mp or {}).get("title") or pp.get("title"),
            "is_megathread": tid in megathreads,
        }
        log(f"tree {tid}: {len(flats[tid])} comments")
        if fetched and tid not in trees_prefetched: time.sleep(1.0)
    if proof_scan_errors:
        raise RuntimeError(f"owner-post proof scan incomplete for {len(proof_scan_errors)} posts; refusing queue eligibility changes")

    # ------------------------------------------------------------------
    # 3. delivery map: author -> [{videos, reply, thread}]
    #    via ancestor chain (t1) and post-level (t3) attribution
    # ------------------------------------------------------------------
    delivered: dict[str, list[dict]] = {}
    delivery_rows = []
    for c in owner_comments:
        vids = YT_RE.findall(c.get("body") or "")
        if not vids:
            continue
        tid = (c.get("link_id") or "").replace("t3_", "")
        parent = c.get("parent_id") or ""
        target_author = None
        flat = flats.get(tid)
        if parent.startswith("t1_") and flat:
            node = flat.get(parent[3:])
            hops = 0
            while node and hops < 60:
                if not is_owner_name(node.get("author")):
                    target_author = node.get("author")
                    break
                node = flat.get(node.get("_parent")) if node.get("_parent") else None
                hops += 1
            if target_author is None and not node:
                # delivery comment not in the tree we fetched; use the
                # direct parent id blindly (best-effort)
                target_author = None
        elif parent.startswith("t3_"):
            p = posts_meta.get(parent[3:]) or {}
            if not p:
                p = fetch_posts([parent[3:]]).get(parent[3:]) or {}
                posts_meta[parent[3:]] = p
            target_author = p.get("author")
        if target_author:
            delivered.setdefault(target_author, []).append(
                {"videos": vids, "reply": c["id"], "thread": tid})
        delivery_rows.append({"reply": c["id"], "thread": tid,
                              "parent": parent, "target": target_author,
                              "videos": vids})
    log(f"deliveries resolved: {len(delivery_rows)} "
        f"({sum(1 for r in delivery_rows if r['target'])} attributed)")

    delivery_comments = sum(1 for c in owner_comments if YT_RE.search(c.get("body") or ""))
    attributed = sum(1 for r in delivery_rows if r["target"])
    if delivery_comments >= 5 and attributed == 0:
        log(f"ABORT: {delivery_comments} delivery replies exist but 0 attributed "
            f"- trees are degraded, refusing to emit a false notify list")
        return 4

    delivered_sets = {a: {v for r in rs for v in r["videos"]}
                      for a, rs in delivered.items()}

    # ------------------------------------------------------------------
    # 4. shipped stories (author -> episodes with video ids)
    # ------------------------------------------------------------------
    shipped = []          # {author,title,ep,video,pid}
    for d in sorted(glob.glob(str(PROJECT / "episodes" / "episode_*"))):
        ep = os.path.basename(d).replace("episode_", "").lstrip("0") or "0"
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
            shipped.append({
                "author": data.get("author"),
                "title": data.get("title"),
                "ep": ep,
                "video": vid,
                "pid": data.get("source_post_id") or data.get("post_id"),
                "body": data.get("story") or " ".join(str(p.get("text", "") if isinstance(p,dict) else p) for p in (data.get("paragraphs") or [])),
            })
    shipped_by_id = {s["pid"]: s for s in shipped if s["pid"]}
    log(f"shipped stories: {len(shipped)}")

    def find_shipped(pid, author=None, title=None):
        if pid and pid in shipped_by_id:
            return shipped_by_id[pid]
        if author and title:
            for s in shipped:
                if s["author"] == author and s["title"]:
                    if _title_match(s["title"], title):
                        return s
        return None

    # queue file parsing + matcher (defined here: the profile scan
    # below needs it alongside find_shipped)
    qtext = (CACHE / "Episode Queue.txt").read_text(encoding="utf-8")
    queue_ids = set(re.findall(r"reddit\.com/r/[\w]+/comments/([a-z0-9]+)/",
                               qtext))
    queue_items = []
    for m in re.finditer(r"\d+\.\s+\*\*(.+?)\*\*\s+-\s+(.+?)\n\s+-\s+(https://www\.reddit\.com/r/[\w]+/comments/([a-z0-9]+)/)",
                         qtext):
        queue_items.append({"author": m.group(1).strip(),
                            "title": m.group(2).strip(),
                            "pid": m.group(4),"body":""})
    # Load queued source bodies too, so crossposts under different IDs, authors,
    # or titles are caught before the daily cron appends them a second time.
    queued_posts=fetch_posts([i["pid"] for i in queue_items])
    for item in queue_items:
        item["body"]=(queued_posts.get(item["pid"]) or {}).get("selftext") or ""
    log(f"queue source bodies loaded: {sum(bool(i['body']) for i in queue_items)}/{len(queue_items)}")

    def find_queued(pid, author=None, title=None) -> bool:
        if pid and pid in queue_ids:
            return True
        if author and title:
            for qi in queue_items:
                if qi["author"] == author:
                    if _title_match(qi["title"], title):
                        return True
        return False

    # ------------------------------------------------------------------
    # 5. NOTIFY CHECK - shipped stories whose author never got a link
    # ------------------------------------------------------------------
    flagged = {}   # author -> {videos, stories[]}
    for s in shipped:
        a, v = s["author"], s["video"]
        if not a or a in BANNED_AUTHORS or not v:
            continue
        if v in delivered_sets.get(a, set()):
            continue
        fl = flagged.setdefault(a, {"videos": [], "stories": []})
        if v not in fl["videos"]:
            fl["videos"].append(v)
        fl["stories"].append(s)
    log(f"unnotified authors: {sorted(flagged)}")

    # ------------------------------------------------------------------
    # 5b. permission replies: non-owner comments that descend from an
    #     owner comment. If they descend from a VIDEO delivery reply,
    #     or grant permission in wording ("feel free to use any of my
    #     other stories"), scan that author's profile for their OTHER
    #     stories (standing instruction: always check a replier's
    #     other stories - never duplicate shipped/queued).
    # ------------------------------------------------------------------
    NEG_RE = re.compile(
        r"please don'?t|don'?t (use|narrate|read)|do not (use|narrate|read)|"
        r"only this one|not allowed|no thanks|don'?t want (you|anyone)", re.I)
    POS_RE = re.compile(
        r"feel free|any of my|any of them|you can use|use (any|my|them)|"
        r"take any|more storie|go ahead|narrate (any|them|my|it)|"
        r"honou?red|link me", re.I)

    owner_ids_all = {c["id"] for c in owner_comments}
    owner_video_ids = {c["id"] for c in owner_comments
                       if YT_RE.search(c.get("body") or "")}

    permission_authors: dict[str, dict] = {}
    for tid, flat in flats.items():
        for cid, node in flat.items():
            a = node.get("author")
            if not a or is_owner_name(a) or a == "[deleted]":
                continue
            anc = ancestors(cid, flat)
            if not any(x in owner_ids_all for x in anc):
                continue
            video_anc = any(x in owner_video_ids for x in anc)
            body = node.get("body") or ""
            ev = permission_authors.get(a)
            neg = bool(NEG_RE.search(body))
            if ev is None:
                permission_authors[a] = {
                    "cid": cid, "thread": tid, "video_ancestor": video_anc,
                    "body": body[:150], "negative": neg,
                }
            else:
                ev["video_ancestor"] = ev["video_ancestor"] or video_anc
                ev["negative"] = ev["negative"] or neg
    eligible = sorted(
        a for a, ev in permission_authors.items()
        if not ev["negative"]
        and (ev["video_ancestor"] or POS_RE.search(ev["body"]))
        and a not in BANNED_AUTHORS)
    log(f"permission-reply authors: {eligible}")

    # ------------------------------------------------------------------
    # 5b. OWNER SUBREDDIT r/SplitNode_Horror (scanned on EVERY run)
    # ------------------------------------------------------------------
    # Any story post in Joe's own subreddit is a direct submission, so it and the
    # submitting author's other profile stories are eligible without the
    # owner-post comment-link proof. The submission to the owner's subreddit IS
    # the proof. A failed scan aborts the run rather than silently skipping it.
    sub_picks: list[dict] = []
    sub_authors: list[str] = []
    try:
        _q = urllib.parse.urlencode({"subreddit": SPLITNODE_SUB, "limit": "100",
                                     "sort": "desc"})
        _d = http_json(f"{API}/posts/search?{_q}")
        _plist = (_d or {}).get("data", []) if isinstance(_d, dict) else (_d or [])
        _seen_titles: list[str] = []
        for _p in sorted(_plist, key=lambda x: -(x.get("created_utc") or 0)):
            _a = str(_p.get("author") or "").strip()
            # The owner's own posts (welcome, submission calls, behind-the-scenes,
            # announcements) are not member submissions and must never be queued as
            # stories. AutoModerator/deleted/banned are excluded for the same reason.
            if (not _a or _a in ("[deleted]", "AutoModerator") or _a in BANNED_AUTHORS
                    or is_owner_name(_a)):
                continue
            if _META_POST_RE.search(str(_p.get("title") or "")):
                continue
            _st = _p.get("selftext") or ""
            _w = len(re.sub(r"https?://\S+", " ", _st).split())
            if _w < 300:
                continue
            _t = _p.get("title") or ""
            if find_shipped(_p["id"], _a, _t) or find_queued(_p["id"], _a, _t):
                continue
            if _already_published({"author": _a, "title": _t,
                                   "url": _p.get("permalink") or _p["id"]}):
                continue
            if any(_title_match(_t, x) for x in _seen_titles):
                continue
            _seen_titles.append(_t)
            sub_authors.append(_a)
            sub_picks.append({"pid": _p["id"], "author": _a, "title": _t,
                              "words": _w, "subreddit": _p.get("subreddit"),
                              "posted": int(_p.get("created_utc") or 0),
                              "source": f"subreddit:{SPLITNODE_SUB}",
                              "proof_exempt": True})
        sub_authors = list(dict.fromkeys(sub_authors))
        log(f"r/{SPLITNODE_SUB}: {len(_plist)} post(s) -> {len(sub_picks)} new story "
            f"candidate(s) from {len(sub_authors)} author(s)")
    except RuntimeError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"r/{SPLITNODE_SUB} scan failed; refusing to run without it: {exc}")

    # profile scan for eligible (permission) + notified authors: grab
    # their other stories. Story-like posts only (>= 300 words, skip
    # review/discussion subs, skip profile u_ reposts). Dedupe by title
    # AND by opening text (catches retitled cross-posts). Priority
    # order: explicit permission wording first, then video repliers,
    # then the notified authors.
    EXCLUDE_SUBS = {"horrorreviewed", "gnf_horror", "horror", "movies",
                    "film", "truefilm", "letterboxd", "poets",
                    "tipofmytongue"}
    eligible_sorted = sorted(
        eligible,
        key=lambda a: (not POS_RE.search(permission_authors[a]["body"]), a))
    _ordered = sub_authors + eligible_sorted + [a for a in sorted(flagged)
                                                if a not in eligible_sorted]
    scan_authors = list(dict.fromkeys(_ordered))
    PROFILE_CAP, RUN_CAP = 10, 30
    profile_picks: list[dict] = []
    for a in scan_authors:
        if a in BANNED_AUTHORS:
            continue
        q = urllib.parse.urlencode({"author": a, "limit": "100"})
        d = http_json(f"{API}/posts/search?{q}")
        plist = (d or {}).get("data", []) if isinstance(d, dict) else (d or [])
        local_titles, local_starts, picked = [], [], []
        for p in sorted(plist, key=lambda x: -(x.get("created_utc") or 0)):
            sub = (p.get("subreddit") or "").lower()
            if sub in EXCLUDE_SUBS or sub.startswith("u_"):
                continue
            st = p.get("selftext") or ""
            w = len(re.sub(r"https?://\S+", " ", st).split())
            if w < 300:
                continue
            title = p.get("title") or ""
            if find_shipped(p["id"], a, title) or find_queued(p["id"], a, title):
                continue
            if any(_title_match(title, t) for t in local_titles):
                continue
            opening = re.sub(r"[^a-z0-9]+", "", st[:120].lower())
            parts = _part_nums(title)
            if opening:
                dup = False
                for op, pt in local_starts:
                    if op != opening:
                        continue
                    if parts and pt and parts != pt:
                        continue  # different series parts: keep both
                    dup = True
                    break
                if dup:
                    continue
            local_starts.append((opening, parts))
            local_titles.append(title)
            picked.append({"pid": p["id"], "author": a, "title": title,
                           "words": w, "subreddit": p.get("subreddit"),
                           "posted": int(p.get("created_utc") or 0),
                           "source": f"profile:{a}",
                           "proof_exempt": a in set(sub_authors)})
        room = max(0, RUN_CAP - len(profile_picks))
        picked = picked[:min(PROFILE_CAP, room)]
        profile_picks.extend(picked)
        log(f"profile {a}: {len(plist)} posts -> {len(picked)} new candidates")
        if len(profile_picks) >= RUN_CAP:
            break
        time.sleep(2)

    # Owner-subreddit submissions are added ahead of profile picks: they are the
    # only source with no proof requirement at all.
    profile_picks = sub_picks + profile_picks

    # ------------------------------------------------------------------
    # 6. submission scan
    # ------------------------------------------------------------------
    submissions = []
    for tid, flat in flats.items():
        subreddit = (tree_meta.get(tid) or {}).get("subreddit") or "reddit"
        for cid, node in flat.items():
            a = node.get("author")
            if not a or is_owner_name(a) or a == "[deleted]":
                continue
            body = node.get("body") or ""
            if "reddit.com" not in body:
                # keep non-link comments of already-shipped authors as
                # submission candidates for the notify list
                submissions.append({
                    "submitter": a, "cid": cid, "thread": tid,
                    "subreddit": subreddit, "urls": [],
                    "permalink": f"https://www.reddit.com{node.get('permalink', '')}",
                    "created": node.get("created_utc"),
                })
                continue
            urls = re.findall(r"https?://[^\s)\]]+", body)
            post_ids = []
            for u in urls:
                if "reddit.com" not in u:
                    continue
                m = re.search(r"/comments/([a-z0-9]+)/", u)
                if m:
                    post_ids.append(m.group(1))
                elif "/s/" in u:
                    pid = resolve_share(u, resolved_cache)
                    if pid:
                        post_ids.append(pid)
            submissions.append({
                "submitter": a, "cid": cid, "thread": tid,
                "subreddit": subreddit, "urls": urls, "post_ids": post_ids,
                "permalink": f"https://www.reddit.com{node.get('permalink', '')}",
                "created": node.get("created_utc"),
            })
    log(f"submission comments: {len(submissions)}")

    # fetch titles for submission post ids (batch)
    all_pids = [p for s in submissions for p in s.get("post_ids", [])]
    sub_posts = fetch_posts(all_pids)

    results = []
    new_posts = []
    for s in submissions:
        s["post_ids"] = s.get("post_ids", [])
        s["titles"] = [sub_posts.get(p, {}).get("title") or "" for p in s["post_ids"]]
        # delivered?
        dvid = delivered_sets.get(s["submitter"])
        status, rec = "NEW", None
        for pid, title in zip(s["post_ids"], s["titles"]):
            r = find_shipped(pid, s["submitter"], title)
            if r:
                rec = r
                break
        if rec:
            status = "DELIVERED" if (dvid and rec["video"] in dvid) else "SHIPPED-NOT-NOTIFIED"
        else:
            queued_hit = False
            for pid, title in zip(s["post_ids"], s["titles"]):
                if find_queued(pid, s["submitter"], title):
                    queued_hit = True
                    break
            if queued_hit:
                status = "QUEUED"
            elif dvid and s["post_ids"]:
                # the author received SOME video link before, but this
                # story is in no shipped episode and no queue entry -
                # cannot tell whether it was produced, surface for review
                status = "REVIEW-UNKNOWN"
        if s["submitter"] in BANNED_AUTHORS:
            status = "BANNED"
        row = {**s, "status": status}
        if rec:
            row["episode"] = rec["ep"]
            row["shipped_title"] = rec["title"]
            row["shipped_video_url"] = f"https://youtu.be/{rec['video']}" if rec["video"] else None
        results.append(row)
        if status == "NEW" and s["post_ids"]:
            new_posts.extend(s["post_ids"])

    # dedupe + validate all additions before queueing: reply/submission
    # links first, then profile-scan picks; deduped against shipped,
    # queue, and each other (ids + fuzzy titles)
    seen = set()
    new_posts = [p for p in new_posts if not (p in seen or seen.add(p))]
    valid_new = []            # pids in add order
    valid_meta = {}           # pid -> {pid, author, title, subreddit, source}
    seen_titles = []
    for p in new_posts:
        meta = sub_posts.get(p) or {}
        title = meta.get("title") or ""
        author = meta.get("author") or ""
        if find_shipped(p, author, title) or find_queued(p, author, title):
            continue
        if _already_published({"author": author, "title": title,
                               "url": meta.get("permalink") or p}):
            continue
        if any(_title_match(title, t) for t in seen_titles):
            continue
        seen_titles.append(title)
        valid_new.append(p)
        valid_meta[p] = {"pid": p, "author": author, "title": title,
                         "subreddit": meta.get("subreddit") or "",
                         "source": "reply/submission link",
                         "video_type": VT.classify({"title": title}, meta.get("selftext") or "")}
    for pick in profile_picks:
        p = pick["pid"]
        if p in seen or find_shipped(p, pick["author"], pick["title"]) \
                or find_queued(p, pick["author"], pick["title"]):
            continue
        if _already_published({"author": pick["author"], "title": pick["title"],
                               "url": pick.get("url") or p}):
            continue
        if any(_title_match(pick["title"], t) for t in seen_titles):
            continue
        seen.add(p)
        seen_titles.append(pick["title"])
        valid_new.append(p)
        valid_meta[p] = {"pid": p, "author": pick["author"],
                         "title": pick["title"],
                         "subreddit": pick.get("subreddit") or "",
                         "source": pick["source"],
                         "proof_exempt": bool(pick.get("proof_exempt")),
                         "video_type": VT.classify({"title": pick["title"]},
                                                   pick.get("selftext") or "")}
    # Existing ID/title checks miss reposts that change subreddit, author, and title.
    # Compare full normalized source bodies against every produced/queued story and
    # earlier candidates in this batch; keep the first original and suppress copies.
    content_duplicates_skipped=[]
    candidate_source_posts=fetch_posts(valid_new)
    known_bodies=[s.get("body","") for s in shipped if s.get("body")]
    known_bodies.extend(i.get("body","") for i in queue_items if i.get("body"))
    content_unique=set()
    for pid in sorted(valid_new,key=lambda pid:-len(body_tokens((candidate_source_posts.get(pid) or {}).get("selftext") or ""))):
        body=(candidate_source_posts.get(pid) or {}).get("selftext") or ""
        match=next((x for x in known_bodies if duplicate_body(body,x)),None) if body else None
        if match is not None:
            content_duplicates_skipped.append({"pid":pid,"title":valid_meta.get(pid,{}).get("title",""),"reason":"source body duplicates a produced, queued, or more-complete selected story"})
            continue
        content_unique.add(pid)
        if body: known_bodies.append(body)
    valid_new=[pid for pid in valid_new if pid in content_unique]
    # A profile-scanned Story is eligible only when its author has previously
    # commented on a Joe-authored post AND that comment links to a story authored
    # by the same Reddit account. The linked story need not be the current item.
    raw_proof_candidates=[]
    reddit_link_re=re.compile(r"https?://(?:www\.)?(?:reddit\.com|redd\.it)/[^\s<>\])}]+",re.I)
    for owner_tid in owner_post_ids:
        for comment in (flats.get(owner_tid) or {}).values():
            author=str(comment.get("author") or "").strip()
            if not author or is_owner_name(author) or author.casefold() in {"[deleted]", "automoderator"}: continue
            links=[u.rstrip(".,;:!?)\"' ") for u in reddit_link_re.findall(str(comment.get("body") or ""))]
            if not links: continue
            permalink=str(comment.get("permalink") or ""); cid=str(comment.get("id") or "")
            raw_proof_candidates.append({"author":author,"thread_id":owner_tid,"comment_id":cid,
                "comment_url":f"https://www.reddit.com{permalink}" if permalink.startswith("/") else permalink,
                "owner_post_url":f"https://www.reddit.com/comments/{owner_tid}/","links":links})
    resolved_candidates=[]; unresolved_link_rows=[]; target_ids=set()
    for candidate in raw_proof_candidates:
        urls=[]
        for url in candidate["links"]:
            m=re.search(r"/comments/([a-z0-9]+)(?:/|$)",url,re.I)
            pid=m.group(1).lower() if m else None
            if not pid:
                m=re.search(r"https?://(?:www\.)?redd\.it/([a-z0-9]+)(?:/|$)",url,re.I)
                pid=m.group(1).lower() if m else None
            if not pid and "/s/" in url:
                pid=resolve_share(url,resolved_cache)
            if pid:
                urls.append((url,pid)); target_ids.add(pid)
            else:
                unresolved_link_rows.append({"author":candidate["author"],"comment_url":candidate["comment_url"],"reddit_link":url})
        candidate["resolved_links"]=urls
        resolved_candidates.append(candidate)
    linked_posts=fetch_posts(sorted(target_ids)) if target_ids else {}
    historical_proof_entries=[]; unresolved_authors=set()
    for candidate in resolved_candidates:
        author=candidate["author"]; matched=None; unresolved=False
        for url,pid in candidate["resolved_links"]:
            post=linked_posts.get(pid)
            if not post:
                unresolved=True; continue
            if str(post.get("author") or "").strip().casefold()==author.casefold():
                matched={"reddit_link":url,"linked_story_id":pid,"linked_story_author":post.get("author"),
                         "linked_story_title":post.get("title") or ""}
                break
        if matched:
            historical_proof_entries.append({"author":author,"thread_id":candidate["thread_id"],
                "comment_id":candidate["comment_id"],"comment_url":candidate["comment_url"],
                "owner_post_url":candidate["owner_post_url"],"source":"owner_post_history",
                "linked_story_author_verified":True,**matched})
        elif unresolved:
            unresolved_authors.add(author.casefold())
    proof_authors={x["author"].casefold() for x in historical_proof_entries}
    # Owner-subreddit submissions (and their authors' profile stories) are
    # self-proving; the submission to r/SplitNode_Horror is the proof.
    exempt_authors={str(m.get("author") or "").strip().casefold() for m in valid_meta.values()
                    if m.get("proof_exempt")}
    exempt_story_ids=sorted({str(pid) for pid,m in valid_meta.items() if m.get("proof_exempt")})
    proof_authors |= exempt_authors
    uncertain_authors=sorted(unresolved_authors-proof_authors)
    proof_rejected=[]
    valid_new=[pid for pid in valid_new
               if valid_meta.get(pid,{}).get("proof_exempt")
               or str(valid_meta.get(pid,{}).get("author") or "").strip().casefold() in proof_authors]
    for pid,meta in list(valid_meta.items()):
        if pid not in valid_new and meta.get("source", "").startswith("profile:"):
            a=str(meta.get("author") or "").strip().casefold()
            proof_rejected.append({"pid":pid,"author":meta.get("author"),"title":meta.get("title"),
                "reason":"author proof link unresolved" if a in uncertain_authors else "no verified owner-post comment linking to this author's own Reddit story"})
    log(f"historical owner-post proof: {len(proof_authors)} authors verified; {len(uncertain_authors)} uncertain; {len(proof_rejected)} profile items rejected")
    log(f"new stories after body-level duplicate screen: {len(valid_new)}; skipped {len(content_duplicates_skipped)} crossposts")
    log("new stories to queue: " + "; ".join(
        f"{m['author']} \"{m['title'][:40]}\" [{m['source']}]"
        for m in valid_meta.values() if m['pid'] in valid_new))

    proof_entries=list(historical_proof_entries)
    deduped=[]; seen_proofs=set()
    for receipt in proof_entries:
        k=(str(receipt.get("author") or "").casefold(),str(receipt.get("thread_id") or ""),str(receipt.get("comment_id") or ""),str(receipt.get("linked_story_id") or ""))
        if k not in seen_proofs: seen_proofs.add(k); deduped.append(receipt)
    proof_entries=deduped
    proof_path=CACHE / "submission_proof_ledger.json"
    # Preserve owner-ordered restoration overrides (and any other
    # recorded owner decisions) across this refresh: the ledger is
    # rewritten from scratch on every sweep, and dropping them here
    # silently re-removed the 53 Stories Joe ordered restored
    # (2026-10-11). `owner_override_authors` is an explicit owner
    # decision, never a verified proof, and `proof_eligible_authors`
    # reads it back through `exempt` on the next repack.
    prior_overrides: set[str] = set()
    try:
        _prior = json.loads(proof_path.read_text(encoding="utf-8"))
        prior_overrides = {str(a).strip().casefold()
                           for a in (_prior or {}).get("owner_override_authors", [])
                           if str(a).strip()}
    except (OSError, ValueError):
        prior_overrides = set()
    proof_tmp=proof_path.with_suffix(".json.tmp")
    proof_tmp.write_text(json.dumps({"built_unix":int(time.time()),"owner_post_ids":sorted(owner_post_ids),
        "entries":proof_entries,"uncertain_authors":uncertain_authors,"unresolved_links":unresolved_link_rows,
        "exempt_authors":sorted(exempt_authors),"exempt_story_ids":exempt_story_ids,
        "owner_override_authors":sorted(prior_overrides),
        "owner_subreddit":SPLITNODE_SUB,"proof_scan_complete":not proof_scan_errors},ensure_ascii=False,indent=2),encoding="utf-8")
    proof_tmp.replace(proof_path)
    log(f"fresh own-story proof receipts: {len(proof_entries)}; unresolved author candidates: {len(uncertain_authors)}")
    log(f"owner-subreddit r/{SPLITNODE_SUB}: {len(exempt_story_ids)} self-proving story id(s) "
        f"across {len(exempt_authors)} author(s)")

    queued_now, next_ep_used = [], None
    if valid_new and not args.dry_run:
        # Hand verified source IDs to the canonical episode-preserving planner.
        # It keeps every existing story list/order, permits only a beneficial
        # under-target end-append, and fails closed until the three-class queue can
        # be laid out as a complete round-robin. The owner history is re-scanned on
        # later runs, so a deferred candidate is not claimed as queued.
        cmd = [sys.executable, str(PROJECT / "python" / "queue_admin.py"),
               "repack", "--apply"]
        for pid in valid_new:
            cmd += ["--source", pid]
        log(f"re-packing the queue with {len(valid_new)} new source(s): {valid_new}")
        r = subprocess.run(cmd, capture_output=True, text=True)
        log((r.stdout or r.stderr).strip()[-400:])
        if r.returncode == 0:
            # Report what ACTUALLY LANDED, not what was sent. `repack` drops any
            # story the completed-stories ledger already knows about, so echoing
            # valid_new made the sweep claim it had queued stories it had in fact
            # rejected (2026-10-09: reported 7 newly queued, only 2 landed).
            in_queue = _queue_post_ids()
            queued_now = [p for p in valid_new if p in in_queue]
            next_ep_used = _episodes_containing(queued_now)
            dropped = [p for p in valid_new if p not in in_queue]
            if dropped:
                log(f"already published, dropped by re-pack: {dropped}")
        else:
            import queue_admin as QA
            # Keep verified profile/comment submissions across a fail-closed
            # round-robin attempt. The owner history is rescanned, but caching
            # the actual source records also protects against archive churn.
            hold_path = CACHE / "alternation_hold.json"
            try:
                hold_store = json.loads(hold_path.read_text(encoding="utf-8")) if hold_path.exists() else {}
            except (OSError, ValueError):
                hold_store = {}
            raw_held = hold_store.get("reddit_stories_submitted", [])
            if not isinstance(raw_held, list):
                raise RuntimeError("alternation_hold reddit_stories_submitted is not a list; refusing to overwrite it")
            held = list(raw_held)
            held_ids = set()
            for item in held:
                match = re.search(r"/comments/([a-z0-9]+)", str(item.get("url") or ""), re.I)
                if match:
                    held_ids.add(match.group(1).lower())
            saved = 0
            for pid in valid_new:
                if pid in held_ids:
                    continue
                post = candidate_source_posts.get(pid) or {}
                meta = valid_meta.get(pid) or {}
                if not post:
                    continue
                item = {"author": meta.get("author") or post.get("author") or "",
                        "title": meta.get("title") or post.get("title") or "",
                        "url": QA._post_url(post, pid),
                        "words": QA._post_words(post),
                        "posted": int(post.get("created_utc") or 0),
                        "video_type": meta.get("video_type") or VT.classify(post, post.get("selftext") or ""),
                        "source": meta.get("source") or "owner_profile_scan"}
                held.append(item)
                held_ids.add(pid)
                saved += 1
            hold_store["reddit_stories_submitted"] = held
            hold_tmp = hold_path.with_suffix(".json.tmp")
            hold_tmp.write_text(json.dumps(hold_store, indent=2, ensure_ascii=False), encoding="utf-8")
            hold_tmp.replace(hold_path)
            log(f"queue repack failed rc={r.returncode}; preserved {saved} verified source(s) in alternation_hold for retry")
    elif valid_new and args.dry_run:
        queued_now = valid_new
        next_ep_used = "re-pack"

    # ------------------------------------------------------------------
    # 7. report + telegram message
    # ------------------------------------------------------------------
    # helper: best comment permalink for an author
    author_comments: dict[str, list[dict]] = {}
    for s in submissions:
        author_comments.setdefault(s["submitter"], []).append(s)
    for a in author_comments:
        author_comments[a].sort(key=lambda x: x.get("created") or 0)

    def best_comment(author, rec=None):
        cs = author_comments.get(author) or []
        if not cs:
            return None
        if rec:
            for c in cs:
                for pid, title in zip(c.get("post_ids", []), c.get("titles", [])):
                    if rec.get("pid") and pid == rec["pid"]:
                        return c
                    if rec.get("title") and title and _title_match(title, rec["title"]):
                        return c
        return cs[0]

    report = {
        "run_at": datetime.now(timezone.utc).isoformat(),
        "megathreads": megathreads,
        "deliveries": delivery_rows,
        "flagged": {a: {"videos": f["videos"],
                        "stories": [{"title": s["title"], "ep": s["ep"],
                                     "pid": s["pid"]} for s in f["stories"]]}
                    for a, f in flagged.items()},
        "permission_authors": {a: {"video_ancestor": ev["video_ancestor"],
                                   "negative": ev["negative"],
                                   "body": ev["body"],
                                   "thread": ev["thread"]}
                               for a, ev in permission_authors.items()},
        "profile_picks": profile_picks,
        "submissions": results,
        "owner_post_ids": sorted(owner_post_ids),
        "proof_scan_complete": not proof_scan_errors,
        "proof_scan_errors": proof_scan_errors,
        "historical_proofs": historical_proof_entries,
        "proof_uncertain_authors": uncertain_authors,
        "proof_unresolved_links": unresolved_link_rows,
        "newly_queued": queued_now,
        "content_duplicates_skipped": content_duplicates_skipped,
        "newly_queued_meta": [m for m in valid_meta.values()
                              if m["pid"] in queued_now],
    }
    REPORT_PATH.write_text(json.dumps(report, indent=1, ensure_ascii=False),
                           encoding="utf-8")
    RESOLVED_CACHE.write_text(json.dumps(resolved_cache, indent=1),
                              encoding="utf-8")

    lines = [f"Reddit story sweep {datetime.now().strftime('%Y-%m-%d %H:%M')}",
             ""]
    if degraded:
        lines.append("(archive API degraded - used cached data)")
        lines.append("")
    if flagged:
        lines.append("SHIPPED - NEVER NOTIFIED (reply with the link):")
        for a in sorted(flagged):
            fl = flagged[a]
            lines.append(f"{a}:")
            by_vid = {}
            for s in fl["stories"]:
                by_vid.setdefault(s["video"], []).append(s)
            for v, sts in by_vid.items():
                eps = sorted({str(s["ep"]) for s in sts},
                             key=lambda x: int(x) if x.isdigit() else 0)
                titles = ", ".join(f'"{s["title"][:60]}"' for s in sts)
                lines.append(f"  {titles} (EP{'/'.join(eps)})")
                lines.append(f"    YouTube: https://youtu.be/{v}")
            comment_links = []
            for s in fl["stories"]:
                bc = best_comment(a, s)
                if bc and bc["permalink"] not in [c["permalink"] for c in comment_links]:
                    comment_links.append(bc)
            if comment_links:
                c0 = comment_links[0]
                sub = c0.get("subreddit") or ""
                lines.append(f"    Post: https://www.reddit.com/r/{sub}/comments/{c0['thread']}/")
                for c in comment_links:
                    lines.append(f"    Comment: {c['permalink']}")
    if queued_now:
        lines.append("")
        lines.append(f"ADDED TO QUEUE (EP{next_ep_used}):")
        for m in valid_meta.values():
            if m["pid"] in queued_now:
                sub = m.get("subreddit") or "reddit"
                title_disp = m["title"].strip().strip('"\'').strip()
                lines.append(f"  [{m['source']}] {m['author']} - "
                             f"\"{title_disp[:70]}\"")
                lines.append(f"    https://www.reddit.com/r/{sub}/comments/{m['pid']}/")
    review = [r for r in results if r["status"] in ("NEW", "REVIEW-UNKNOWN")
              and r.get("post_ids")
              and not any(p in queued_now for p in r["post_ids"])
              and r["submitter"] not in flagged]
    if review:
        lines.append("")
        lines.append("NEW (not queued - review):")
        for r in review:
            lines.append(f"{r['submitter']} - {r['permalink']}")

    delivered_n = sum(1 for r in results if r["status"] == "DELIVERED")
    q_n = sum(1 for r in results if r["status"] == "QUEUED")
    lines.append("")
    lines.append(f"Totals: {delivered_n} delivered, {len(flagged)} "
                 f"unnotified, {q_n} queued, {len(queued_now)} just-queued, "
                 f"{len(review)} review, {len(profile_picks)} profile candidates")

    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
