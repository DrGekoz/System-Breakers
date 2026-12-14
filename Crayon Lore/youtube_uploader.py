#!/usr/bin/env python3
"""Upload a completed Crayon Lore episode and its approved metadata/thumbnail.

Metadata is prepared by the agent and stored in episode-local metadata.json.
This script validates, uploads, attaches the thumbnail, inserts the playlist,
and writes upload_record.json. It never asks Codex to invent metadata.
"""
from __future__ import annotations
import argparse, json, os, re, sys, time
from pathlib import Path

PROJECT = Path(__file__).resolve().parent
CREDS = Path.home() / ".youtube-upload-credentials.json.crayondiet.bak"
PLAYLIST_NAME = "Crayon Lore"
DISCORD_INVITE = "https://discord.gg/RTjfPRHddB"

try:
    import requests
except ImportError:
    print("[FAIL] requests is required")
    raise


def load_json(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def _format_timestamp(seconds):
    total = max(0, int(float(seconds)))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def load_render_chapters(ep: Path):
    """Read the renderer's measured chapter positions for upload metadata."""
    p = ep / "youtube_chapters.json"
    if not p.is_file():
        return []
    data = load_json(p)
    result = [{"time": "0:00", "title": "Intro"}]
    for chapter in data.get("chapters", []):
        title = str(chapter.get("title") or "").strip()
        if not title:
            continue
        result.append({
            "time": _format_timestamp(chapter.get("start", 0)),
            "title": title,
        })
    # Deduplicate and keep chronological order. Renderer output is authoritative
    # when present, but malformed duplicate entries must not reach YouTube.
    unique = {}
    for chapter in result:
        unique[chapter["time"]] = chapter
    return sorted(unique.values(), key=lambda x: ts_seconds(x["time"]))


def merge_render_chapters(meta, ep: Path):
    chapters = load_render_chapters(ep)
    if chapters:
        meta["chapters"] = chapters
        print(f"[OK] loaded {len(chapters)} measured chapters from {ep / 'youtube_chapters.json'}")
    return meta


def ts_seconds(value):
    m = re.fullmatch(r"(?:(\d+):)?(\d{1,2}):(\d{2})", value.strip())
    if not m: raise ValueError(f"invalid chapter timestamp: {value}")
    h = int(m.group(1) or 0); return h * 3600 + int(m.group(2)) * 60 + int(m.group(3))


def validate_metadata(meta, duration=None):
    required = ("title", "description", "tags", "chapters", "episode", "thumbnail")
    missing = [k for k in required if not meta.get(k)]
    if missing: raise ValueError("metadata missing: " + ", ".join(missing))
    if len(meta["title"]) > 100: raise ValueError("title exceeds 100 characters")
    if DISCORD_INVITE not in meta["description"]: raise ValueError("description lacks verified Discord invite")
    chapters = meta["chapters"]
    if not chapters or chapters[0].get("time") != "0:00": raise ValueError("chapters must start at 0:00")
    previous = -1
    for c in chapters:
        sec = ts_seconds(c["time"])
        if sec <= previous: raise ValueError("chapter timestamps are not strictly increasing")
        if duration is not None and sec >= duration: raise ValueError(f"chapter exceeds video duration: {c}")
        if not c.get("title"): raise ValueError("chapter title missing")
        previous = sec
    tags = []
    for t in meta["tags"]:
        t = str(t).strip()
        if t and t.lower() not in {x.lower() for x in tags}: tags.append(t)
    if sum(len(x) + 1 for x in tags) > 500: raise ValueError("tags exceed 500 characters")
    meta["tags"] = tags
    thumb = Path(meta["thumbnail"])
    if not thumb.is_file() or thumb.stat().st_size < 1000: raise ValueError("thumbnail is missing or invalid")


def auth():
    sys.path.insert(0, str(PROJECT))
    import youtube_reauth
    return youtube_reauth.ensure_youtube_creds(CREDS, PROJECT, "Crayon Lore")


def api(method, url, token, **kwargs):
    headers = kwargs.pop("headers", {})
    headers["Authorization"] = f"Bearer {token}"
    r = requests.request(method, url, headers=headers, timeout=60, **kwargs)
    if r.status_code >= 300: raise RuntimeError(f"YouTube API HTTP {r.status_code}: {r.text[:500]}")
    return r


def upload_video(video, meta, token):
    size = video.stat().st_size
    body = {"snippet": {"title": meta["title"], "description": meta["description"], "tags": meta["tags"], "categoryId": "24"},
            "status": {"privacyStatus": meta.get("privacy", "public"), "embeddable": True, "selfDeclaredMadeForKids": False}}
    r = requests.post("https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json", "X-Upload-Content-Length": str(size), "X-Upload-Content-Type": "video/mp4"}, json=body, timeout=60)
    if r.status_code >= 300: raise RuntimeError(f"upload init HTTP {r.status_code}: {r.text[:500]}")
    url = r.headers.get("Location")
    if not url: raise RuntimeError("YouTube did not return resumable upload URL")
    sent = 0; chunk_size = 8 * 1024 * 1024
    print(f"[UPLOAD] starting {size / 1048576:.1f} MiB", flush=True)
    with video.open("rb") as f:
        while sent < size:
            chunk = f.read(chunk_size); end = sent + len(chunk) - 1
            for attempt in range(4):
                try:
                    rr = requests.put(url, headers={"Authorization": f"Bearer {token}", "Content-Length": str(len(chunk)), "Content-Range": f"bytes {sent}-{end}/{size}"}, data=chunk, timeout=300)
                except requests.RequestException as exc:
                    if attempt == 3: raise RuntimeError(f"video chunk connection failed after 4 attempts: {exc}") from exc
                    print(f"[UPLOAD] connection reset at {sent}; retry {attempt + 1}/3", flush=True)
                    time.sleep(2 ** attempt)
                    continue
                if rr.status_code in (200, 201):
                    print(f"[UPLOAD] 100.0% ({size}/{size} bytes)", flush=True)
                    return rr.json()["id"]
                if rr.status_code == 308:
                    # YouTube may acknowledge a range different from the requested chunk.
                    acknowledged = rr.headers.get("Range", "")
                    m = re.search(r"-(\d+)$", acknowledged)
                    if m:
                        sent = int(m.group(1)) + 1
                    break
                if attempt == 3: raise RuntimeError(f"video chunk HTTP {rr.status_code}: {rr.text[:300]}")
                time.sleep(2 ** attempt)
            if sent <= end: sent = end + 1
            print(f"[UPLOAD] {sent / size * 100:.1f}% ({sent}/{size} bytes)", flush=True)
    raise RuntimeError("upload ended without video ID")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("episode", type=int)
    ap.add_argument("--metadata", type=Path)
    ap.add_argument("--video", type=Path)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    ep = PROJECT / "episodes" / f"ep{args.episode:03d}"
    meta_path = args.metadata or ep / "metadata.json"
    meta = load_json(meta_path)
    # The renderer writes measured post-insertion timecodes. Always merge them
    # before validation so the uploader cannot use stale/pre-insertion chapters.
    meta = merge_render_chapters(meta, ep)
    video = args.video or next(iter(sorted((ep / "rendered").glob("*.mp4"))), None)
    if not video or not video.is_file(): raise SystemExit("[FAIL] rendered MP4 not found")
    validate_metadata(meta)
    payload = {"video": str(video), "metadata": meta}
    (ep / "upload_payload.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    if args.dry_run:
        print(f"[OK] dry-run payload: {ep / 'upload_payload.json'}"); return
    record = ep / "upload_record.json"
    if record.is_file():
        existing = load_json(record)
        if existing.get('verified') and existing.get('url'):
            print(f"[OK] upload already verified: {existing['url']}")
            return
        raise SystemExit(f"[FAIL] upload record exists but is not verified: {record}")
    creds = auth()
    if not creds: raise SystemExit("[FAIL] YouTube credentials unavailable")
    vid = upload_video(video, meta, creds.token)
    thumb = Path(meta["thumbnail"])
    if thumb.suffix.lower() != ".jpg" and thumb.suffix.lower() != ".jpeg":
        raise RuntimeError("thumbnail must be converted to JPEG before upload")
    api("POST", f"https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId={vid}", creds.token,
        headers={"Content-Type": "image/jpeg"}, data=thumb.read_bytes())
    pls = api("GET", "https://www.googleapis.com/youtube/v3/playlists?part=snippet&mine=true&maxResults=50", creds.token).json().get("items", [])
    playlist = next((p["id"] for p in pls if p.get("snippet", {}).get("title", "").lower() == PLAYLIST_NAME.lower()), None)
    if not playlist: raise RuntimeError(f"playlist not found: {PLAYLIST_NAME}")
    api("POST", "https://www.googleapis.com/youtube/v3/playlistItems?part=snippet", creds.token,
        headers={"Content-Type": "application/json"}, json={"snippet": {"playlistId": playlist, "resourceId": {"kind": "youtube#video", "videoId": vid}}})
    live = api("GET", f"https://www.googleapis.com/youtube/v3/videos?part=snippet,status&id={vid}", creds.token).json().get("items", [])
    if not live or live[0].get("snippet", {}).get("title") != meta["title"]: raise RuntimeError("live YouTube metadata verification failed")
    record.write_text(json.dumps({"episode": args.episode, "video_id": vid, "url": f"https://youtu.be/{vid}", "thumbnail_attached": True, "playlist": PLAYLIST_NAME, "verified": True}, indent=2), encoding="utf-8")
    print(f"[OK] uploaded https://youtu.be/{vid}")

if __name__ == "__main__": main()
