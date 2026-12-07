"""Audit-only title suggestions for already-published Reddit videos.

This utility shares the production title generator and routes all text inference
through the DRS-owned Gemma 4 server. It is dry-run only: previously published
video metadata is never modified.

    python python/retitle_reddit_videos.py --dry-run
    python python/retitle_reddit_videos.py --dry-run --only VIDEO_ID
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
PY = ROOT / "python"
DOCS = ROOT / "docs"
REPORT = DOCS / "retitle_report.json"

sys.path.insert(0, str(PY))


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


met = _load("met", PY / "make_episode_title.py")
uec = _load("uec", PY / "upload_episode_canonical.py")

from googleapiclient.discovery import build  # noqa: E402

FINAL_WINDOW = 1400  # characters of final-story narration fed to the model


def local_final_story() -> dict[str, str]:
    """Map {last story title (casefolded)} -> narration text, across all episodes."""
    out: dict[str, str] = {}
    for ep in sorted((ROOT / "episodes").glob("episode_0*")):
        if not ep.is_dir():
            continue
        stories = sorted(p for p in ep.glob("story_*.json") if "_comments" not in p.name)
        if not stories:
            continue
        try:
            meta = json.loads(stories[-1].read_text(encoding="utf-8"))
        except Exception:
            continue
        title = str(meta.get("title") or "").strip()
        if not title:
            continue
        text = ""
        t = ep / f"{stories[-1].stem}_transcript.txt"
        if t.exists():
            text = t.read_text(encoding="utf-8", errors="replace")[:FINAL_WINDOW]
        out.setdefault(title.casefold(), text or title)
    return out


def channel_titles(yt) -> set[str]:
    ch = yt.channels().list(part="contentDetails", mine=True).execute()
    uploads = ch["items"][0]["contentDetails"]["relatedPlaylists"]["uploads"]
    titles, token = set(), None
    while True:
        r = yt.playlistItems().list(part="snippet", playlistId=uploads,
                                    maxResults=50, pageToken=token).execute()
        for it in r["items"]:
            titles.add(re.sub(r"\s+", " ", it["snippet"]["title"]).strip().casefold())
        token = r.get("nextPageToken")
        if not token:
            break
    return titles


def _run(args) -> int:
    if not args.dry_run:
        raise SystemExit("retitle_reddit_videos is audit-only: published video metadata is never changed")
    cand_path = DOCS / "retitle_candidates.json"
    if not cand_path.exists():
        raise SystemExit(f"missing {cand_path}; build it first")
    cands = json.loads(cand_path.read_text(encoding="utf-8"))
    if args.only:
        cands = [c for c in cands if c["video_id"] == args.only]
    if args.skip:
        # An in-flight resumable upload re-writes the title from the episode's
        # metadata when it completes, so retitling it mid-upload is lost work.
        skip = {s.strip() for s in args.skip.split(",") if s.strip()}
        cands = [c for c in cands if c["video_id"] not in skip]
    if args.limit:
        cands = cands[: args.limit]

    yt = build("youtube", "v3", credentials=uec._creds(), cache_discovery=False)
    known = channel_titles(yt)
    locals_ = local_final_story()
    report, results = [], []

    for c in cands:
        vid = c["video_id"]
        final_title = (c.get("final_story") or "").strip()
        text = locals_.get(final_title.casefold(), "")
        if not text:
            text = final_title
        if not final_title:
            report.append({"video_id": vid, "status": "skipped",
                           "reason": "no final story found in the description"})
            print(f"[SKIP] {vid}: no final story")
            continue

        story_lines = [f"- FINAL: {final_title}", text[:FINAL_WINDOW]]
        pool: list[dict] = []
        for attempt in range(3):
            try:
                res = met.generate(ROOT / "episodes" / "episode_000", story_lines,
                                   max(1, int(c.get("sources") or 1)), "linked-real")
            except Exception as exc:
                print(f"[RETRY] {vid} attempt {attempt+1}: {exc}")
                continue
            new = [x for x in res["candidates"] if x["title"].casefold() not in known
                   and x["title"] not in [p["title"] for p in pool]]
            pool.extend(new)
            if len(pool) >= 3:
                break
        if not pool:
            report.append({"video_id": vid, "status": "failed",
                           "reason": "no candidate survived the quality and duplicate gates"})
            print(f"[FAIL] {vid}: no usable candidate")
            continue
        pick = max(pool, key=lambda x: x["total"])
        entry = {"video_id": vid, "sources": c.get("sources"),
                 "final_story": final_title, "before": c["title"],
                 "after": pick["title"], "score": pick["total"],
                 "scores": pick["scores"], "reason": pick["reason"]}
        if args.dry_run:
            entry["status"] = "dry-run"
            report.append(entry)
            print(f"[DRY] {vid}: {c['title'][:52]!r} -> {pick['title']!r}")
            continue

        cur = yt.videos().list(part="snippet", id=vid).execute()["items"][0]["snippet"]
        cur["title"] = pick["title"]
        yt.videos().update(part="snippet",
                           body={"id": vid, "snippet": {
                               k: cur[k] for k in
                               ("title", "description", "tags", "categoryId", "defaultLanguage",
                                "defaultAudioLanguage") if k in cur}}).execute()
        # YouTube's read-after-write is eventually consistent: an immediate
        # list() can still return the OLD title for ~30-60s and would report a
        # false verify failure. Wait, then re-read up to 3 times.
        back = ""
        for wait in (0, 20, 45):
            if wait:
                time.sleep(wait)
            back = yt.videos().list(part="snippet", id=vid).execute()["items"][0]["snippet"]["title"]
            if back == pick["title"]:
                break
        entry["status"] = "updated" if back == pick["title"] else "verify_failed"
        entry["verified_title"] = back
        known.add(pick["title"].casefold())
        report.append(entry)
        results.append(entry)
        print(f"[{'OK' if entry['status'] == 'updated' else 'VERIFY-FAIL'}] {vid}: {pick['title']}")

    REPORT.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    ok = sum(1 for r in report if r.get("status") in ("updated", "dry-run"))
    print(f"\n[RETITLE] {ok}/{len(report)} processed; report -> {REPORT}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit-only title suggestions for prior DRS uploads")
    parser.add_argument("--only", default=None, help="one video id")
    parser.add_argument("--skip", default=None, help="comma-separated video ids to skip")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()
    if not args.dry_run:
        raise SystemExit("This utility is dry-run only; published videos are never retrofitted.")
    from drs_runtime import model_session
    with model_session("llm"):
        return _run(args)


if __name__ == "__main__":
    raise SystemExit(main())
