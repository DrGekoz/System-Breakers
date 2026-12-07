"""The COMPLETED STORIES ledger, built from the YouTube channel itself.

Joe's rule (2026-10-09): a story that has already been published must never be
queued again, and the trustworthy source for "already published" is the channel's
own video DESCRIPTIONs. Two other sources are not enough on their own:

  * local `episodes/episode_*/story_*.json` only exists for episodes produced
    under the current folder convention;
  * the canonical queue is PURGED of published episodes by design, so it can
    never answer "has this already been made?".

Every published description carries a SOURCE STORIES block:

    SOURCE STORIES
    1. Our Flesh is Her Alter (1/2) — u/Flaming20 (r/TalesFromTheCreeps)
    https://www.reddit.com/r/TalesFromTheCreeps/comments/1w7kudv/our_flesh_...

The Reddit post id in that URL is the authoritative key; the (author, title)
pair is the fallback for older descriptions with no URL.

Outputs:
    cache/completed_stories.json   machine ledger (ids + keys + per-video rows)
    docs/completed_stories.txt     human list: video -> author - title

Used by `queue_admin.do_repack` (drops already-published stories from the queue)
and by the two scanners (never propose a story that is already made).

CLI:
    python python/published_stories.py --build      # refresh from YouTube
    python python/published_stories.py --report     # show the ledger
"""
from __future__ import annotations

import argparse
import json
import re
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "cache"
LEDGER = CACHE / "completed_stories.json"
REPORT = ROOT / "docs" / "completed_stories.txt"

# Published descriptions come in THREE shapes - all are parsed:
#
#   A) SOURCE STORIES            1. Title — u/Author (r/Sub)   + URL
#   B) STORIES                   1. Title / u/Author — r/Sub  + URL
#   C) AUTHOR AND SOURCE CREDITS  Story 1: u/Author, source: URL
#
#   D) CHAPTERS only            timestamps with no credits at all
#
# and the title is taken from the URL slug when the description omits it.
_STORY = re.compile(
    r"^\s*\d+\.\s*(?P<title>.+?)\s+[—–-]\s+u/(?P<author>[A-Za-z0-9_\-]+)"
    r"\s*\((?:r/)?(?P<sub>[^)]*)\)\s*$")
_STORY_TITLE_ONLY = re.compile(r"^\s*(?P<n>\d+)\.\s*(?P<title>\S.*?)\s*$")
_AUTHOR_LINE = re.compile(
    r"^\s*u/(?P<author>[A-Za-z0-9_\-]+)\s*[—–-]\s*(?:r/)?(?P<sub>[A-Za-z0-9_]+)\s*$")
_URL = re.compile(r"^\s*(?P<url>https?://\S*?/comments/(?P<pid>[A-Za-z0-9]+)(?:/\S*)?)\s*$")
_CREDIT_LINE = re.compile(
    r"^\s*(?:Story|Story\s*No\.?)\s*\d+\s*:\s*u/(?P<author>[A-Za-z0-9_\-]+)\s*[,;]?\s*"
    r"source\s*:\s*(?P<url>https?://\S+)", re.I)
_SOURCE_HEAD = re.compile(r"^\s*(?:SOURCE\s+STORIES|STORIES|SOURCE\s+CREDITS)\s*$", re.I)
_CREDITS_HEAD = re.compile(r"^\s*(?:AUTHOR\s+AND\s+SOURCE\s+CREDITS|CREDITS)\s*:?\s*$", re.I)
_CHAPTERS_HEAD = re.compile(r"^\s*CHAPTERS?\s*:?\s*$", re.I)
_CHAPTER_LINE = re.compile(r"^\s*\d{1,2}:\d{2}(?::\d{2})?\s*[—–-]\s*(?P<title>\S.*?)\s*$")
_STOP = re.compile(r"^\s*(?:Tags:|CHAPTERS?|Timestamps:|Join the community|Check out our other)", re.I)


def _slug_title(url_or_slug: str) -> str:
    """A readable title from a reddit URL slug: /comments/<id>/a_fare_price/."""
    m = re.search(r"/comments/[^/]+/([^/?#]+)", str(url_or_slug or ""))
    slug = m.group(1) if m else str(url_or_slug or "")
    return re.sub(r"[_\s]+", " ", slug).strip()


