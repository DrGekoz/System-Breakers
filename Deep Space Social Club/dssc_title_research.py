"""Public YouTube title-style research for Deep Space Social Club.

The research is deliberately data-only: it ranks the public /videos playlists by
view_count, keeps the top 15 from each reference channel, and supplies those
titles plus a non-copying style analysis to the DSSC idea-generation prompt.
"""
from __future__ import annotations

import datetime as _dt
import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RESEARCH_FILE = ROOT / "Image Prompts" / "dssc_title_style_research.json"
CACHE_MAX_AGE_SECONDS = int(os.getenv("DSSC_TITLE_RESEARCH_CACHE_SECONDS", "86400"))
YTDLP_TIMEOUT_SECONDS = int(os.getenv("DSSC_TITLE_RESEARCH_TIMEOUT", "180"))

REFERENCE_CHANNELS = {
    "jungle_wizard": "https://www.youtube.com/@junglewizards/videos",
    "the_funkyverse": "https://www.youtube.com/@thefunkyverse24/videos",
}

# This is intentionally the same vocabulary consumed by dss_pipeline.parse_profile.
# A generated genre is kept canonical so the selected music profile is deterministic.
CANONICAL_GENRES = (
    "jazz-hop", "retro-jazz", "lo-fi-jazz", "jazz-funk", "nu-jazz",
    "jazz-house", "acid-jazz", "jazztronica", "psyhouse", "space-house",
    "progressive-house", "psychedelic-progressive", "cosmic-disco",
    "retro-space-funk", "acid-space-house", "ambient-house",
    "hypnotic-space-techno", "balearic-cosmic", "psychedelic-nu-disco",
    "deep-space-breakbeat", "drum-and-bass", "super-minimal-deep-tech-house", "non-stop-beat",
    "synthwave", "night-drive-synthwave",
    "retro-synthwave", "progressive-synthwave",
    "deep-progressive-synthwave", "deep-synthwave",
)

# Existing DSSC profiles that make useful partners for a DnB-led mash. The
# planner combines the component templates, so each mash stays independently
# addressable and inherits both musical identities.
DNB_MASH_PARTNERS = (
    "jazz-hop", "retro-jazz", "lo-fi-jazz", "jazz-funk", "nu-jazz",
    "space-house", "progressive-house", "psyhouse", "ambient-house",
    "deep-space-breakbeat", "synthwave", "night-drive-synthwave",
    "retro-synthwave", "cosmic-disco", "retro-space-funk",
    "psychedelic-progressive", "deep-synthwave",
    "super-minimal-deep-tech-house", "non-stop-beat",
)

SUPER_MINIMAL_DEEP_TECH_HOUSE_MASH_PARTNERS = (
    "non-stop-beat", "drum-and-bass", "deep-space-breakbeat",
    "hypnotic-space-techno", "space-house", "progressive-house", "psyhouse",
    "synthwave", "night-drive-synthwave", "cosmic-disco", "ambient-house",
)

NON_STOP_BEAT_MASH_PARTNERS = (
    "super-minimal-deep-tech-house", "drum-and-bass", "deep-space-breakbeat",
    "hypnotic-space-techno", "space-house", "progressive-house", "psyhouse",
    "synthwave", "night-drive-synthwave", "cosmic-disco",
)

GENRE_MASH_FAMILIES = {
    "drum-and-bass": DNB_MASH_PARTNERS,
    "super-minimal-deep-tech-house": SUPER_MINIMAL_DEEP_TECH_HOUSE_MASH_PARTNERS,
    "non-stop-beat": NON_STOP_BEAT_MASH_PARTNERS,
}


def _now_utc() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_time(value: str):
    try:
        return _dt.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _cache_is_fresh(data: dict) -> bool:
    stamp = _parse_time(data.get("refreshed_at") or data.get("snapshot_collected_at"))
    if stamp is None:
        return False
    return (_dt.datetime.now(_dt.timezone.utc) - stamp).total_seconds() < CACHE_MAX_AGE_SECONDS


def _load_cache() -> dict:
    try:
        return json.loads(RESEARCH_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"version": 1, "sources": []}


