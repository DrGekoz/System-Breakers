"""Scrape a batch of Reddit posts, estimate narration time, and group them into
target-length episodes.

Used when a single author/subreddit has more material than one episode should
carry (e.g. EP16's shortstory1 set). Scrapes into a TEMPORARY cache directory
purely to measure length, then deletes it - the real episode builds re-scrape
through the normal pipeline.

Rate: 0.4 s/word. This is not a guess - it is derived from Joe's own published
episodes, all of which land on exactly the same figure:
    EP12 9,707 words -> 64m40s
    EP13 4,211 words -> 28m10s
    EP14 13,904 words -> 92m40s
    EP15 8,878 words -> 59m10s

Usage:
  python plan_episode_grouping.py --urls-file ep16.txt --target-minutes 60
  python plan_episode_grouping.py --url A --url B --keep-temp
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from queue_order import order_episode_parts  # noqa: E402

SECONDS_PER_WORD = 0.4          # verified against EP12-EP15
TMP_SCRAPE = ROOT / "cache" / "_plan_tmp"

# Overheads measured from the finished episodes.
WARNING_S = 10.0
INTRO_S = 15.0
OUTRO_S = 13.0
TRANSITION_S = 12.0
COMMENTS_S = 28.0               # per story that has usable comments

MARKDOWN = re.compile(r"(?:https?://\S+|\[([^\]]*)\]\([^)]*\)|[*_`>#])")


def slug(url: str) -> str:
    m = re.search(r"/comments/([a-z0-9]+)", url, re.I)
    return m.group(1) if m else re.sub(r"\W+", "_", url)[-12:]


def words_of(text: str) -> int:
    text = MARKDOWN.sub(r"\1", text or "")
    text = text.replace("&amp;", "&").replace("&#x200B;", " ")
    return len(text.split())


def episode_overhead(story_count: int, comments: int = 0) -> float:
    return (WARNING_S + INTRO_S + OUTRO_S
            + TRANSITION_S * max(0, story_count - 1)
            + COMMENTS_S * comments)


def fmt(seconds: float) -> str:
    m, s = divmod(int(round(seconds)), 60)
    return f"{m}m {s:02d}s"


def scrape(url: str) -> dict:
    from master_episode_pipeline import fetch_reddit
    TMP_SCRAPE.mkdir(parents=True, exist_ok=True)
    out = TMP_SCRAPE / f"{slug(url)}.json"
    fetch_reddit(url, out)
    raw = json.loads(out.read_text(encoding="utf-8"))
    post = raw[0]["data"]["children"][0]["data"]
    rows = (raw[1].get("data", {}) or {}).get("children", []) if len(raw) > 1 else []
    live = [c for c in rows
            if (c.get("data", {}) or {}).get("body")
            and str((c.get("data", {}) or {}).get("body", "")).strip().lower()
            not in ("[deleted]", "[removed]")]
    return {
        "url": url,
        "id": post.get("id"),
        "title": post.get("title", ""),
        "author": post.get("author", ""),
        "subreddit": post.get("subreddit", ""),
        "words": words_of(post.get("selftext", "")),
        "comments": len(live),
        "fingerprint": body_fingerprint(post.get("selftext", "")),
    }


def group_balanced(stories: list[dict], target_minutes: float,
                   pinned: list[dict] | None = None) -> list[list[dict]]:
    """Balanced packing (longest-first into the emptiest bin).

    Greedy chronological packing leaves lumpy episodes when story lengths vary a
    lot: one episode can end up with 4 long stories and the next with 25 short
    ones, plus a dangle at the end. Packing longest-first into the emptiest bin
    keeps every episode near the target.

    Per-story cost includes its own transition + comments slot, and each episode
    carries a fixed warning/intro/outro overhead. `pinned` stories are seeded
    into the FIRST episode regardless of size, so an explicitly requested story
    always lands where it was asked for.
    """
    pinned = pinned or []
    fixed = WARNING_S + INTRO_S + OUTRO_S
    per_story = TRANSITION_S + COMMENTS_S
    budget = max(60.0, target_minutes * 60 - fixed)
    all_costs = [(s, s["narration"] + per_story) for s in list(pinned) + list(stories)]
    n_bins = max(1, int(round(sum(c for _, c in all_costs) / budget)))
    bins: list[list[dict]] = [[] for _ in range(n_bins)]
    loads = [0.0] * n_bins
    for st in pinned:
        bins[0].append(st)
        loads[0] += st["narration"] + per_story
    for st, cost in sorted(all_costs, key=lambda p: -p[1]):
        if any(st is p for p in pinned):
            continue
        i = loads.index(min(loads))
        bins[i].append(st)
        loads[i] += cost
    for b in bins:
        # Narrative chronology, not newest-first: descending timestamps reverse multipart arcs.
        b.sort(key=lambda s: s.get("created_utc", 0))
    bins = [order_episode_parts(b) for b in bins]
    bins = [b for b in bins if b]
    if pinned and bins and not any(any(s is p for p in pinned) for s in bins[0]):
        # Defensive: the seeded bin was dropped as empty.
        bins.insert(0, [s for s in pinned])
    return bins


def group(stories: list[dict], target_minutes: float, mode: str = "balanced",
          pinned: list[dict] | None = None) -> list[list[dict]]:
    if mode == "balanced":
        return group_balanced(stories, target_minutes, pinned)
    """Pack stories into episodes that land just under the target length."""
    budget = target_minutes * 60
    episodes: list[list[dict]] = []
    current: list[dict] = []
    for st in stories:
        trial = current + [st]
        overhead = episode_overhead(
            len(trial), sum(1 for x in trial if x["comments"] >= 1))
        total = sum(x["narration"] for x in trial) + overhead
        if current and total > budget:
            episodes.append(current)
            current = [st]
        else:
            current = trial
    if current:
        episodes.append(current)
    return episodes


# shortstory1 cross-posts every story to five subreddits, so the raw post list is
# ~5x the real story count. Collapse by normalised title, keeping the
# representative from the most on-brand subreddit first.
SUB_PREFERENCE = [
    "creepypasta", "horrorstories", "TalesFromTheCreeps", "Dreading",
    "microhorrorstories", "u_shortstory1", "conversetoyourself",
    "youwillalldieoneday",
]


def _norm_title(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(t).lower()).strip()


def body_fingerprint(text: str, words: int = 120) -> str:
    """Stable fingerprint of a post's opening, used to spot cross-posts.

    Cross-posts of one story get retitled per subreddit ("I am employed to kill people that
    don't know how to cook!" vs "...who don't know how to cook"), so a title key misses them and
    the same story lands in two or three episodes. The first 120 normalised words of the body
    are identical across every copy, so they are the reliable key.
    """
    return " ".join(re.sub(r"[^a-z0-9]+", " ", str(text).lower()).split()[:words])


def dedupe_by_title(stories: list[dict]) -> tuple[list[dict], int]:
    """Collapse cross-posts of one story, keeping the FULLEST copy.

    Keys on the body fingerprint when the caller supplied one, and falls back to the normalised
    title. Between copies of the same story the longest body wins - a truncated cross-post must
    never displace the full text (that is what put 240-word prefixes next to 424-word stories).
    """
    def rank(s: str) -> int:
        try:
            return SUB_PREFERENCE.index(s)
        except ValueError:
            return len(SUB_PREFERENCE)

    best: dict[str, dict] = {}
    for st in stories:
        key = st.get("fingerprint") or _norm_title(st["title"])
        cur = best.get(key)
        if cur is None:
            best[key] = st
            continue
        # Prefer the longest body; break ties on subreddit preference.
        if st.get("words", 0) > cur.get("words", 0):
            best[key] = st
        elif st.get("words", 0) == cur.get("words", 0) and rank(st["subreddit"]) < rank(cur["subreddit"]):
            best[key] = st
    kept = list(best.values())
    kept.sort(key=lambda s: s.get("created_utc", 0))
    return order_episode_parts(kept), len(stories) - len(kept)


def fetch_author_posts(author: str, max_pages: int = 12) -> list[dict]:
    """Every self-post by an author, newest first (Arctic Shift, paginated).

    Used when a single author has far more material than one episode should
    carry: the search endpoint returns selftext directly, so no temp scrape is
    needed to measure length.
    """
    import subprocess
    posts: list[dict] = []
    before = None
    seen: set[str] = set()
    for _ in range(max_pages):
        url = (f"https://arctic-shift.photon-reddit.com/api/posts/search"
               f"?author={author}&limit=100&sort=desc")
        if before:
            url += f"&before={before}"
        raw = subprocess.check_output(["curl", "-sS", "--fail", "--max-time", "90", url])
        batch = json.loads(raw).get("data", []) or []
        if not batch:
            break
        new = [p for p in batch if p.get("id") not in seen]
        if not new:
            break
        for p in new:
            seen.add(p.get("id"))
        posts.extend(new)
        before = min(int(p.get("created_utc", 0)) - 1 for p in new)
    return posts


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", action="append", default=[])
    ap.add_argument("--urls-file", type=str, default=None)
    ap.add_argument("--author", type=str, default=None,
                    help="plan across EVERY self-post by this author (Arctic Shift)")
    ap.add_argument("--min-words", type=int, default=40,
                    help="skip posts shorter than this (stubs/announcements)")
    ap.add_argument("--subreddits", type=str, default=None,
                    help="comma-separated allowlist; non-story subs (film industry, "
                         "AMA, AskDocs...) otherwise pollute the plan")
    ap.add_argument("--pin-first", action="append", default=[],
                    help="URL(s) forced into episode 1 (in the order given), before "
                         "the chronological remainder is packed")
    ap.add_argument("--target-minutes", type=float, default=60.0)
    ap.add_argument("--keep-temp", action="store_true")
    ap.add_argument("--json", type=str, default=None, help="write the plan to this path")
    args = ap.parse_args()

    if args.author:
        pinned_stories: list[dict] = []
        raw = fetch_author_posts(args.author)
        stories = []
        for p in raw:
            text = p.get("selftext") or ""
            w = words_of(text)
            if not p.get("is_self") or w < args.min_words:
                continue
            url = "https://www.reddit.com" + (p.get("permalink") or "")
            stories.append({
                "url": url,
                "id": p.get("id"),
                "title": p.get("title", ""),
                "author": p.get("author", ""),
                "subreddit": p.get("subreddit", ""),
                "words": w,
                "comments": int(p.get("num_comments") or 0),
                "narration": w * SECONDS_PER_WORD,
                "created_utc": int(p.get("created_utc") or 0),
                "fingerprint": body_fingerprint(text),
            })
        print(f"fetched {len(raw)} posts by {args.author}; "
              f"{len(stories)} usable self-posts (>={args.min_words} words)")
        if args.subreddits:
            allow = {s.strip().lower() for s in args.subreddits.split(",") if s.strip()}
            before = len(stories)
            stories = [s for s in stories if s["subreddit"].lower() in allow]
            print(f"subreddit allowlist: -{before - len(stories)} -> {len(stories)}")
        stories, dropped = dedupe_by_title(stories)
        print(f"deduped cross-posts: -{dropped} -> {len(stories)} unique stories")
        if args.pin_first:
            pinned = []
            for u in args.pin_first:
                try:
                    st = scrape(u)
                except Exception as exc:
                    print(f"PIN FAILED {u}: {exc}")
                    continue
                st["narration"] = st["words"] * SECONDS_PER_WORD
                pinned.append(st)
            if pinned:
                pinnorm = {_norm_title(s["title"]) for s in pinned}
                stories = [s for s in stories if _norm_title(s["title"]) not in pinnorm]
                pinned_stories = pinned
                print(f"pinned into episode 1: "
                      f"{', '.join(s['title'][:44] for s in pinned)}")

    if not args.author:
        urls = list(args.url)
        if args.urls_file:
            for line in Path(args.urls_file).read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    m = re.search(r"https?://\S+", line)
                    if m:
                        urls.append(m.group(0))
        if not urls:
            print("no URLs given")
            return 1
        stories = []
        for u in urls:
            try:
                st = scrape(u)
            except Exception as exc:
                print(f"FAILED {u}: {exc}")
                continue
            st["narration"] = st["words"] * SECONDS_PER_WORD
            stories.append(st)
            print(f"  {st['subreddit']:18} {st['words']:>7,} words  "
                  f"~{fmt(st['narration'])}  {st['title'][:58]}")

    if not stories:
        print("nothing scraped")
        return 1

    total_words = sum(s["words"] for s in stories)
    total_narr = sum(s["narration"] for s in stories)
    print(f"\n{len(stories)} stories, {total_words:,} words, "
          f"narration ~{fmt(total_narr)}")

    eps = group(stories, args.target_minutes, pinned=pinned_stories)
    print(f"\n=== suggested split: {len(eps)} episodes "
          f"(target {args.target_minutes:g} min) ===")
    plan = []
    for i, ep in enumerate(eps, 1):
        narr = sum(s["narration"] for s in ep)
        over = episode_overhead(len(ep), sum(1 for s in ep if s["comments"] >= 1))
        print(f"\nEP{i}: {len(ep)} stories | narration ~{fmt(narr)} | "
              f"+overhead ~{fmt(over)} | total ~{fmt(narr + over)}")
        for s in ep:
            print(f"   - {s['author']} | {s['title']} | {s['words']:,} words "
                  f"~{fmt(s['narration'])} | {s['url']}")
        plan.append({
            "episode": i,
            "stories": len(ep),
            "narration_seconds": round(narr, 1),
            "total_seconds": round(narr + over, 1),
            "items": [{k: s[k] for k in ("author", "title", "subreddit", "words", "url")}
                      for s in ep],
        })

    if args.json:
        Path(args.json).write_text(json.dumps(plan, indent=2), encoding="utf-8")
        print(f"\nplan written to {args.json}")

    if not args.keep_temp and TMP_SCRAPE.exists():
        shutil.rmtree(TMP_SCRAPE, ignore_errors=True)
        print(f"temp scrapes deleted ({TMP_SCRAPE})")
    elif args.keep_temp:
        print(f"temp scrapes kept at {TMP_SCRAPE}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