def parse_description(text: str) -> list[dict]:
    """Extract the source-story list from any published description format.

    Returns [{title, author, sub, url, post_id}]. Never raises: an unrecognised
    description yields an empty list, and the caller records it as unparsed.
    """
    lines = (text or "").splitlines()
    stories: list[dict] = []

    # ---- format A/B: explicit source URLs with matching YouTube chapters ----
    # New upload descriptions put only the uploader name and source URL in the
    # SOURCE STORIES rows; the story title lives in the chapter list. Pair by
    # source order, dropping the intro/outro chapters. This also handles
    # licensed non-Reddit sources (e.g. a Creative Commons Creepypasta page).
    start = next((i for i, ln in enumerate(lines) if _SOURCE_HEAD.match(ln)), None)
    if start is not None:
        source_rows: list[dict] = []
        source_re = re.compile(r"^\s*\d+\.\s*u/(?P<author>.+?)\s*[—–-]\s*(?P<url>https?://\S+)\s*$")
        for ln in lines[start + 1:]:
            if _STOP.match(ln):
                break
            m = source_re.match(ln)
            if m:
                source_rows.append({"author": m.group("author").strip(), "url": m.group("url").strip()})
        if source_rows:
            chapter_start = next((i for i, ln in enumerate(lines[start + 1:], start + 1)
                                  if _CHAPTERS_HEAD.match(ln)), None)
            chapter_titles: list[str] = []
            if chapter_start is not None:
                for ln in lines[chapter_start + 1:]:
                    if _STOP.match(ln):
                        break
                    cm = _CHAPTER_LINE.match(ln)
                    if cm:
                        title = cm.group("title").strip()
                        if title.casefold() not in {"intro", "outro"}:
                            chapter_titles.append(title)
            for i, row in enumerate(source_rows):
                url = row["url"]
                reddit = re.search(r"reddit\.com/r/([^/]+)/", url, re.I)
                post = _URL.match(url)
                stories.append({
                    "title": chapter_titles[i] if i < len(chapter_titles) else _slug_title(url),
                    "author": row["author"],
                    "sub": reddit.group(1) if reddit else "",
                    "url": url,
                    "post_id": post.group("pid") if post else "",
                })
            return stories

    # ---- legacy format: SOURCE STORIES with title and author on one line ----
    if start is not None:
        pending: dict | None = None
        for ln in lines[start + 1:]:
            if _STOP.match(ln):
                break
            m = _STORY.match(ln)
            if m:
                if pending:
                    stories.append(pending)
                pending = {"title": m.group("title").strip(), "author": m.group("author").strip(),
                           "sub": (m.group("sub") or "").strip(), "url": "", "post_id": ""}
                continue
            u = _URL.match(ln)
            if u and pending is not None:
                pending["url"] = u.group("url").strip()
                pending["post_id"] = u.group("pid")
                continue
            a = _AUTHOR_LINE.match(ln)
            if a and pending is not None and pending["title"]:
                pending["author"] = a.group("author").strip() or pending["author"]
                pending["sub"] = (a.group("sub") or "").strip() or pending["sub"]
                continue
            t = _STORY_TITLE_ONLY.match(ln)
            if t:
                if pending:
                    stories.append(pending)
                pending = {"title": t.group("title").strip(), "author": "", "sub": "",
                           "url": "", "post_id": ""}
                continue
        if pending:
            stories.append(pending)

    # ---- format C: "Story N: u/Author, source: URL" ---------------------
    if not stories:
        cstart = next((i for i, ln in enumerate(lines) if _CREDITS_HEAD.match(ln)), None)
        if cstart is not None:
            for ln in lines[cstart + 1:]:
                if _STOP.match(ln):
                    break
                m = _CREDIT_LINE.match(ln)
                if not m:
                    continue
                url = m.group("url").strip()
                pid = ""
                pu = _URL.match(url) or re.match(r"^\s*(https?://\S*?/comments/(?P<pid>[A-Za-z0-9]+))", url)
                if pu:
                    pid = pu.group("pid")
                stories.append({"title": _slug_title(url), "author": m.group("author").strip(),
                                "sub": "", "url": url, "post_id": pid})

    # ---- format D: CHAPTERS only ------------------------------------------
    # Deliberately NOT harvested. A chapters-only description names no author and
    # no source link, so a title taken from it cannot be verified and would let a
    # GENERIC title ("The Glitch in the Mirror...") silently drop real queue
    # entries. Those videos are reported as unparsed instead - there is genuinely
    # nothing to dedupe against. (GEKZ Radio videos are chapter-only too, and are
    # not Deleted Reddit Stories content at all.)

    return [s for s in stories if s.get("title") or s.get("post_id")]


