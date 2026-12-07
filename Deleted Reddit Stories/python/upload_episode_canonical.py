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
    # A rerender may intentionally live beside the previous output while that
    # file is open in a player. The manifest-selected master is authoritative;
    # never silently upload the stale canonical filename over a newer render.
    manifest_path = ep / "render_manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            selected = Path(manifest.get("final_video", ""))
            verification = manifest.get("verification", {}).get("synctoon_voice_normalization", {})
            if selected.is_file() and selected.stat().st_size > 100_000:
                if not verification.get("ok"):
                    raise RuntimeError("manifest-selected master lacks verified Synctoon voice normalization")
                return selected
        except RuntimeError:
            raise
        except Exception as exc:
            raise RuntimeError(f"cannot validate manifest-selected upload master: {exc}") from exc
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


def _write_upload_progress(path: Path | None, video: Path, uploaded: int, total: int,
                          status: str, *, video_id: str | None = None, error: str | None = None) -> float:
    total = max(1, int(total))
    uploaded = max(0, min(int(uploaded), total))
    pct = 100.0 * uploaded / total
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = {
            "schema": "drs-youtube-upload-progress/1",
            "status": status,
            "video_path": str(video.resolve()),
            "total_bytes": total,
            "uploaded_bytes": uploaded,
            "total_mb": round(total / 1_000_000, 3),
            "uploaded_mb": round(uploaded / 1_000_000, 3),
            "percent": round(pct, 3),
            "video_id": video_id,
            "error": error,
            "updated_at": time.time(),
        }
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        tmp.replace(path)
    print(f"[UPLOAD_BYTES] {video.parent.name} uploaded_mb={uploaded/1_000_000:.2f} "
          f"total_mb={total/1_000_000:.2f} uploaded_bytes={uploaded} total_bytes={total} "
          f"percent={pct:.2f} status={status}", flush=True)
    return pct


def resumable_upload(youtube, body: dict, video: Path, token: str,
                     progress_path: Path | None = None) -> dict:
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
    _write_upload_progress(progress_path, video, 0, total, "starting")
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json; charset=UTF-8",
        "X-Upload-Content-Length": str(total),
        "X-Upload-Content-Type": "video/mp4",
    }
    try:
        init = requests.post(
            RESUMABLE_INIT,
            params={"uploadType": "resumable", "part": "snippet,status"},
            headers=headers, json=body, timeout=60,
        )
    except requests.RequestException as exc:
        _write_upload_progress(progress_path, video, 0, total, "failed", error=exc.__class__.__name__)
        raise
    if init.status_code not in (200, 201):
        _write_upload_progress(progress_path, video, 0, total, "failed", error=f"HTTP {init.status_code}")
        raise RuntimeError(f"upload session init failed {init.status_code}: {init.text[:400]}")
    session = init.headers.get("Location")
    if not session:
        _write_upload_progress(progress_path, video, 0, total, "failed", error="missing resumable Location")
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
                        _write_upload_progress(progress_path, video, position, total, "failed", error=exc.__class__.__name__)
                        raise RuntimeError(f"upload gave up after {attempts} attempts: {exc}")
                    delay = min(60, 5 * attempts)
                    _write_upload_progress(progress_path, video, position, total, "retrying", error=exc.__class__.__name__)
                    print(f"[UPLOAD] connection lost at {position / total * 100:.1f}% "
                          f"({exc.__class__.__name__}); retry {attempts} in {delay}s", flush=True)
                    time.sleep(delay)
                    resumed = uploaded_bytes()
                    if resumed >= 0:
                        position = resumed
                        _write_upload_progress(progress_path, video, position, total, "uploading")
                        print(f"[UPLOAD] resuming from {position / total * 100:.1f}%", flush=True)
                        break
                    continue
                if response.status_code in (200, 201):
                    _write_upload_progress(progress_path, video, total, total, "uploaded")
                    return response.json()
                if response.status_code == 308:
                    acknowledged = response.headers.get("Range") or ""
                    match = re.search(r"bytes=0-(\d+)", acknowledged)
                    position = min(total, int(match.group(1)) + 1) if match else 0
                    pct = _write_upload_progress(progress_path, video, position, total, "uploading")
                    print(f"[UPLOAD] acknowledged {pct:.1f}% ({position/1_000_000:.2f}/{total/1_000_000:.2f} MB)", flush=True)
                    chunk_ok = True
                elif response.status_code in (500, 502, 503, 504):
                    attempts += 1
                    if attempts > MAX_UPLOAD_ATTEMPTS:
                        _write_upload_progress(progress_path, video, position, total, "failed", error=f"HTTP {response.status_code}")
                        raise RuntimeError(f"upload gave up after {attempts} attempts")
                    time.sleep(min(60, 5 * attempts))
                    resumed = uploaded_bytes()
                    if resumed >= 0:
                        position = resumed
                        _write_upload_progress(progress_path, video, position, total, "uploading")
                    break
                else:
                    _write_upload_progress(progress_path, video, position, total, "failed", error=f"HTTP {response.status_code}")
                    raise RuntimeError(
                        f"upload failed {response.status_code}: {response.text[:400]}")
    # Every byte sent but no final response yet - ask once more.
    response = requests.put(session, headers={
        "Content-Range": f"bytes */{total}", "Content-Length": "0"}, timeout=60)
    if response.status_code in (200, 201):
        _write_upload_progress(progress_path, video, total, total, "uploaded")
        return response.json()
    _write_upload_progress(progress_path, video, position, total, "failed", error=f"HTTP {response.status_code}")
    raise RuntimeError(f"upload did not complete: {response.status_code} {response.text[:300]}")


