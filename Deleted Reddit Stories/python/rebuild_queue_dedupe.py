#!/usr/bin/env python
"""Rebuild the Deleted Reddit Stories queue for episodes 16+ from the corrected source list.

Three corrections, all in one rebuild:

1. **Full versions win.** Where a queued copy of a story is a shorter version (truncated
   prefix or a condensed retelling) of a copy queued elsewhere, the slot keeps its place but
   carries the FULL text (`--` the author's own "Read full story here" case).
2. **No story twice.** Stories already produced in EP13-EP15 are protected; a later copy of a
   protected story is dropped. Duplicate copies inside EP16+ collapse to the fullest copy at
   the earliest slot. Detection fingerprints the body (first 120 normalised words) plus a
   title-overlap retelling pass, because cross-posts are retitled per subreddit.
3. **Re-packed.** The surviving stories are packed sequentially to `--target-minutes` of
   narration (the shipped queue's own budget: ~55 min narration, ~66 min estimated total),
   numbered from 16.

EP13-EP15 blocks are left byte-identical (they are produced / in production).

    python python/rebuild_queue_dedupe.py --dry-run
    python python/rebuild_queue_dedupe.py --apply
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(HERE))
import refactor_queue_fullstory as RQ  # noqa: E402
from queue_order import order_episode_parts  # noqa: E402

QUEUE = ROOT / "cache" / "Episode Queue.txt"
BODIES = ROOT / "cache" / "queue_bodies_full.json"
BODIES_ALL = ROOT / "cache" / "reddit_bodies_all.json"
REPORT = ROOT / "cache" / "queue_refactor_report.json"
SECONDS_PER_WORD = 0.4
FIRST_REBUILT_EPISODE = 16
DEFAULT_TARGET_MINUTES = 55.0      # narration budget per episode (matches the shipped queue)

_WORD_SPLIT = re.compile(r"[^a-z0-9]+")


def norm(text: str) -> str:
    return " ".join(_WORD_SPLIT.split(str(text or "").lower()))


def title_overlap(a: str, b: str) -> float:
    ta = {t for t in _WORD_SPLIT.split(str(a).lower()) if t}
    tb = {t for t in _WORD_SPLIT.split(str(b).lower()) if t}
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def load_bodies() -> dict[str, str]:
    out: dict[str, str] = {}
    for path in (BODIES_ALL, BODIES):
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
            for k, v in data.items():
                body = v.get("body") if isinstance(v, dict) else v
                if body and not out.get(k):
                    out[k] = body
    return out


POST_META = ROOT / "cache" / "queue_post_meta.json"


def load_post_meta(ids: list[str]) -> dict[str, dict]:
    """created_utc per post id, cached. Needed to order each packed episode chronologically."""
    cache = json.loads(POST_META.read_text(encoding="utf-8")) if POST_META.exists() else {}
    missing = [i for i in dict.fromkeys(ids) if i not in cache]
    for chunk in [missing[i:i + 20] for i in range(0, len(missing), 20)]:
        raw = subprocess.run(["curl", "-sS", "--fail", "--max-time", "60", "-A", "Mozilla/5.0",
                              "https://arctic-shift.photon-reddit.com/api/posts/ids?ids=" + ",".join(chunk)],
                             capture_output=True, text=True, timeout=180).stdout
        for p in json.loads(raw).get("data", []):
            cache[p["id"]] = {"created_utc": p.get("created_utc"), "subreddit": p.get("subreddit")}
        print(f"[meta] fetched {len(chunk)} posts", flush=True)
    if missing:
        POST_META.write_text(json.dumps(cache), encoding="utf-8")
    return cache


def _tokens(text: str) -> list[str]:
    return [t for t in _WORD_SPLIT.split(str(text or "").lower()) if t]


def _jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def pair_relation(a: dict, b: dict) -> str | None:
    """How two queued items relate when they are the SAME story (else None).

    shortstory1 re-posts one story to several subreddits and edits as he goes, so the copies
    differ in three ways and all three have to be caught:
      identical - same body text, retitled per subreddit;
      prefix    - a truncated copy of the longer text;
      retelling - the same story rewritten shorter/longer ("...have been shrunken down to size"
                  vs "...have been reduced in size"), which keeps the OPENING title words and the
                  first sentences of the body but not enough of them for a title Jaccard.
    Expects the `_norm_body`/`_body_words`/`_body_set`/`_title_words`/`_title_set` keys that
    `group_duplicates()` prepares.
    """
    lo, hi = sorted((a["words"], b["words"]))
    if not lo:
        return None
    na, nb = a["_norm_body"], b["_norm_body"]
    if na and nb:
        if na == nb or na[:300] == nb[:300]:
            return "identical"
        wa, wb = a["_body_words"], b["_body_words"]
        short, long_ = (wa, wb) if len(wa) <= len(wb) else (wb, wa)
        if short and long_[:len(short)] == short:
            return "prefix"
    if hi / lo < 1.25:
        return None
    ta, tb = a["_title_words"], b["_title_words"]
    if len(ta) >= 5 and len(tb) >= 5 and ta[:6] == tb[:6]:
        return "retelling"
    if _jaccard(a["_title_set"], b["_title_set"]) >= 0.6:
        return "retelling"
    if na and nb and _jaccard(a["_body_set"], b["_body_set"]) >= 0.5:
        return "retelling"
    return None


def group_duplicates(slots: list[dict]) -> list[list[dict]]:
    """Union-find every group of slots that turn out to be the same story."""
    prepared = [s for s in slots if s["episode"] >= 13]
    for s in prepared:
        s["_norm_body"] = norm(s["body"])
        s["_body_words"] = s["_norm_body"].split()
        s["_body_set"] = set(s["_body_words"])
        s["_title_words"] = _tokens(s["title"])
        s["_title_set"] = set(s["_title_words"])
    parent = list(range(len(prepared)))

    def find(x: int) -> int:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for i in range(len(prepared)):
        for j in range(i + 1, len(prepared)):
            if pair_relation(prepared[i], prepared[j]):
                ri, rj = find(i), find(j)
                if ri != rj:
                    parent[rj] = ri
    grouped: dict[int, list[dict]] = defaultdict(list)
    for k, s in enumerate(prepared):
        grouped[find(k)].append(s)
    return [g for g in grouped.values() if len(g) > 1]


def build_slots(queue: dict[int, list[dict]], bodies: dict[str, str]) -> tuple[list[dict], list[dict]]:
    """Return (surviving slots, drop records).

    A slot is a surviving queue position carrying the FULLEST text of that story.
    """
    slots = []
    for ep in sorted(queue):
        for idx, it in enumerate(queue[ep], 1):
            m = re.search(r"/comments/([a-z0-9]+)", it.get("url") or "")
            pid = m.group(1) if m else ""
            slots.append({"episode": ep, "index": idx, "id": pid, "url": it.get("url", ""),
                          "author": it["author"], "title": it["title"], "words": it["words"],
                          "local": it.get("local", ""), "body": bodies.get(pid, "")})

    # 0. Explicit decisions from refactor_queue_fullstory.EDITS (the "Read the full story here"
    # comment notes and other manually verified cases).
    edits = {e["id"]: e for e in RQ.EDITS}
    drops: list[dict] = []
    kept: list[dict] = []
    for s in slots:
        e = edits.get(s["id"])
        if not e or s["episode"] < FIRST_REBUILT_EPISODE:
            kept.append(s)
            continue
        if e["action"] == "remove":
            drops.append({"slot": s, "reason": e["reason"], "manual": True})
            continue
        if e["action"] == "replace":
            drops.append({"slot": s, "replaced_by": {**s, **e["replace_with"]},
                          "relation": "manual", "reason": e["reason"]})
            s = {**s, **e["replace_with"]}
        kept.append(s)
    slots = kept

    # Every way a story can be queued twice: identical cross-posts, truncated copies and
    # condensed/lengthened retellings (see pair_relation()).
    dup_groups = group_duplicates(slots)

    for g in dup_groups:
        g.sort(key=lambda s: (s["episode"], s["index"]))
        full = max(g, key=lambda s: s["words"])
        # Protected: a produced episode (13-15) owns the story - drop every later copy.
        protected = [s for s in g if s["episode"] < FIRST_REBUILT_EPISODE]
        if protected:
            keeper = protected[0]
            for s in g:
                if s["episode"] >= FIRST_REBUILT_EPISODE:
                    drops.append({"slot": s, "reason": "already used in EP%d" % keeper["episode"],
                                  "duplicate_of": keeper["id"], "kept_in_episode": keeper["episode"],
                                  "relation": "identical" if norm(s["body"]) == norm(keeper["body"]) else "variant"})
            continue
        keep = g[0]
        lw, kw = norm(full["body"]).split(), norm(keep["body"]).split()
        relation = "identical" if full is keep else ("prefix" if lw[:len(kw)] == kw else "retelling")
        if full is not keep:
            drops.append({"slot": keep, "replaced_by": full, "relation": relation,
                          "reason": f"full version ({full['words']}w) of a {keep['words']}w copy"})
        for s in g:
            if s is keep:
                continue
            if s is full:
                # The full copy's TEXT now lives at the earliest slot, so this separate
                # occurrence has to go - otherwise the story is queued twice.
                drops.append({"slot": s,
                              "reason": f"merged into EP{keep['episode']} #{keep['index']} "
                                        f"({keep['words']}w copy upgraded to {full['words']}w)",
                              "duplicate_of": keep["id"], "kept_in_episode": keep["episode"],
                              "relation": relation})
                continue
            drops.append({"slot": s, "reason": f"duplicate of [{keep['id']}] kept in EP{keep['episode']}",
                          "duplicate_of": keep["id"], "kept_in_episode": keep["episode"],
                          "relation": relation})
    return slots, drops


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--target-minutes", type=float, default=DEFAULT_TARGET_MINUTES)
    args = ap.parse_args()

    raw = QUEUE.read_bytes()
    newline = "\r\n" if b"\r\n" in raw else "\n"
    text = raw.decode("utf-8").replace("\r\n", "\n")
    preamble, episodes = RQ.parse(text)
    queue = {ep: items for ep, items in episodes}

    bodies = load_bodies()
    slots, drops = build_slots(queue, bodies)
    meta = load_post_meta([s["id"] for s in slots if s["id"]])

    dropped_ids = {id(d["slot"]) for d in drops if "replaced_by" not in d}
    replaced = {id(d["slot"]): d["replaced_by"] for d in drops if "replaced_by" in d}

    survivors: list[dict] = []
    for s in slots:
        if s["episode"] < FIRST_REBUILT_EPISODE:
            continue
        if id(s) in dropped_ids:
            continue
        if id(s) in replaced:
            full = replaced[id(s)]
            s = {**s, "author": full["author"], "title": full["title"],
                 "url": full["url"], "words": full["words"], "upgraded_from": s["id"]}
        s["created_utc"] = int((meta.get(s["id"]) or {}).get("created_utc") or 0)
        survivors.append(s)

    # Balanced packing: longest story first into the emptiest bin, matching
    # plan_episode_grouping.group_balanced (which is how the shipped queue was built), so a
    # 30-minute story cannot leave a stub episode at the end the way sequential packing does.
    budget = args.target_minutes * 60
    narration = [s["words"] * SECONDS_PER_WORD for s in survivors]
    n_bins = max(1, int(round(sum(narration) / budget)))
    packed: list[list[dict]] = [[] for _ in range(n_bins)]
    loads = [0.0] * n_bins
    for s, cost in sorted(zip(survivors, narration), key=lambda p: -p[1]):
        i = loads.index(min(loads))
        packed[i].append(s)
        loads[i] += cost
    for group in packed:
        # Keep narrative chronology. Descending timestamps put Part 5 before Part 1.
        group.sort(key=lambda s: s.get("created_utc", 0))
    packed = [order_episode_parts(g) for g in packed]
    packed = [g for g in packed if g]

    # Rebuild the queue text: EP13-15 stay byte-identical, 16+ is replaced.
    blocks = []
    for ep, items in episodes:
        if ep < FIRST_REBUILT_EPISODE:
            blocks.append(RQ.episode_header(ep, items) + "\n\n" +
                          "\n".join("\n".join(RQ.render_item(n, it)) for n, it in enumerate(items, 1)) + "\n")
    for n, group in enumerate(packed, FIRST_REBUILT_EPISODE):
        items = [{"author": s["author"], "title": s["title"], "url": s["url"], "local": "",
                  "words": s["words"]} for s in group]
        blocks.append(RQ.episode_header(n, items) + "\n\n" +
                      "\n".join("\n".join(RQ.render_item(i, it)) for i, it in enumerate(items, 1)) + "\n")
    new_text = preamble + "\n".join(blocks) + "\n"

    removed = [d for d in drops if "replaced_by" not in d]
    upgraded = [d for d in drops if "replaced_by" in d]
    summary = {
        "episodes_before": len([e for e, _ in episodes]),
        "episodes_after": len([e for e, _ in episodes if e < FIRST_REBUILT_EPISODE]) + len(packed),
        "episodes_rebuilt": [FIRST_REBUILT_EPISODE, FIRST_REBUILT_EPISODE + len(packed) - 1],
        "stories_before": sum(len(i) for e, i in episodes if e >= FIRST_REBUILT_EPISODE),
        "stories_after": len(survivors),
        "duplicates_removed": len(removed),
        "manual_full_version_removals": len([d for d in removed if d.get("manual")]),
        "slots_upgraded_to_full_version": len(upgraded),
        "words_removed": sum(d["slot"]["words"] for d in removed),
        "target_minutes": args.target_minutes,
    }

    print(json.dumps(summary, indent=1))
    print("\n-- first 12 drops --")
    for d in drops[:12]:
        s = d["slot"]
        print(f"  EP{s['episode']} #{s['index']} {s['words']}w [{s['id']}] {d['reason'][:80]}")
    print("\n-- new episode shape --")
    for n, group in enumerate(packed, FIRST_REBUILT_EPISODE):
        narr = sum(s["words"] for s in group) * SECONDS_PER_WORD
        est = narr + 147 + 28 * len(group)
        print(f"  EP{n}: {len(group):>2} stories | narration {int(narr // 60)}m {int(round(narr % 60)):02d}s "
              f"| est {int(est // 60)}m {int(round(est % 60)):02d}s")

    if not args.apply:
        print("\n(dry run - nothing written)")
        return 0

    backup = QUEUE.with_suffix(".txt.bak_pre_dedupe_refactor")
    if not backup.exists():
        shutil.copy2(QUEUE, backup)
    with open(QUEUE, "w", encoding="utf-8", newline="") as fh:
        fh.write(new_text.replace("\n", newline))
    def clean(slot: dict) -> dict:
        """Slots carry prepared token sets (`_body_set` ...) that json cannot encode."""
        return {k: v for k, v in slot.items() if not k.startswith("_")}

    REPORT.write_text(json.dumps({
        "summary": summary,
        "removed": [{"episode": d["slot"]["episode"], "index": d["slot"]["index"],
                     "id": d["slot"]["id"], "words": d["slot"]["words"],
                     "title": d["slot"]["title"],
                     **{k: (clean(v) if isinstance(v, dict) else v)
                        for k, v in d.items() if k != "slot"}}
                    for d in drops],
    }, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"\napplied. backup: {backup}\nreport: {REPORT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