def _norm_title(title: str) -> str:
    """Normalise a title for (author, title) fallback matching.

    Part markers are NOT stripped: doing so would make "Dracula IV" and
    "Dracula XII" the same key and mark an entire series completed when only one
    part had been published. The Reddit post id is the primary key; this is only
    the fallback for descriptions with no URL.
    """
    t = unicodedata.normalize("NFKD", str(title or "")).encode("ascii", "ignore").decode().lower()
    t = re.sub(r"[^a-z0-9]+", " ", t).strip()
    return re.sub(r"\s+", " ", t).strip()


def story_key(author: str, title: str) -> str:
    a = re.sub(r"[^a-z0-9]+", " ", str(author or "").lower()).strip()
    return f"{a}|{_norm_title(title)}"


# ------------------------------------------------------------------ YouTube side

def _youtube():
    import sys
    sys.path.insert(0, str(ROOT / "python"))
    from googleapiclient.discovery import build
    from upload_episode_canonical import _creds
    return build("youtube", "v3", credentials=_creds(), cache_discovery=False)


def fetch_videos(limit: int = 0) -> list[dict]:
    """Every upload on the channel as {video_id, title, published_at, description}."""
    yt = _youtube()
    ch = yt.channels().list(part="contentDetails,snippet", mine=True).execute()
    items = ch.get("items") or []
    if not items:
        raise RuntimeError("channels.list(mine=True) returned nothing - auth/scope problem")
    channel = items[0]
    uploads = channel["contentDetails"]["relatedPlaylists"]["uploads"]
    print(f"[completed] channel: {channel['snippet']['title']} ({channel['id']})")

    ids: list[str] = []
    token = None
    while True:
        req = yt.playlistItems().list(part="contentDetails", playlistId=uploads,
                                      maxResults=50, pageToken=token)
        resp = req.execute()
        for it in resp.get("items", []):
            vid = (it.get("contentDetails") or {}).get("videoId")
            if vid:
                ids.append(vid)
        token = resp.get("nextPageToken")
        if not token or (limit and len(ids) >= limit):
            break
    if limit:
        ids = ids[:limit]
    print(f"[completed] uploads found: {len(ids)}")

    out: list[dict] = []
    for i in range(0, len(ids), 50):
        chunk = ids[i:i + 50]
        resp = yt.videos().list(part="snippet", id=",".join(chunk), maxResults=50).execute()
        for v in resp.get("items", []):
            sn = v.get("snippet") or {}
            out.append({"video_id": v.get("id"),
                        "title": (sn.get("title") or "").strip(),
                        "published_at": sn.get("publishedAt") or "",
                        "description": sn.get("description") or ""})
    return out


def build(limit: int = 0) -> dict:
    videos = fetch_videos(limit=limit)
    rows, ids, keys = [], set(), set()
    unparsed: list[dict] = []
    for v in videos:
        stories = parse_description(v["description"])
        # A story is included only when its SOURCE STORIES entry contains an
        # explicit source URL. Reddit post ids remain the primary dedupe key,
        # but licensed non-Reddit sources are valid completed-episode entries.
        has_reddit = "reddit.com" in (v["description"] or "")
        stories = [s for s in stories if s.get("url")]
        if not stories:
            # Keep a slice of the description so unparseable source formatting
            # can be repaired instead of silently publishing an empty list.
            unparsed.append({"video_id": v["video_id"], "title": v["title"],
                             "published_at": v.get("published_at", ""),
                             "reason": ("no source URL in description" if not has_reddit
                                        else "source list present but no valid source URLs resolved"),
                             "description_head": (v["description"] or "")[:600]})
            continue
        for s in stories:
            if s.get("post_id"):
                ids.add(s["post_id"])
            keys.add(story_key(s["author"], s["title"]))
            s["video_id"] = v["video_id"]
            s["video_title"] = v["title"]
            proof_status = "proof-unverified"
            proof_receipt = None
            if s.get("author") and s.get("post_id"):
                proof_ledger = CACHE / "submission_proof_ledger.json"
                if proof_ledger.exists():
                    try:
                        proof_data = json.loads(proof_ledger.read_text(encoding="utf-8"))
                        owner_post_ids={str(t) for t in proof_data.get("owner_post_ids", [])}
                        match = next((x for x in proof_data.get("entries", [])
                                      if str(x.get("author", "")).strip().casefold() == str(s["author"]).strip().casefold()
                                      and str(x.get("linked_story_author", "")).strip().casefold() == str(s["author"]).strip().casefold()
                                      and x.get("linked_story_author_verified") is True
                                      and str(x.get("thread_id") or "") in owner_post_ids
                                      and x.get("comment_url") and x.get("reddit_link")), None)
                        if match:
                            proof_status = "proof-verified"
                            proof_receipt = match
                    except (OSError, ValueError):
                        pass
            s["submission_proof_status"] = proof_status
            if proof_receipt:
                s["submission_proof"] = proof_receipt
        rows.append({"video_id": v["video_id"], "video_title": v["title"],
                     "published_at": v["published_at"], "stories": stories})
    data = {"version": 1, "built_utc": int(datetime.now(timezone.utc).timestamp()),
            "channel_videos": len(videos), "videos_with_sources": len(rows),
            "story_count": sum(len(r["stories"]) for r in rows),
            "post_ids": sorted(ids), "keys": sorted(keys), "videos": rows,
            "unparsed_videos": unparsed}
    CACHE.mkdir(parents=True, exist_ok=True)
    tmp = LEDGER.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(LEDGER)
    _write_report(data)
    print(f"[completed] videos with SOURCE STORIES: {len(rows)}/{len(videos)}; "
          f"stories {data['story_count']}; unique post ids {len(ids)}; keys {len(keys)}")
    if unparsed:
        print(f"[completed] {len(unparsed)} video(s) had no parseable SOURCE STORIES block")
    return data


