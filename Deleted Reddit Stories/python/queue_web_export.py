#!/usr/bin/env python3
"""Export the DRS episode queue to queue.json for the live Netlify website.

Run by drs_master_discovery.py after every repack (and by the web
submission ingest worker). Writes queue.json into web-export/ which is
committed+pushed to DrGekoz/drs-story-queue by tools/push_queue_repo.py,
so the website updates WITHOUT redeploying Netlify (it fetches the raw
file from GitHub at runtime).

queue.json shape:
{
  "updated_at": iso,
  "last_published_episode": N,
  "last_published_date": iso date,
  "episodes": [{number, kind, theme, label, eta_date, stories:[{author,title,url,words,subreddit,parts,part_of_series}]}],
  "backlog_stories": [...same story shape...],
  "submissions": [pending/recent web submissions with status]
}
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = ROOT / "python"
WEB = ROOT / "web"
EXPORT_DIR = ROOT / "web-export"
CACHE = ROOT / "cache"
sys.path.insert(0, str(PY))

# ---- duration model (mirrors queue_admin.py exactly) ----
# NAR_MIN: seconds of spoken narration per word (~150 wpm).
# OVERHEAD_S: fixed intro + outro + music-bed per episode.
# PER_STORY_S: transitions + title cards per story.
NAR_MIN = 0.4
OVERHEAD_S = 147
PER_STORY_S = 28


def fmt_dur(seconds: float) -> str:
    """Human duration: '4m 12s' / '1h 3m'."""
    seconds = max(0, int(round(seconds)))
    m, s = divmod(seconds, 60)
    h, m = divmod(m, 60)
    if h:
        return f"{h}h {m}m"
    return f"{m}m {s:02d}s"

import episode_queue as EQ  # noqa: E402
import episode_state as ES  # noqa: E402


def estimate_synctoon_aux_words(episode: int, kind: str, theme: str, story_count: int, items: list[dict]) -> int:
    """Estimate non-story words from past segment transcripts, then conservative defaults."""
    samples = []
    ep_root = ROOT / "episodes"
    if ep_root.exists():
        for folder in ep_root.glob("episode_*"):
            if not folder.is_dir() or folder.name == f"episode_{episode:03d}":
                continue
            try:
                n = int(folder.name.split("_")[-1])
                sample_kind = EQ.episode_type(n)
                sample_theme = EQ.episode_theme(n)
            except Exception:
                continue
            if kind == "confessions_scraped":
                matches = sample_kind == "confessions_scraped"
            else:
                matches = sample_kind == kind and (not theme or not sample_theme or sample_theme == theme)
            if not matches:
                continue
            seg_dir = folder / "synctoon"
            if not seg_dir.exists():
                continue
            counts = {"comments": 0, "intro": 0, "outro": 0, "transitions": 0}
            for path in seg_dir.glob("**/*transcript*.txt"):
                name = path.name.lower()
                try:
                    words = len(re.findall(r"\b[\w'-]+\b", path.read_text(encoding="utf-8", errors="ignore")))
                except OSError:
                    continue
                if "comment" in name: counts["comments"] += words
                elif "intro" in name: counts["intro"] += words
                elif "outro" in name: counts["outro"] += words
                elif "transition" in name: counts["transitions"] += words
            if sum(counts.values()): samples.append(counts)
    if samples:
        import statistics
        def med(key):
            values = [s[key] for s in samples if s[key]]
            return int(statistics.median(values)) if values else 0
        intro, outro, transitions = med("intro"), med("outro"), med("transitions")
        comment_sample_count = sum(1 for s in samples if s["comments"])
        comment_words_each = med("comments") / max(1, comment_sample_count)
        expected_comments = min(5, max(0, story_count // 3))
        return intro + outro + transitions + int(comment_words_each * expected_comments)
    # Fallbacks informed by typical DRS spoken segment lengths.
    expected_comments = min(5, max(0, story_count // 3))
    return 95 + 65 + max(0, story_count - 1) * 28 + expected_comments * 110


def story_item(it: dict, episode_theme: str = "") -> dict:
    url = str(it.get("url") or "")
    # Multipart: parts carried as part URLs when the source list had them
    parts = it.get("parts") or []
    if isinstance(parts, str):
        parts = [parts]
    out = {
        "author": str(it.get("author") or ""),
        "title": str(it.get("title") or "").strip(),
        "url": url,
        "words": int(it.get("words") or 0),
        "subreddit": str(it.get("subreddit") or ""),
        "posted": int(it.get("posted") or 0),
        "est_narration_min": round(int(it.get("words") or 0) * NAR_MIN / 60, 1),
        "est_narration": fmt_dur(int(it.get("words") or 0) * NAR_MIN),
    }
    if parts:
        out["parts"] = [str(p) for p in parts]
    if it.get("part_of_series"):
        out["part_of_series"] = str(it["part_of_series"])
    if it.get("source"):
        out["source"] = str(it["source"])
    return out


def last_published() -> tuple[int, str]:
    """Last published episode number + its YouTube publish date, from the
    receipts and episode state registry."""
    import episode_state as ES
    published = sorted(
        (n for n, s in ES.all_states().items() if s == ES.PUBLISHED)
    )
    if not published:
        return 0, ""
    published = published[-1]
    stamp = ""
    if published:
        try:
            import published_stories as PS
            recs = PS.load_receipts()
            for n in reversed(range(1, published + 1)):
                r = recs.get(str(n)) or recs.get(n)
                if r:
                    stamp = str(r.get("uploaded_at") or r.get("published_at") or "")
                    if stamp:
                        break
        except Exception:
            stamp = ""
    return published, stamp[:10]


def completed_episodes() -> list[dict]:
    """Completed (published) episodes from the YouTube ledger
    (cache/completed_stories.json, built by published_stories.py
    from the channel's own video descriptions).

    Each row: {number, index, title, youtube_url, youtube_id,
    published_at, stories:[{author,title,url,subreddit,post_id}]}.

    Numbering (2026-10-15): docs/published_episodes.md is the
    AUTHORITATIVE episode->youtube-id map (generated from the
    per-episode receipts by queue_admin.py sync). We parse it
    for the real EP number of every published video, then join
    the ledger's story/author data by youtube id. A video that
    is in the ledger but not the log (or vice versa) is still
    listed - the log number wins when present, otherwise the
    video keeps its ledger order. The result is deduped by
    youtube id and returned newest-first.
    """
    ledger_path = CACHE / "completed_stories.json"
    if not ledger_path.exists():
        return []
    try:
        ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
    except Exception:
        return []

    # Authoritative EP number -> youtube id, from the
    # receipts-generated published log.
    pub_log = ROOT / "docs" / "published_episodes.md"
    log_map = {}  # youtube_id -> number
    if pub_log.exists():
        try:
            for line in pub_log.read_text(encoding="utf-8").splitlines():
                m = re.match(r"\|\s*EP(\d+)\s*\|\s*\[([^\]]+)\]", line)
                if m:
                    num = int(m.group(1))
                    vid = m.group(2).strip()
                    if vid:
                        log_map[vid] = num
        except Exception:
            pass

    # Dedupe the ledger by youtube id.
    seen = set()
    unique = []
    for v in ledger.get("videos") or []:
        vid = str(v.get("video_id") or "")
        if not vid or vid in seen:
            continue
        seen.add(vid)
        unique.append(v)

    by_id = {str(v.get("video_id") or ""): v for v in unique}
    all_vids = list({str(v.get("video_id") or "") for v in unique} | set(log_map.keys()))
    known = {vid: log_map[vid] for vid in all_vids if vid in log_map}

    def _pub_key(vid: str) -> tuple[str, str]:
        row = by_id.get(vid) or {}
        return (str(row.get("published_at") or ""), vid)

    # Sequential fallback for anything the log missed. This MUST be sorted:
    # iterating a set of strings changes order between interpreter runs, which
    # renumbered half the archive on every export (54 -> 53 -> ...) and made an
    # otherwise idempotent finalize produce a fresh commit each time.
    # Numbered chronologically from 1, skipping numbers the published log
    # already owns, so legacy videos do not get numbers above a newer episode.
    unknown = sorted((vid for vid in all_vids if vid not in known), key=_pub_key)
    used = set(known.values())
    next_num = 1
    for vid in unknown:
        while next_num in used:
            next_num += 1
        known[vid] = next_num
        used.add(next_num)
        next_num += 1

    rows = []
    for vid, num in sorted(known.items(), key=lambda kv: kv[1]):
        v = by_id.get(vid, {})
        stories = [{
            "author": s.get("author") or "",
            "title": s.get("title") or "",
            "url": s.get("url") or "",
            "subreddit": s.get("sub") or "",
            "post_id": s.get("post_id") or "",
        } for s in (v.get("stories") or [])]
        rows.append({
            "number": int(num),
            "index": int(num),
            "title": v.get("video_title") or "",
            "youtube_id": vid,
            "youtube_url": f"https://youtu.be/{vid}" if vid else "",
            "published_at": v.get("published_at") or "",
            "date": (v.get("published_at") or "")[:10],
            "stories": stories,
        })
    # Publish chronology is authoritative for archive order: production episode
    # numbers can be reused or out of order relative to the channel upload date.
    rows.sort(key=lambda row: (str(row.get("published_at") or ""),
                              int(row.get("number") or 0)), reverse=True)
    return rows


def source_refresh_commands() -> list[tuple[list[str], str]]:
    """The two source rebuilds the export joins against.

    Both need their write flag: without ``--build`` the ledger is a silent
    no-op, and without ``--apply`` the published-log sync is a dry run. That
    pair of omissions kept a freshly published episode out of the completed
    list while the export still reported success.
    """
    exe = sys.executable
    return [
        ([exe, str(PY / "published_stories.py"), "--build"], "completed-stories ledger"),
        ([exe, str(PY / "queue_admin.py"), "sync", "--apply"], "published log"),
    ]


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--settling-episode", type=int)
    # The ledger rebuild sweeps the whole channel via the YouTube API (minutes).
    # Only the publish-finalize path needs it; the 60s production-status loop
    # must stay cheap, so the refresh is opt-in.
    parser.add_argument("--refresh-sources", action="store_true",
                        help="rebuild the story ledger and published log first")
    parser.add_argument("--video-id")
    args = parser.parse_args()
    if (args.settling_episode is None) != (args.video_id is None):
        parser.error("--settling-episode and --video-id must be given together")
    queue_path = ROOT / "cache" / "Episode Queue.txt"
    if not queue_path.exists():
        print("[queue-export] no Episode Queue.txt", file=sys.stderr)
        return 2

    # Rebuild the two sources the completed-episodes
    # ledger joins against, so the ledger is always
    # current: the YouTube story ledger (channel's own
    # video descriptions) and the receipts-generated
    # published log (authoritative EP -> youtube-id map).
    # Both are fast local reads of disk state; failures
    # are non-fatal (the export falls back to whatever
    # is already on disk).
    for cmd, label in (source_refresh_commands() if args.refresh_sources else []):
        try:
            done = subprocess.run(cmd, cwd=str(ROOT),
                                  capture_output=True, text=True, timeout=600)
            if done.returncode != 0:
                print(f"[queue-export] {label} refresh FAILED rc={done.returncode}: "
                      f"{(done.stderr or done.stdout or '').strip()[-400:]}", file=sys.stderr)
        except Exception as exc:
            print(f"[queue-export] {label} refresh skipped: {exc}",
                  file=sys.stderr)

    data = EQ.load(queue_path)
    episodes = []
    for ep in sorted(data):
        if ep == args.settling_episode:
            # The canonical source block stays until the website snapshot is
            # pushed and read back, so a failed push remains a resumable job.
            continue
        kind = EQ.episode_type(ep, queue_path) or "reddit_stories_submitted"
        theme = EQ.episode_theme(ep, queue_path) or ""
        label = ""
        stories = [story_item(it) for it in (data.get(ep) or [])]
        story_words = sum(int(it.get("words") or 0) for it in (data.get(ep) or []))
        # A queued episode also contains Synctoon segments not represented by
        # source-story word counts: intro, outro, transitions, and comments.
        # Estimate each from measured historical segment transcripts when
        # available; otherwise use conservative word-rate estimates by segment.
        aux_words = estimate_synctoon_aux_words(int(ep), kind, theme, len(stories), data.get(ep) or [])
        total_words = story_words + aux_words
        # Episode estimate: narration + fixed overhead + per-story
        # transitions/title cards (same formula the repacker
        # uses for its own episode-length labels).
        est_total_s = total_words * NAR_MIN + OVERHEAD_S + PER_STORY_S * len(stories)
        # Build state from the episode build-state registry:
        # queued -> building -> published. `building` means
        # an agent/lane is actively working on this episode,
        # which is what keeps a repack from overwriting a
        # half-built episode. Exported so the website can
        # show the "IN PROGRESS" chip in realtime.
        build_state = ES.state(int(ep))
        episodes.append({
            "number": int(ep),
            "kind": kind,
            "theme": theme,
            "label": str(data.get(ep) and (data[ep][0].get("episode_label") or "") or ""),
            "stories": stories,
            "story_count": len(stories),
            "total_words": total_words,
            "story_words": story_words,
            "synctoon_estimated_words": aux_words,
            "synctoon_estimate_note": "Includes estimated intro/outro/transitions and likely nonempty Reddit-comment segments; auxiliary estimate is approximate.",
            "est_narration_min": round(total_words * NAR_MIN / 60, 1),
            "est_episode_duration": fmt_dur(est_total_s),
            "est_episode_seconds": int(round(est_total_s)),
            "build_state": build_state,
        }),

    # Backlog section (stories awaiting a confessions partner)
    backlog = []
    try:
        import queue_admin as QA
        bl = QA.load_backlog_items()
        for it in bl.get("reddit_stories_submitted", []):
            backlog.append(story_item(it))
    except Exception:
        backlog = []

    # Recent web submissions (pending -> queued within the last 14 days)
    subs = []
    sub_file = EXPORT_DIR / "submissions.json"
    if sub_file.exists():
        try:
            raw = json.loads(sub_file.read_text(encoding="utf-8"))
            cutoff = time.time() - 14 * 86400
            for s in raw.get("submissions", []):
                try:
                    ts = datetime.fromisoformat(str(s.get("submitted_at", ""))
                                                .replace("Z", "+00:00")).timestamp()
                except Exception:
                    ts = 0
                if ts < cutoff:
                    continue
                subs.append({
                    "submission_id": s.get("submission_id"),
                    "username": s.get("username"),
                    "multi_part": bool(s.get("multi_part")),
                    "parts": len(s.get("links") or []),
                    "status": s.get("status"),
                    "reason": s.get("reason"),
                    "episode_number": s.get("episode_number"),
                    "submitted_at": s.get("submitted_at"),
                    "links": [l.get("url") for l in (s.get("links") or [])],
                })
        except Exception:
            subs = []

    pub_ep, pub_date = last_published()
    if args.settling_episode is not None:
        row = next((item for item in completed_episodes()
                    if item.get("number") == args.settling_episode and item.get("youtube_id") == args.video_id), None)
        if not row or not row.get("published_at") or not row.get("title") or not row.get("stories"):
            raise RuntimeError("The exact new episode is missing title, date, or story evidence in the YouTube ledger")
        if args.settling_episode >= pub_ep:
            pub_ep, pub_date = args.settling_episode, row["published_at"][:10]
    # Anchor date for ETA projections: the publish
    # date of the newest published episode. Every
    # queued episode is then projected one day per
    # episode-number step past that anchor, so the
    # next episode (pub_ep + 1) lands TOMORROW and
    # the queue advances only as episodes publish.
    anchor = None
    try:
        anchor = datetime.fromisoformat(pub_date).date() if pub_date else date.today()
    except Exception:
        anchor = date.today()
    completed = completed_episodes()
    # ETA per queued episode: anchor + (episode -
    # last published). Published episodes carry no
    # forward ETA.
    for e in episodes:
        if e["build_state"] == "published":
            e["eta"] = None
            e["eta_ts"] = None
        else:
            d = anchor + timedelta(days=int(e["number"]) - int(pub_ep or 0))
            e["eta"] = d.isoformat()
            e["eta_ts"] = int(datetime.combine(d, datetime.min.time()).timestamp())
    # Queue records remain the single source of truth; include live lane state
    # so the Netlify queue view can show the current production status.
    runtime_status = {}
    try:
        runtime_path = ROOT / "logs" / "queue_status.json"
        runtime_status = json.loads(runtime_path.read_text(encoding="utf-8")) if runtime_path.exists() else {}
    except Exception:
        runtime_status = {}
    payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "production_status": runtime_status,
        "last_published_episode": pub_ep,
        "last_published_date": pub_date or date.today().isoformat(),
        "episodes": episodes,
        "backlog_stories": backlog,
        "completed_episodes": completed,
        "submissions": subs,
        "synced_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "eta_note": "Estimated release = last published episode date + (episode number - last published episode), at one episode per day. The queue advances only when a new episode is produced, so dates shift as the queue changes.",
    }

    # Completed-episodes ledger: the AUTHORITATIVE
    # published-episode record (episode data, story links,
    # authors, YouTube URL/id). Written as its own file so
    # the site reads it live from the repo exactly like the
    # queue - no redeploy needed when a new episode lands.
    completed_payload = {
        "updated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": "docs/published_episodes.md + cache/completed_stories.json",
        "episodes": completed,
    }
    completed_out = EXPORT_DIR / "completed_episodes.json"
    completed_tmp = completed_out.with_suffix(".json.tmp")
    completed_tmp.write_text(
        json.dumps(completed_payload, indent=2, ensure_ascii=False),
        encoding="utf-8")
    completed_tmp.replace(completed_out)

    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    out = EXPORT_DIR / "queue.json"
    tmp = out.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(out)
    print(f"[queue-export] {len(episodes)} episodes, {sum(len(e['stories']) for e in episodes)} stories, "
          f"{len(backlog)} backlog, {len(subs)} recent submissions, "
          f"{len(completed)} completed -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