def _run_ytdlp(channel_url: str) -> dict:
    base = [
        "--flat-playlist",
        "--dump-single-json",
        "--playlist-end", "1000",
        "--extractor-args", "youtube:player_client=android",
        channel_url,
    ]
    commands = []
    if importlib_available():
        commands.append([sys.executable, "-m", "yt_dlp", *base])
    # uvx is the maintained fallback on this Windows installation. It uses its
    # package cache and does not modify project credentials or .env files.
    commands.append(["uvx", "--from", "yt-dlp", "yt-dlp", *base])
    errors = []
    for command in commands:
        try:
            result = subprocess.run(
                command,
                cwd=str(ROOT),
                capture_output=True,
                text=True,
                timeout=YTDLP_TIMEOUT_SECONDS,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            errors.append(type(exc).__name__)
            continue
        if result.returncode != 0:
            errors.append((result.stderr or result.stdout or "yt-dlp failed")[-300:])
            continue
        try:
            return json.loads(result.stdout)
        except ValueError as exc:
            errors.append(f"invalid yt-dlp JSON: {exc}")
    raise RuntimeError("; ".join(map(str, errors)) or "yt-dlp unavailable")


def importlib_available() -> bool:
    try:
        import importlib.util
        return importlib.util.find_spec("yt_dlp") is not None
    except (ImportError, ValueError):
        return False


def _normalise_entry(entry: dict, rank: int) -> dict | None:
    if not isinstance(entry, dict):
        return None
    title = str(entry.get("title") or "").strip()
    video_id = str(entry.get("id") or entry.get("display_id") or "").strip()
    try:
        views = int(entry.get("view_count"))
    except (TypeError, ValueError):
        return None
    if not title or not video_id or views < 0:
        return None
    url = str(entry.get("webpage_url") or entry.get("url") or "").strip()
    if not url.startswith("http"):
        url = f"https://www.youtube.com/watch?v={video_id}"
    duration = entry.get("duration")
    try:
        duration = int(duration) if duration is not None else None
    except (TypeError, ValueError):
        duration = None
    return {
        "rank": rank,
        "video_id": video_id,
        "title": title,
        "views": views,
        "duration_seconds": duration,
        "url": url,
    }


def _rank_top15(payload: dict) -> tuple[list[dict], int, int]:
    entries = payload.get("entries") or []
    rows = []
    for entry in entries:
        row = _normalise_entry(entry, 0)
        if row is not None:
            rows.append(row)
    rows.sort(key=lambda row: (row["views"], row["video_id"]), reverse=True)
    rows = rows[:15]
    for index, row in enumerate(rows, 1):
        row["rank"] = index
    return rows, len(entries), len([x for x in entries if isinstance(x, dict) and x.get("view_count") is not None])


def _source_by_key(data: dict, key: str) -> dict | None:
    return next((x for x in data.get("sources", []) if x.get("key") == key), None)


def refresh_research(force: bool = False) -> dict:
    """Refresh both public channel rankings, retaining the last good snapshot."""
    cached = _load_cache()
    if not force and _cache_is_fresh(cached) and all(_source_by_key(cached, key) for key in REFERENCE_CHANNELS):
        cached["research_status"] = "cache"
        return cached

    current = dict(cached)
    current.setdefault("version", 1)
    current.setdefault("sources", [])
    results = []
    refresh_errors = {}
    for key, url in REFERENCE_CHANNELS.items():
        try:
            payload = _run_ytdlp(url)
            top, total, with_views = _rank_top15(payload)
            old = _source_by_key(current, key) or {"key": key}
            source = {**old, "key": key, "channel_url": url, "top_15_by_views": top,
                      "total_public_entries_seen": total, "entries_with_view_counts": with_views}
            if key == "jungle_wizard":
                source.update({"channel_name": "jungle wizard", "channel_id": "UCYKIlOy5aLhhwONAArjCaZQ",
                               "video_url": "https://www.youtube.com/watch?v=aju_UB5VIf8"})
            else:
                source.update({"channel_name": "The Funkyverse", "channel_id": "UCjFLji2gx8iP-UBK-T6Nh6g"})
            results.append(source)
        except Exception as exc:
            old = _source_by_key(current, key)
            if old and old.get("top_15_by_views"):
                results.append(old)
                refresh_errors[key] = f"live refresh failed; retained cached snapshot ({type(exc).__name__})"
            else:
                refresh_errors[key] = f"no usable research ({type(exc).__name__})"
    current["sources"] = results
    current["refreshed_at"] = _now_utc()
    current["research_status"] = "live" if not refresh_errors else "partial-cache"
    current["refresh_errors"] = refresh_errors
    # The analysis is intentionally kept in the checked-in research artifact so
    # its editorial rules remain reviewable and stable across offline runs.
    try:
        RESEARCH_FILE.write_text(json.dumps(current, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass
    return current


def prompt_context(data: dict | None = None) -> str:
    data = data or refresh_research()
    lines = [
        "REFERENCE RESEARCH: top 15 public videos by view count from each channel.",
        "Use these as structural inspiration only. Never copy a title or claim these views predict performance.",
    ]
    for source in data.get("sources", []):
        lines.append(f"\n{source.get('channel_name', source.get('key'))} ({source.get('entries_with_view_counts', '?')} entries with view counts):")
        for row in source.get("top_15_by_views", [])[:15]:
            lines.append(f"{row.get('rank')}. [{row.get('views', 0):,} views] {row.get('title', '')}")
    analysis = data.get("analysis") or {}
    for key in ("primary_high_view_pattern", "secondary_search_pattern", "dssc_title_recipe"):
        if analysis.get(key):
            lines.append(f"\n{key.upper()}: {analysis[key]}")
    for rule in analysis.get("virality_guardrails", []):
        lines.append(f"- {rule}")
    lines.append("\nCANONICAL GENRE OPTIONS: " + ", ".join(CANONICAL_GENRES))
    for anchor, partners in GENRE_MASH_FAMILIES.items():
        label = "DNB GENRE-MASH OPTIONS" if anchor == "drum-and-bass" else f"{anchor.upper()} MASH OPTIONS"
        lines.append(label + ": " + ", ".join(f"{anchor} + {partner}" for partner in partners))
    return "\n".join(lines)


def research_summary(data: dict | None = None) -> dict:
    data = data or refresh_research()
    return {
        "status": data.get("research_status", "snapshot"),
        "refreshed_at": data.get("refreshed_at") or data.get("snapshot_collected_at"),
        "sources": [
            {"key": s.get("key"), "channel_name": s.get("channel_name"),
             "top_count": len(s.get("top_15_by_views", [])),
             "total_public_entries_seen": s.get("total_public_entries_seen"),
             "entries_with_view_counts": s.get("entries_with_view_counts")}
            for s in data.get("sources", [])
        ],
        "errors": data.get("refresh_errors", {}),
    }