def _write_report(data: dict) -> None:
    lines = ["# Completed episodes - Deleted Reddit Stories",
             "",
             "GENERATED by python/published_stories.py from the YouTube channel's own",
             "video descriptions. Do not hand-edit: re-run the builder instead.",
             "",
             f"Built: {datetime.fromtimestamp(data['built_utc'], timezone.utc).isoformat()}",
             f"Videos scanned: {data['channel_videos']}   "
             f"with source list: {data['videos_with_sources']}   "
             f"stories: {data['story_count']}",
             "",
             "Any story below is ALREADY PUBLISHED and must never be queued again.",
             ""]
    for row in sorted(data["videos"], key=lambda r: r["published_at"]):
        lines.append(f"## {row['video_title']}")
        lines.append(f"   {row['video_id']}   {row['published_at'][:10]}")
        for s in row["stories"]:
            lines.append(f"   - {s['author']} - {s['title']}")
            if s.get("submission_proof_status") == "proof-verified":
                proof = s.get("submission_proof") or {}
                lines.append(f"     Submission proof: author-linked story {proof.get('reddit_link', 'Reddit story')} | author comment {proof.get('comment_url', 'verified comment')} | your post {proof.get('owner_post_url', 'owner post')} | linked story title {proof.get('linked_story_title', '')}")
        lines.append("")
    removed_path = CACHE / "unproven_removed.json"
    if removed_path.exists():
        try:
            removed = json.loads(removed_path.read_text(encoding="utf-8")).get("entries", [])
        except (OSError, ValueError):
            removed = []
        restored=[x for x in removed
                  if x.get("status") in ("restored_author_history","restored_owner_override")]
        if restored:
            lines += ["## Restored to the queue (NOT published)",
                      "Restored either because the author has a verified owner-post comment linking to their own Reddit Story, or because Joe ordered every prior removal restored.", ""]
            for item in restored:
                if item.get("status") == "restored_owner_override":
                    lines.append(f"- {item.get('author')} - {item.get('title')} | {item.get('url')} | basis: owner-ordered restoration (no owner-post proof link for this author)")
                else:
                    lines.append(f"- {item.get('author')} - {item.get('title')} | {item.get('url')} | own-story proof: {item.get('proof_reddit_link')} | comment: {item.get('proof_comment_url')} | your post: {item.get('proof_owner_post_url')}")
        rejected=[x for x in removed if x.get("status")=="removed_no_author_history"]
        if rejected:
            lines += ["## Excluded - no verified comment linking to the author's own Story on your post (NOT published)",
                      "These candidates are not counted as completed episodes or as published videos.", ""]
            for item in rejected:
                lines.append(f"- {item.get('author')} - {item.get('title')} | {item.get('url')} | {item.get('reason')}")
        pending=[x for x in removed if x.get("status") in {"proof_pending_link_author","restore_pending_archive","restore_pending_packer"}]
        pending_path=CACHE/"proof_pending_story_items.json"
        if pending_path.exists():
            try: pending += json.loads(pending_path.read_text(encoding="utf-8")).get("items",[])
            except (OSError,ValueError): pass
        if pending:
            lines += ["## Proof pending - deferred, not eligible and not published", "The link/comment exists or an archive lookup is incomplete, but target-story authorship is not yet verified.", ""]
            seen_pending=set()
            for item in pending:
                k=str(item.get("post_id") or item.get("url") or item.get("title"))
                if k in seen_pending: continue
                seen_pending.add(k)
                lines.append(f"- {item.get('author')} - {item.get('title')} | {item.get('url')} | {item.get('reason','linked-story author verification pending')}")
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def load() -> dict:
    if not LEDGER.exists():
        return {"post_ids": [], "keys": [], "videos": []}
    try:
        return json.loads(LEDGER.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"post_ids": [], "keys": [], "videos": []}


