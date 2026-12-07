#!/usr/bin/env python3
"""Detect "recovered / leaked document" stories in the backlog and stage a themed episode.

Reads the queue BACKLOG section, fetches each story's body, scores it for
found-document framing, groups the matches into ~1h themed episodes, and writes a
review report. NOTHING is written to the main queue: this stages a proposal.

    python python/theme_episodes.py            # report only
    python python/theme_episodes.py --json     # machine-readable
"""
from __future__ import annotations
import argparse, json, re, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import queue_admin as QA  # noqa: E402
import video_types as VT  # noqa: E402

BODY_CACHE = ROOT / "cache" / "story_bodies.json"


def _load_bodies(ids: list[str]) -> dict:
    """Story bodies, cached on disk so re-runs do not re-hit the archive."""
    cache = {}
    if BODY_CACHE.exists():
        try:
            cache = json.loads(BODY_CACHE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            cache = {}
    missing = [i for i in ids if i not in cache]
    for n in range(0, len(missing), 40):
        chunk = missing[n:n + 40]
        got = QA._fetch_posts(chunk)
        for pid in chunk:
            cache[pid] = (got.get(pid) or {}).get("selftext") or ""
    BODY_CACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    return cache

CACHE = ROOT / "cache"
NAR_MIN = 0.4            # seconds of narration per word (pipeline constant)
EPISODE_SECONDS = 3600.0  # ~1h target

# Distinct framing signals. Each hit is a separate signal; the label is what a
# viewer would see as the "document type" on screen.
SIGNALS = [
    ("case file", r"\bcase\s*(?:file|no\.?|number|#|\d)"),
    ("incident report", r"\bincident\s*report\b|\breport\s*no\.?\b"),
    ("police report", r"\bpolice\s*report\b|\bstatement\s*(?:of|taken)\b|\bwitness\s*statement\b"),
    ("recovered", r"\brecovered\b|\brecover(?:y|ed)\s+(?:from|of)\b"),
    ("leaked", r"\bleak(?:ed|s)?\b|\bdeclassified\b|\bclassified\b|\bfoia\b"),
    ("archive", r"\barchive[sd]?\b|\brepository\b|\bregistry\b|\bvault\b"),
    ("transcript", r"\btranscript\b|\btranscrib(?:e|ed|ing)\b|\binterrogat\w+\b"),
    ("recording", r"\brecording\b|\btape[s]?\b|\baudio\s*log\b|\btransmission\b"),
    ("file number", r"\bfile\s*(?:no\.?|number|#|\d)|\bfile\s*\d+\.\d+\b"),
    ("subject", r"\bsubject\s*(?:#|no\.?|\d|:)|\[\s*subject\b"),
    ("autopsy", r"\bautops(?:y|ies)\b|\bcoroner\b|\bpost[- ]mortem\b|\bmorgue\b"),
    ("clinical", r"\bpatient\b|\bclinical\b|\bfacility\b|\bspecimen\b|\bward\b"),
    ("site log", r"\bsite\s*log\b|\bdispatch\b|\bnow\s*log\b|\bblack\s*box\b|\bmanifest\b"),
    ("dated", r"\b\d{1,2}/\d{1,2}/\d{2,4}\b|\b\d{4}-\d{2}-\d{2}\b"),
    ("paged", r"\bpage\s*\d+\s*of\s*\d+|\bentry\s*\d+|\bpart\s*\d+\s*of\s*\d+"),
    ("scp", r"\bSCP-\d+\b|\bcontainment\b|\bobject\s*class\b"),
    ("footage", r"\bbody\s*cam\b|\bdash\s*cam\b|\bcctv\b|\bfound\s*footage\b|\bfoo(?:tage)?\s*archive\b"),
    ("expedition", r"\bexpedition\b|\bresearch\s*(?:log|station)\b|\bexpedition\s*log\b"),
]
COMPILED = [(name, re.compile(rx, re.I)) for name, rx in SIGNALS]

STRONG = {"case file", "incident report", "recovered", "leaked", "file number",
          "paged", "scp", "site log", "autopsy", "transcript"}


def score(title: str, body: str) -> dict:
    text = f"{title}\n{body}"
    hits = [name for name, rx in COMPILED if rx.search(text)]
    strong = [h for h in hits if h in STRONG]
    # A story reads as a found document when it carries several independent
    # framing signals, or a couple including a strong one.
    if len(hits) >= 4 or (len(strong) >= 2) or (strong and len(hits) >= 3):
        tier = "strong"
    elif len(hits) >= 3 or strong:
        tier = "possible"
    else:
        tier = "no"
    return {"tier": tier, "signals": hits, "strong": strong, "signal_count": len(hits)}


def group(items: list[dict], target_seconds: float = EPISODE_SECONDS) -> list[list[dict]]:
    """Greedy pack, biggest first, into ~1h themed episodes. Keeps multipart stories together."""
    groups, cur, cur_s = [], [], 0.0
    for it in sorted(items, key=lambda x: -x["words"]):
        secs = it["words"] * NAR_MIN
        if cur and cur_s + secs > target_seconds:
            groups.append(cur); cur, cur_s = [], 0.0
        cur.append(it); cur_s += secs
    if cur:
        groups.append(cur)
    return groups


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--target-minutes", type=int, default=60)
    args = ap.parse_args()

    backlog = QA.load_backlog_items()["reddit_stories_submitted"]
    ids = []
    for it in backlog:
        m = re.search(r"/comments/([a-z0-9]+)", str(it.get("url") or ""), re.I)
        if m:
            it["post_id"] = m.group(1); ids.append(m.group(1))
    bodies = _load_bodies(ids)

    for it in backlog:
        body = bodies.get(it.get("post_id") or "", "")
        it["video_type"] = VT.classify(it, body)
        it["type_label"] = VT.type_of(it["video_type"])["label"]
        sc = score(it["title"], body)
        it.update(sc)

    by_type: dict[str, list[dict]] = {}
    for it in backlog:
        by_type.setdefault(it["video_type"], []).append(it)
    strong = [x for x in backlog if x["tier"] == "strong"]
    possible = [x for x in backlog if x["tier"] == "possible"]
    groups = group(strong, args.target_minutes * 60.0)

    report = {
        "backlog_total": len(backlog),
        "bodies_fetched": len(bodies),
        "strong": len(strong),
        "possible": len(possible),
        "themed_episodes": [
            {
                "story_count": len(g),
                "narration": round(sum(x["words"] for x in g) * NAR_MIN),
                "stories": [{k: x.get(k) for k in
                             ("author", "title", "url", "words", "signals", "tier")} for x in g],
            } for g in groups
        ],
        "possible_pool": [{k: x.get(k) for k in ("author", "title", "url", "words", "signals", "tier")}
                          for x in possible],
        "by_video_type": {
            t: {"label": VT.type_of(t)["label"], "count": len(v),
                "words": sum(x["words"] for x in v),
                "minutes": round(sum(x["words"] for x in v) * NAR_MIN / 60)}
            for t, v in sorted(by_type.items(), key=lambda kv: -len(kv[1]))
        },
        "intro_plan": {t: VT.intro_for(t, story_count=len(v))
                       for t, v in by_type.items() if len(v) >= 3},
    }
    tmp = CACHE / "theme_recovered_files.json"
    tmp.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False)[:6000]); return 0

    print(f"backlog {report['backlog_total']} | bodies fetched {report['bodies_fetched']} | "
          f"STRONG {report['strong']} | POSSIBLE {report['possible']}")
    for n, g in enumerate(groups, 1):
        print(f"\nTHEMED EPISODE {n} - {len(g)} stories, "
              f"{sum(x['words'] for x in g):,} words "
              f"(~{sum(x['words'] for x in g) * NAR_MIN / 60:.0f} min narration)")
        for x in sorted(g, key=lambda z: -z["words"]):
            print(f"   {x['words']:>5}w | {', '.join(x['signals'][:5]):<46} | {x['title'][:56]}")
    print("\n--- video types in the backlog ---")
    for t, v in sorted(by_type.items(), key=lambda kv: -len(kv[1])):
        mins = round(sum(x["words"] for x in v) * NAR_MIN / 60)
        print(f"  {VT.type_of(t)['label']:<18} {len(v):>3} stories  ~{mins:>4} min  ({t})")
    print(f"\nreport -> {tmp.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
