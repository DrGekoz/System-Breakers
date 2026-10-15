"""Canonical Deleted Reddit Stories YouTube upload.

Reads the packaging produced by `description_builder.py` (title, description,
upload tags) plus the generated thumbnail, uploads the finished episode to the
Split Node channel as a resumable upload, sets the thumbnail, attaches the
native caption track when an SRT exists, verifies the result by reading the
video back, and records everything in `youtube_upload_result.json`.

    python python/upload_episode_canonical.py --episode episodes/episode_005
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
SHARED = ROOT.parent
if str(SHARED) not in sys.path:
    sys.path.insert(0, str(SHARED))

CREDENTIALS = Path.home() / ".youtube-upload-credentials.json"
CHANNEL_ID = "UCDDfP6EniEaIb3vJRRaUIEg"  # Split Node
CATEGORY_ID = "24"  # Entertainment
THUMB_MAX_BYTES = 2 * 1024 * 1024


def _creds():
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    try:
        data=json.loads(CREDENTIALS.read_text(encoding="utf-8"))
        creds=Credentials(
            data.get("access_token") or data.get("token"),
            refresh_token=data.get("refresh_token"),
            token_uri=data.get("token_uri") or "https://oauth2.googleapis.com/token",
            client_id=data.get("client_id"),
            client_secret=data.get("client_secret"),
            scopes=data.get("scopes") or ["https://www.googleapis.com/auth/youtube.upload","https://www.googleapis.com/auth/youtube"],
        )
    except Exception as exc:
        if "invalid_grant" in str(exc).lower(): return None
        raise
    # Always mint a fresh access token before an upload. The stored one can
    # still look unexpired while the server has already invalidated it, which
    # surfaces as a 401 on the first request of a long transfer.
    if data.get("refresh_token"):
        try:
            creds.refresh(Request())
            data["access_token"] = creds.token
            data["token"] = creds.token
            CREDENTIALS.write_text(json.dumps(data, indent=2), encoding="utf-8")
            return creds
        except Exception as exc:
            print(f"[AUTH] token refresh failed ({str(exc)[:160]}); using stored token")
    if creds.expired or not creds.token:
        creds.refresh(Request())
    return creds


def _thumbnail_jpeg(source: Path, out: Path, force: bool = False) -> Path:
    """YouTube only accepts JPEG/PNG under 2 MB; convert when needed.

    `force=True` re-encodes even when `source` is a JPEG, so a regenerated
    master (e.g. a new thumbnail_codex.png) is never shadowed by a stale
    derived jpg that happens to already exist.
    """
    from PIL import Image
    if not force and source.suffix.lower() in {".jpg", ".jpeg"} and source.stat().st_size <= THUMB_MAX_BYTES:
        return source
    with Image.open(source) as im:
        im = im.convert("RGB")
        im.save(out, "JPEG", quality=92, optimize=True)
    if out.stat().st_size > THUMB_MAX_BYTES:
        with Image.open(source) as im:
            im.convert("RGB").save(out, "JPEG", quality=80, optimize=True)
    if out.stat().st_size > THUMB_MAX_BYTES:
        raise RuntimeError(f"thumbnail still over 2MB after conversion: {out}")
    return out


def _find_video(ep: Path) -> Path:
    candidates = [
        ep / f"{ep.name}_final.mp4",
        ep / "final.mp4",
    ]
    candidates += sorted(ep.glob("*_final.mp4"))
    for path in candidates:
        if path.exists() and path.stat().st_size > 100_000:
            return path
    raise FileNotFoundError(f"no final episode video found in {ep}")


def _find_thumbnail(ep: Path) -> Path:
    for name in ("thumbnail_final.jpg", "thumbnail_final.jpeg", "thumbnail_codex.png",
                 "thumbnail.png", "thumbnail.jpg"):
        path = ep / name
        if path.exists() and path.stat().st_size > 10_000:
            return path
    found = sorted(p for p in ep.glob("thumbnail*") if p.suffix.lower() in {".png", ".jpg", ".jpeg"})
    if found:
        return found[0]
    raise FileNotFoundError(f"no thumbnail found in {ep}")


CHUNK_SIZE = 16 * 1024 * 1024  # YouTube requires a multiple of 256 KB
RESUMABLE_INIT = "https://www.googleapis.com/upload/youtube/v3/videos"
MAX_UPLOAD_ATTEMPTS = 40


def resumable_upload(youtube, body: dict, video: Path, token: str) -> dict:
    """Upload a video with a genuinely resumable session.

    googleapiclient's helper aborts the whole upload on a dropped socket
    (Errno 10054 mid-chunk) and cannot be told to continue. This drives the
    resumable protocol directly so a reset costs one chunk, not the transfer:
    the session URI is reused, and after any failure the server is asked how
    many bytes it actually holds (`Content-Range: bytes */total`) before
    resuming from that offset.
    """
    import requests

    total = video.stat().st_size
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json; charset=UTF-8",
        "X-Upload-Content-Length": str(total),
        "X-Upload-Content-Type": "video/mp4",
    }
    init = requests.post(
        RESUMABLE_INIT,
        params={"uploadType": "resumable", "part": "snippet,status"},
        headers=headers, json=body, timeout=60,
    )
    if init.status_code not in (200, 201):
        raise RuntimeError(f"upload session init failed {init.status_code}: {init.text[:400]}")
    session = init.headers.get("Location")
    if not session:
        raise RuntimeError("upload session init returned no Location header")

    def uploaded_bytes() -> int:
        """Bytes the server already holds for this session (0 when unknown)."""
        try:
            probe = requests.put(
                session,
                headers={"Content-Range": f"bytes */{total}", "Content-Length": "0"},
                timeout=60,
            )
        except requests.RequestException:
            return -1
        if probe.status_code in (200, 201):
            return total
        if probe.status_code == 308:
            rng = probe.headers.get("Range")
            if rng and "-" in rng:
                try:
                    return int(rng.split("-")[-1]) + 1
                except ValueError:
                    return -1
            return 0
        return -1

    position = 0
    attempts = 0
    with video.open("rb") as handle:
        while position < total:
            handle.seek(position)
            chunk = handle.read(min(CHUNK_SIZE, total - position))
            end = position + len(chunk) - 1
            chunk_ok = False
            while not chunk_ok:
                try:
                    response = requests.put(
                        session,
                        data=chunk,
                        headers={
                            "Content-Length": str(len(chunk)),
                            "Content-Range": f"bytes {position}-{end}/{total}",
                        },
                        timeout=1200,
                    )
                except requests.RequestException as exc:
                    attempts += 1
                    if attempts > MAX_UPLOAD_ATTEMPTS:
                        raise RuntimeError(f"upload gave up after {attempts} attempts: {exc}")
                    delay = min(60, 5 * attempts)
                    print(f"[UPLOAD] connection lost at {position / total * 100:.1f}% "
                          f"({exc.__class__.__name__}); retry {attempts} in {delay}s", flush=True)
                    time.sleep(delay)
                    resumed = uploaded_bytes()
                    if resumed >= 0:
                        position = resumed
                        print(f"[UPLOAD] resuming from {position / total * 100:.1f}%", flush=True)
                        break
                    continue
                if response.status_code in (200, 201):
                    return response.json()
                if response.status_code == 308:
                    position = end + 1
                    print(f"[UPLOAD] {position / total * 100:.1f}%", flush=True)
                    chunk_ok = True
                elif response.status_code in (500, 502, 503, 504):
                    attempts += 1
                    if attempts > MAX_UPLOAD_ATTEMPTS:
                        raise RuntimeError(f"upload gave up after {attempts} attempts")
                    time.sleep(min(60, 5 * attempts))
                    resumed = uploaded_bytes()
                    if resumed >= 0:
                        position = resumed
                    break
                else:
                    raise RuntimeError(
                        f"upload failed {response.status_code}: {response.text[:400]}")
    # Every byte sent but no final response yet - ask once more.
    response = requests.put(session, headers={
        "Content-Range": f"bytes */{total}", "Content-Length": "0"}, timeout=60)
    if response.status_code in (200, 201):
        return response.json()
    raise RuntimeError(f"upload did not complete: {response.status_code} {response.text[:300]}")


PINNED_COMMENT_TEXT = (
    "HAVE A SCARY STORY OF YOUR OWN?\n\n"
    "Have a story to share? Submit it here:\n"
    "https://splitnode.com.au"
)


def _post_pinned_comment(youtube, video_id: str) -> None:
    """Post and pin the 'HAVE A SCARY STORY OF YOUR OWN?' comment with the website link."""
    comment_id = None
    for attempt in range(1, 4):
        try:
            resp = youtube.commentThreads().insert(
                part="snippet",
                body={
                    "snippet": {
                        "videoId": video_id,
                        "topLevelComment": {
                            "snippet": {"textOriginal": PINNED_COMMENT_TEXT}
                        }
                    }
                },
            ).execute()
            comment_id = resp.get("id")
            if comment_id:
                break
        except Exception as exc:
            print(f"[COMMENT] attempt {attempt} failed: {str(exc)[:160]}", flush=True)
            if attempt < 3:
                import time as _time; _time.sleep(5 * attempt)
            else:
                print(f"[COMMENT] FAILED to post pinned comment for {video_id}", flush=True)
    if comment_id:
        try:
            youtube.commentThreads().markAsPinned(id=comment_id).execute()
            print("[COMMENT] posted and pinned", flush=True)
        except Exception as exc:
            print(f"[COMMENT] posted but failed to pin: {str(exc)[:160]}", flush=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True)
    ap.add_argument("--privacy", default="public")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--skip-captions", action="store_true", help="explicitly publish without native captions")
    args = ap.parse_args()
    ep = Path(args.episode).resolve()
    meta_path = ep / "description_meta.json"
    if not meta_path.exists():
        raise SystemExit(f"missing {meta_path}; run description_builder.py first")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    title = meta.get("title") or ""
    description = meta.get("description") or meta.get("body") or (ep / "description.txt").read_text(encoding="utf-8")
    tags = meta.get("upload_tags") or []
    if not title or not description:
        raise SystemExit("title/description missing from description_meta.json")

    video = _find_video(ep)
    thumb_source = _find_thumbnail(ep)
    thumb = _thumbnail_jpeg(thumb_source, ep / "thumbnail_youtube.jpg")
    srt = ep / "captions.srt"
    if not args.skip_captions and (not srt.exists() or srt.stat().st_size <= 0):
        raise FileNotFoundError(f"required native caption file missing/empty: {srt}")
    pending_path = ep / "youtube_upload_pending.json"
    print(json.dumps({
        "title": title, "video": str(video), "video_mb": round(video.stat().st_size / 1e6, 1),
        "thumbnail": str(thumb), "thumbnail_kb": round(thumb.stat().st_size / 1024, 1),
        "tags": len(tags), "description_chars": len(description),
    }, indent=2))
    if args.dry_run:
        return 0

    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload
    youtube = build("youtube", "v3", credentials=_creds())

    try:
        owner=youtube.channels().list(part="snippet",mine=True).execute()
    except Exception as exc:
        if "invalid_grant" in str(exc).lower():
            secret=ROOT.parent/"youtube_reauth.py"
            import importlib.util
            spec=importlib.util.spec_from_file_location("drs_youtube_reauth",secret)
            reauth=importlib.util.module_from_spec(spec);spec.loader.exec_module(reauth)
            fresh=reauth._reauth(Path.home()/".youtube-upload-credentials.json",ROOT.parent,"Split Node")
            youtube=build("youtube","v3",credentials=fresh)
            owner=youtube.channels().list(part="snippet",mine=True).execute()
        else: raise
    item=(owner.get("items") or [{}])[0]
    if item.get("id") != CHANNEL_ID:
        raise SystemExit(f"wrong channel: expected {CHANNEL_ID}, got {item.get('id')}")

    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": tags,
            "categoryId": CATEGORY_ID,
            "defaultLanguage": "en",
        },
        # Keep the video private until its thumbnail and native captions are verified.
        "status": {"privacyStatus": "private", "selfDeclaredMadeForKids": False},
    }
    pending = {}
    if pending_path.exists():
        try:
            pending = json.loads(pending_path.read_text(encoding="utf-8"))
        except Exception:
            pending = {}
    video_id = None
    if pending.get("title") == title and pending.get("video_id"):
        existing = youtube.videos().list(part="snippet,status", id=pending["video_id"]).execute()
        item = next((x for x in existing.get("items", []) if
                     x.get("snippet", {}).get("title") == title), None)
        if item:
            video_id = pending["video_id"]
            print("[VIDEO] resuming pending private upload", video_id, flush=True)
    if not video_id:
        response = resumable_upload(youtube, body, video, _creds().token)
        video_id = response["id"]
        pending = {"video_id": video_id, "title": title, "requested_privacy": args.privacy}
        pending_path.write_text(json.dumps(pending, indent=2), encoding="utf-8")
        print("[VIDEO] uploaded privately", video_id, flush=True)

    # Thumbnail attachment is a hard gate: never let a dropped socket turn a
    # finished upload into a video with a placeholder thumbnail.
    thumb_result = None
    for attempt in range(1, 7):
        try:
            thumb_result = youtube.thumbnails().set(
                videoId=video_id,
                media_body=MediaFileUpload(str(thumb), mimetype="image/jpeg"),
            ).execute()
            break
        except Exception as exc:
            if attempt == 6:
                raise
            delay = min(60, 5 * attempt)
            print(f"[THUMB] attempt {attempt} failed ({str(exc)[:120]}); retry in {delay}s", flush=True)
            time.sleep(delay)
    print("[THUMB] attached", flush=True)

    caption_id = None
    if args.skip_captions:
        print("[CAPTIONS] explicitly skipped by user", flush=True)
    else:
        # Reuse an existing English track if a prior attempt succeeded but failed
        # before the final public-status update. Otherwise insert and require a receipt.
        caption_id = None
        cap_list = youtube.captions().list(part="snippet", videoId=video_id).execute()
        for item in cap_list.get("items", []):
            snippet = item.get("snippet", {})
            if snippet.get("language") == "en" and snippet.get("name") == "English" and not snippet.get("isDraft", False):
                caption_id = item.get("id")
                break
        if not caption_id:
            last_caption_error = None
            for attempt in range(1, 4):
                try:
                    cap = youtube.captions().insert(
                        part="snippet",
                        body={"snippet": {"videoId": video_id, "language": "en", "name": "English",
                                          "isDraft": False}},
                        media_body=MediaFileUpload(str(srt), mimetype="application/octet-stream"),
                    ).execute()
                    caption_id = cap.get("id")
                    if caption_id:
                        break
                    last_caption_error = "YouTube returned no caption id"
                except Exception as exc:
                    last_caption_error = str(exc)[:300]
                    if attempt < 3:
                        time.sleep(5 * attempt)
            if not caption_id:
                raise RuntimeError(f"native caption upload failed; video remains private: {last_caption_error}")
        print("[CAPTIONS] attached", caption_id, flush=True)

    # Playlist: Reddit Horror Stories episodes and Reddit Confessions episodes go
    # to different playlists on the same channel (Joe, 2026-10-09). Not fatal - the
    # video is already live - so a failure is RECORDED, and the idempotent
    # `python/youtube_playlists.py --episode <dir> --video-id <id>` can fix it
    # without re-uploading.
    playlist_result: dict = {}
    try:
        import sys as _sys
        _sys.path.insert(0, str(Path(__file__).resolve().parent))
        import youtube_playlists as _pl
        playlist_result = _pl.add_video(youtube, ep, video_id)
        print(f"[PLAYLIST] {playlist_result.get('playlist')} "
              f"added={playlist_result.get('added')}", flush=True)
    except Exception as exc:  # noqa: BLE001
        playlist_result = {"error": str(exc)[:300]}
        print(f"[PLAYLIST] failed: {playlist_result['error']}", flush=True)

    # Fail closed if the playlist insertion did not succeed (or already exists).
    playlist_ok = bool(playlist_result.get("added") or playlist_result.get("reason") == "already in playlist")
    if not playlist_ok:
        raise RuntimeError(f"playlist assignment failed; video remains private: {playlist_result}")

    # Public release is the final step, only after thumbnail + captions + playlist verification.
    youtube.videos().update(
        part="status",
        body={"id": video_id, "status": {"privacyStatus": args.privacy,
                                         "selfDeclaredMadeForKids": False}},
    ).execute()

    # Pin the "HAVE A SCARY STORY OF YOUR OWN?" comment with the website link.
    _post_pinned_comment(youtube, video_id)
    verified = youtube.videos().list(part="snippet,status,contentDetails", id=video_id).execute()
    got = (verified.get("items") or [{}])[0]
    ok = (got.get("snippet", {}).get("title") == title
          and got.get("status", {}).get("privacyStatus") == args.privacy
          and bool(thumb_result) and (args.skip_captions or bool(caption_id)) and playlist_ok)
    result = {
        "video_id": video_id,
        "url": f"https://youtu.be/{video_id}",
        "watch_url": f"https://www.youtube.com/watch?v={video_id}",
        "title": title,
        "privacy": got.get("status", {}).get("privacyStatus"),
        "duration": got.get("contentDetails", {}).get("duration"),
        "thumbnail_set": bool(thumb_result),
        "caption_id": caption_id,
        "captions_skipped_by_user": bool(args.skip_captions),
        "playlist": playlist_result,
        "tags": tags,
        "description_chars": len(description),
        "title_verified": ok,
    }
    (ep / "youtube_upload_result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    pending_path.unlink(missing_ok=True)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