def completed_ids() -> set[str]:
    return {str(x) for x in load().get("post_ids", [])}


def completed_keys() -> set[str]:
    return {str(x) for x in load().get("keys", [])}


def _norm_author(author: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(author or "").lower())


_TITLE_INDEX: tuple[dict[str, list[str]], list[str]] | None = None


def _title_index() -> tuple[dict[str, list[str]], list[str]]:
    global _TITLE_INDEX
    if _TITLE_INDEX is None:
        by_author: dict[str, list[str]] = {}
        any_author: list[str] = []
        for v in load().get("videos", []):
            for s in v.get("stories", []):
                t = _norm_title(s.get("title", ""))
                if not t:
                    continue
                any_author.append(t)
                a = _norm_author(s.get("author", ""))
                if a:
                    by_author.setdefault(a, []).append(t)
        _TITLE_INDEX = (by_author, any_author)
    return _TITLE_INDEX


def titles_match(a: str, b: str) -> bool:
    """True when two normalised titles are THE SAME STORY.

    Needed because a writer posts the same story to several subreddits - a
    different post id, a different subreddit, and often a slightly reworded
    title. Verified case (Joe, 2026-10-09): "A Fare Price: From the personal
    archive of DI Thorne" (r/Odd_directions, id 1wtp642) was already published as
    "A Fare Price" (r/TheThorneRepository, id 1wtowe4).
    """
    if not a or not b:
        return False
    if a == b:
        return True
    short, long_ = sorted((a, b), key=len)
    if f" {short} " in f" {long_} ":        # whole-word containment either way
        return True
    wa, wb = short.split(), long_.split()
    if min(len(wa), len(wb)) / max(len(wa), len(wb)) < 0.75:
        return False
    sa, sb = set(wa), set(wb)
    return len(sa & sb) / len(sa | sb) >= 0.85


def is_completed(item: dict) -> bool:
    """True when this queue item has ALREADY BEEN PUBLISHED.

    Four tiers, strongest first. The first two are exact; the last two catch the
    cross-subreddit repost, which no id or exact-title check can see.
    """
    m = re.search(r"/comments/([^/]+)", str(item.get("url") or ""))
    if m and m.group(1) in completed_ids():
        return True
    if story_key(item.get("author", ""), item.get("title", "")) in completed_keys():
        return True
    title = _norm_title(item.get("title", ""))
    if not title:
        return False
    by_author, any_author = _title_index()
    author = _norm_author(item.get("author", ""))
    if author:
        if any(titles_match(title, cand) for cand in by_author.get(author, [])):
            return True
    # Author-agnostic last resort, restricted to DISTINCTIVE titles (>= 4 words on
    # the shorter side) so a generic published title cannot wipe out unrelated
    # queue entries.
    for cand in any_author:
        if title == cand:
            return True
        if len(min((title, cand), key=lambda s: len(s.split())).split()) >= 4 \
                and titles_match(title, cand):
            return True
    return False


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--build", action="store_true", help="refresh the ledger from YouTube")
    ap.add_argument("--limit", type=int, default=0, help="only scan the newest N uploads")
    ap.add_argument("--report", action="store_true", help="show the current ledger")
    args = ap.parse_args()
    if args.build:
        build(limit=args.limit)
    if args.report or not args.build:
        d = load()
        print(json.dumps({k: d.get(k) for k in
                          ("built_utc", "channel_videos", "videos_with_sources", "story_count")},
                         indent=2))
        print(f"report: {REPORT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