PINNED_COMMENT_TEXT = (
    "HAVE A SCARY STORY OF YOUR OWN?\n\n"
    "Have a story to share? Submit it here:\n"
    "https://splitnode.com.au"
)


def _post_pinned_comment(youtube, video_id: str, text: str | None = None) -> dict:
    """Post a comment and truthfully report whether pinning was confirmed."""
    comment_text = text or PINNED_COMMENT_TEXT
    result = {"posted": False, "pinned": False, "comment_id": None,
              "text": comment_text, "pin_error": None}
    comment_id = None
    for attempt in range(1, 4):
        try:
            resp = youtube.commentThreads().insert(
                part="snippet",
                body={
                    "snippet": {
                        "videoId": video_id,
                        "topLevelComment": {
                            "snippet": {"textOriginal": comment_text}
                        }
                    }
                },
            ).execute()
            comment_id = resp.get("id")
            if comment_id:
                result["posted"] = True
                result["comment_id"] = comment_id
                break
        except Exception as exc:
            print(f"[COMMENT] attempt {attempt} failed: {str(exc)[:160]}", flush=True)
            if attempt < 3:
                import time as _time; _time.sleep(5 * attempt)
            else:
                result["pin_error"] = f"post failed: {str(exc)[:300]}"
                print(f"[COMMENT] FAILED to post comment for {video_id}", flush=True)
    if not comment_id:
        # This API cannot pin comments. Recover a prior exact post on resume so
        # a retry never creates duplicates, then report pinning as unconfirmed.
        try:
            existing = youtube.commentThreads().list(
                part="snippet", videoId=video_id, maxResults=100, order="time").execute()
            for row in existing.get("items") or []:
                snippet = row.get("snippet", {}).get("topLevelComment", {}).get("snippet", {})
                if snippet.get("textOriginal", "").strip() == comment_text.strip():
                    comment_id = row.get("snippet", {}).get("topLevelComment", {}).get("id") or ""
                    if comment_id:
                        result["posted"] = True
                        result["comment_id"] = comment_id
                        result["recovered_existing"] = True
                        break
        except Exception as exc:
            result["pin_error"] = f"existing comment lookup failed: {str(exc)[:250]}"
    if comment_id:
        try:
            youtube.commentThreads().markAsPinned(id=comment_id).execute()
            result["pinned"] = True
            print("[COMMENT] posted and pin confirmed", flush=True)
        except Exception as exc:
            result["pin_error"] = str(exc)[:300]
            print(f"[COMMENT] posted but pin NOT confirmed: {result['pin_error']}", flush=True)
    return result


