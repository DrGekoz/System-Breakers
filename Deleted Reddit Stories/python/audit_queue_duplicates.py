#!/usr/bin/env python
"""Audit the episode queue for repeated stories (cross-posts of the same story).

`plan_episode_grouping.dedupe_by_title` collapses cross-posts by normalised title, which misses
the near-duplicate titles shortstory1 uses per subreddit ("I am employed to kill people that
don't know how to cook!" vs "...who don't know how to cook"). The queue therefore carries the
same story in two or three episodes, and sometimes a TRUNCATED copy next to the full one.

This tool groups queued stories by their actual body text and writes a plan:

  * `upgrades`  - the earliest queued copy is a strict prefix of a longer copy: the episode keeps
                  its slot but must carry the FULL version (Joe's "replace with the full version").
  * `removals`  - later copies of a story that is already queued elsewhere.

Read-only: nothing is modified. Output: `cache/queue_dedupe_plan.json`.

    python python/audit_queue_duplicates.py --from 16 --to 37
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import episode_queue  # noqa: E402
from rebuild_queue_dedupe import group_duplicates  # noqa: E402

BODIES = ROOT / "cache" / "reddit_bodies_all.json"
PLAN = ROOT / "cache" / "queue_dedupe_plan.json"
FULL_CACHE = ROOT / "cache" / "queue_bodies_full.json"


def _curl(url: str) -> dict:
    raw = subprocess.run(["curl", "-sS", "--fail", "--max-time", "60", "-A", "Mozilla/5.0", url],
                         capture_output=True, text=True, timeout=120).stdout
    return json.loads(raw)


def _title_key(t: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", str(t).lower()).strip()


_WORD_SPLIT = re.compile(r"[^a-z0-9]+")


def _title_tokens(t: str, limit: int = 14) -> frozenset[str]:
    return frozenset(_WORD_SPLIT.split(str(t).lower())) - {""}


def _title_overlap(a: str, b: str) -> float:
    """Jaccard overlap of the two titles' word sets.

    Cheap on purpose: the condensed-retelling pass compares every ungrouped story against every
    candidate representative, and SequenceMatcher made that quadratic step take minutes
    (4-5 ms per pair) with no benefit over a token overlap.
    """
    ta, tb = _title_tokens(a), _title_tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", (text or "").lower())).strip()


def load_bodies(ids: list[str]) -> dict[str, str]:
    out = {}
    if BODIES.exists():
        out.update({k: (v or {}).get("body") or "" for k, v in
                    json.loads(BODIES.read_text(encoding="utf-8")).items()})
    cache = json.loads(FULL_CACHE.read_text(encoding="utf-8")) if FULL_CACHE.exists() else {}
    missing = [i for i in ids if not (out.get(i) or cache.get(i))]
    for chunk in [missing[i:i + 20] for i in range(0, len(missing), 20)]:
        if not chunk:
            continue
        data = _curl("https://arctic-shift.photon-reddit.com/api/posts/ids?ids=" + ",".join(chunk)).get("data", [])
        for p in data:
            cache[p["id"]] = p.get("selftext") or ""
        print(f"[fetch] {len(chunk)} bodies", flush=True)
    FULL_CACHE.write_text(json.dumps(cache), encoding="utf-8")
    for i in ids:
        if not out.get(i):
            out[i] = cache.get(i, "")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="start", type=int, default=16)
    ap.add_argument("--to", dest="end", type=int, default=37)
    args = ap.parse_args()

    queue = episode_queue.load()
    items = []
    for ep in sorted(queue):
        if ep < args.start or ep > args.end:
            continue
        for idx, it in enumerate(queue[ep], 1):
            m = re.search(r"/comments/([a-z0-9]+)", it.get("url") or "")
            items.append({"episode": ep, "index": idx, "id": m.group(1) if m else "",
                          "url": it.get("url"), "title": it["title"], "author": it["author"],
                          "subreddit": re.search(r"/r/([^/]+)/", it.get("url") or "").group(1)
                          if re.search(r"/r/([^/]+)/", it.get("url") or "") else "",
                          "words": it["words"], "local": it.get("local", "")})

    bodies = load_bodies([i["id"] for i in items if i["id"]])
    for it in items:
        it["body"] = bodies.get(it["id"], "")

    # Shared detector with python/rebuild_queue_dedupe.py so the audit and the rebuild can
    # never disagree: identical cross-posts, truncated copies and condensed retellings.
    rel_groups = group_duplicates(items)
    variant_groups: list[list[dict]] = []

    removals, upgrades = [], []
    for g in rel_groups + variant_groups:
        g.sort(key=lambda x: (x["episode"], x["index"]))
        longest = max(g, key=lambda x: len(norm(x["body"])))
        keep = g[0]
        lw = norm(longest["body"]).split()
        kw = norm(keep["body"]).split()
        relation = "identical" if longest is keep else (
            "prefix" if lw[:len(kw)] == kw else "retelling")
        if longest is not keep:
            upgrades.append({
                "episode": keep["episode"], "index": keep["index"], "from_id": keep["id"],
                "to_id": longest["id"], "from_words": keep["words"], "to_words": longest["words"],
                "relation": relation, "title": keep["title"][:90],
                "to_url": longest["url"], "to_author": longest["author"],
            })
        for x in g:
            if x is keep or x is longest:
                continue
            removals.append({
                "episode": x["episode"], "index": x["index"], "id": x["id"],
                "words": x["words"], "title": x["title"][:90],
                "duplicate_of": longest["id"], "kept_in_episode": keep["episode"],
                "relation": relation,
            })

    plan = {
        "episodes": f"{args.start}-{args.end}",
        "stories": len(items),
        "stories_without_body": sum(1 for i in items if not i["body"]),
        "duplicate_groups": len(rel_groups),
        "variant_groups": len(variant_groups),
        "stories_in_duplicate_groups": sum(len(g) for g in rel_groups),
        "upgrades": upgrades,
        "removals": removals,
        "removable_stories": len(removals),
        "words_removable": sum(r["words"] for r in removals),
    }
    PLAN.write_text(json.dumps(plan, indent=1, ensure_ascii=False), encoding="utf-8")

    print(f"scanned {plan['stories']} stories in EP{args.start}-{args.end} "
          f"({plan['stories_without_body']} without body text)")
    print(f"duplicate groups: {plan['duplicate_groups']} "
          f"covering {plan['stories_in_duplicate_groups']} stories")
    print(f"truncated copies to upgrade in place: {len(upgrades)}")
    print(f"duplicate copies to remove: {len(removals)} "
          f"({plan['words_removable']:,} words, ~{plan['words_removable'] * 0.4 / 60:.0f} min)")
    print("\n-- upgrades (earliest slot keeps its place but must carry the full text) --")
    all_groups = rel_groups + variant_groups
    for u in upgrades:
        allg = next((x for x in all_groups if any(y["id"] == u["from_id"] for y in x)), [])
        print(f"  EP{u['episode']} #{u['index']} {u['from_words']}w [{u['from_id']}] -> "
              f"{u['to_words']}w [{u['to_id']}] ({u['relation']}) {u['title'][:60]}")
        print("      group: " + " | ".join(
            f"EP{x['episode']}#{x['index']}({x['words']}w)" for x in allg))
    print("\n-- removal count per episode --")
    per = defaultdict(int)
    for r in removals:
        per[r["episode"]] += 1
    for ep in sorted(per):
        print(f"  EP{ep}: -{per[ep]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