def build_parser() -> argparse.ArgumentParser:
    """Parser split out so the caption default is testable."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True)
    ap.add_argument("--privacy", default="public")
    ap.add_argument("--dry-run", action="store_true")
    # HARD RULE (Joe, 2026-12-05): never upload a caption track on any YouTube
    # upload. YouTube's own auto-captions are the only captions. The flag is on by
    # default; --with-captions exists solely to reproduce a legacy publish.
    ap.add_argument("--skip-captions", action="store_true", default=True,
                    help="publish without native captions (default, always on)")
    ap.add_argument("--with-captions", dest="skip_captions", action="store_false",
                    help="legacy override: insert a caption track (do not use)")
    return ap


def main() -> int:
    ap = build_parser()
    args = ap.parse_args()
    ep = Path(args.episode).resolve()
    meta_path = ep / "description_meta.json"
    if not meta_path.exists():
        raise SystemExit(f"missing {meta_path}; run description_builder.py first")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    import make_episode_title as _title_rules
    if _title_rules._is_confessions_episode(ep, meta):
        title = _title_rules._confessions_title(ep, meta)
        meta["title"] = title
        meta["title_rule"] = "confessions_hours_negative_word_shortest_story_v1"
        meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    title = meta.get("title") or ""
    description = meta.get("description") or meta.get("body") or (ep / "description.txt").read_text(encoding="utf-8")
    tags = meta.get("upload_tags") or []
    if not title or not description:
        raise SystemExit("title/description missing from description_meta.json")
    import description_builder as _description_builder
    try:
        body = str(meta.get("body") or "").strip()
        body = _description_builder.scrub_prompt_leaks(body)
        _description_builder.validate_description_body(body)
    except ValueError as exc:
        raise SystemExit(f"refusing upload: {exc}; rebuild packaging with description_builder.py") from exc
    expected_body = _description_builder.strip_generated_sections(body)
    # A generated section at byte zero means the blurb was overwritten or lost.
    # Validate both the body and rendered copy before upload, rather than trusting
    # matching description.txt/meta files that can agree on the same bad payload.
    first_line = str(description).lstrip().splitlines()[0].strip().casefold()
    generated_heads = {head.casefold() for head in _description_builder._HEADINGS}
    if not expected_body or first_line in generated_heads or expected_body not in str(description):
        raise SystemExit(
            "refusing upload: episode blurb is missing from assembled description; "
            "rebuild packaging with description_builder.py"
        )
    if len(description.encode("utf-8")) > 5000:
        raise SystemExit("refusing upload: description exceeds YouTube's 5000-byte limit")
    desc_file = ep / "description.txt"
    if not desc_file.is_file() or desc_file.read_text(encoding="utf-8").strip() != description.strip():
        raise SystemExit("refusing upload: description.txt and description_meta.json are missing or inconsistent")

    narrative_path = ep / "narrative_config.json"
    narrative = json.loads(narrative_path.read_text(encoding="utf-8")) if narrative_path.exists() else {}
    recommendation = None
    packaging_module = None
    if int(narrative.get("growth_rules_version") or 0) >= 1:
        import make_episode_packaging as packaging_module
        status = narrative.get("recommendation_status")
        saved_recommendation = narrative.get("recommendation") or None
        if status == "selected_published_story":
            if not packaging_module.is_verified_published_recommendation(ep, saved_recommendation):
                raise SystemExit("upload blocked: outro recommendation is not verified in the completed published-video ledger")
            recommendation = saved_recommendation
        elif status != "omitted_no_eligible_published_story" or saved_recommendation:
            raise SystemExit("upload blocked: narrative recommendation status is inconsistent")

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
            if os.environ.get("DRS_MANAGED_AUTH") == "1":
                raise RuntimeError("[AUTH_REQUIRED] Split Node YouTube OAuth needs re-authentication") from exc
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
        response = resumable_upload(youtube, body, video, _creds().token, ep / "youtube_upload_progress.json")
        video_id = response["id"]
        _write_upload_progress(ep / "youtube_upload_progress.json", video, video.stat().st_size,
                               video.stat().st_size, "uploaded", video_id=video_id)
        pending = {"video_id": video_id, "title": title, "requested_privacy": args.privacy}
        pending_path.write_text(json.dumps(pending, indent=2), encoding="utf-8")
        print("[VIDEO] uploaded privately", video_id, flush=True)
    else:
        _write_upload_progress(ep / "youtube_upload_progress.json", video, video.stat().st_size,
                               video.stat().st_size, "uploaded", video_id=video_id)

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
                                         "selfDeclaredMadeForKids": False,
                                         # part="status" rewrites the whole status
                                         # block, so an omitted embeddable comes back
                                         # as False - which is exactly how EP033
                                         # shipped non-embeddable and made every
                                         # oEmbed-based delivery check 401.
                                         "embeddable": True}},
    ).execute()

    if packaging_module is None:
        import make_episode_packaging as packaging_module
    confession_episode = "confession" in str(meta.get("episode_kind") or meta.get("kind") or "").casefold()
    comment_text = packaging_module.pinned_comment_text(
        recommendation, confession=confession_episode,
        stories=packaging_module.load_stories(ep),
    )
    pinned_comment_result = _post_pinned_comment(youtube, video_id, comment_text)
    verified = youtube.videos().list(part="snippet,status,contentDetails", id=video_id).execute()
    got = (verified.get("items") or [{}])[0]
    description_verified = got.get("snippet", {}).get("description", "") == description
    ok = (got.get("snippet", {}).get("title") == title
          and description_verified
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
        "title_verified": got.get("snippet", {}).get("title") == title,
        "description_verified": description_verified,
        "pinned_comment": pinned_comment_result,
    }
    (ep / "youtube_upload_result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    pending_path.unlink(missing_ok=True)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
