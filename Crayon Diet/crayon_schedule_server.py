#!/usr/bin/env python3
"""
Crayon Diet Schedule Server v4
================================
Local HTTP server that:
- Uploads videos to YouTube as PUBLIC (no native publishAt - avoids rate limits)
- Defers scheduled uploads: holds jobs, uploads & publishes AT the right time
- Background loop processes due upload jobs every 30s
- Maintains a short queue that drip-uploads every 2 hours
- Posts Discord announcement after each upload
- Persists queue and jobs to disk for crash recovery

Listen on port 8771. Run 24/7.

API:
  POST /upload       - Upload now (no publish_at) or defer to publish time
  POST /queue_short  - Add a short to the upload queue (2hr stagger)
  POST /schedule     - Schedule already-uploaded video for Discord announcement
  GET  /status       - View pending & completed jobs
  GET  /health       - Alive check
"""

import json
import os
import sys
import time
import threading
import urllib.request
import urllib.error
import hashlib
import mimetypes
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path

_PARENT = Path(__file__).resolve().parent.parent
if str(_PARENT) not in sys.path:
    sys.path.insert(0, str(_PARENT))
from cross_channel_descriptions import (
    description_for_pipeline,
    full_length_description_for_pipeline,
)

# -- Config -------------------------------------------------------
PORT = 8771
SCHEDULE_FILE = Path(__file__).parent / ".schedule_jobs.json"
QUEUE_FILE = Path(__file__).parent / "short_queue.json"
CREDENTIALS_FILE = Path.home() / ".youtube-upload-credentials.json"
# The Crayon Diet's own OAuth creds (Split Node's oauth overwrote the shared
# path - prefer the crayon backup so uploads always hit the right channel).
_CRAYON_CREDS = Path.home() / ".youtube-upload-credentials.json.crayondiet.bak"
if _CRAYON_CREDS.is_file():
    CREDENTIALS_FILE = _CRAYON_CREDS
CLIENT_SECRETS_FILE = Path(__file__).parent / "client_secret.json"
POLL_INTERVAL = 15  # seconds between checking due jobs
QUEUE_INTERVAL = 120  # seconds between checking short queue (2min)
SHORT_GAP_MINUTES = 120  # minutes between short uploads (2 hours)
YOUTUBE_SHORTS_PLAYLIST = "The Crayon Diet - Shorts"

# -- YouTube API Client (direct HTTP, no googleapiclient) ---------

def _get_token():
    """Get a valid access token from stored credentials.

    Supports both the google-auth format (access_token / token_expiry) used by
    the main pipeline and the legacy format (token / expiry).
    """
    if not CREDENTIALS_FILE.exists():
        print(f"[FATAL] Credentials not found at {CREDENTIALS_FILE}")
        return None
    try:
        with open(CREDENTIALS_FILE) as f:
            data = json.load(f)
        token = data.get("access_token") or data.get("token")
        expiry = data.get("token_expiry") or data.get("expiry")
        refresh_token = data.get("refresh_token")
        client_id = data.get("client_id")
        client_secret = data.get("client_secret")

        # Check if expired
        if expiry:
            try:
                exp_str = str(expiry).strip()
                if exp_str.endswith("Z"):
                    exp_str = exp_str[:-1] + "+00:00"
                exp_dt = datetime.fromisoformat(exp_str)
                if exp_dt.tzinfo is None:
                    exp_dt = exp_dt.replace(tzinfo=timezone.utc)
                if exp_dt <= datetime.now(timezone.utc):
                    # Refresh
                    if refresh_token and client_id and client_secret:
                        print("[AUTH] Token expired, refreshing...")
                        payload = urllib.parse.urlencode({
                            "client_id": client_id,
                            "client_secret": client_secret,
                            "refresh_token": refresh_token,
                            "grant_type": "refresh_token",
                        }).encode()
                        r = urllib.request.Request(
                            "https://oauth2.googleapis.com/token",
                            data=payload,
                            headers={"Content-Type": "application/x-www-form-urlencoded"}
                        )
                        with urllib.request.urlopen(r, timeout=30) as resp:
                            new_data = json.loads(resp.read())
                        token = new_data["access_token"]
                        if "refresh_token" in new_data:
                            data["refresh_token"] = new_data["refresh_token"]
                        data["access_token"] = token
                        data["token"] = token
                        data["token_expiry"] = (datetime.now(timezone.utc) +
                                                timedelta(seconds=new_data.get("expires_in", 3600))).isoformat()
                        data["expiry"] = data["token_expiry"]
                        with open(CREDENTIALS_FILE, "w") as f:
                            json.dump(data, f, indent=2)
                        print("[AUTH] Token refreshed")
            except Exception as e:
                print(f"[AUTH] Token check/refresh failed: {e}")
                return None
        return token
    except Exception as e:
        print(f"[FATAL] Could not read credentials: {e}")
        return None


def _upload_video(token: str, video_path: str, title: str, description: str,
                  tags: list[str], publish_at: str | None = None,
                  is_short: bool = False) -> str | None:
    """Upload a video to YouTube as PUBLIC (no native publishAt scheduling).

    Native YouTube scheduling (private + publishAt) is intentionally NOT used
    because it triggers upload rate limits. Instead the schedule server holds
    the job and calls this AT the publish time, so the upload itself publishes
    immediately. publish_at is accepted for API compatibility but ignored.
    Returns video_id on success, None on failure.
    """
    if is_short:
        description = description_for_pipeline(description, "crayon-diet")
    else:
        description = full_length_description_for_pipeline(
            description, "crayon-diet", tags=tags, context=title
        )
    if not os.path.isfile(video_path):
        print(f"  [UPLOAD] File not found: {video_path}")
        return None

    file_size = os.path.getsize(video_path)
    mime_type = "video/mp4"

    # Build request body
    all_tags = tags[:]
    if is_short:
        all_tags += ["shorts", "youtubeshorts"]

    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": all_tags,
            "categoryId": "24",
        },
        "status": {
            "privacyStatus": "public",
            "embeddable": True,
            "selfDeclaredMadeForKids": False,
        },
    }
    # NOTE: No publishAt here. Upload happens at the scheduled time -> goes live immediately.

    try:
        # Step 1: Initiate resumable upload
        headers_init = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "X-Upload-Content-Length": str(file_size),
            "X-Upload-Content-Type": mime_type,
        }
        req = urllib.request.Request(
            "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
            data=json.dumps(body).encode(),
            headers=headers_init,
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            if r.status != 200:
                print(f"  [UPLOAD] Init failed (HTTP {r.status})")
                return None
            upload_url = r.headers.get("Location")
            if not upload_url:
                print("  [UPLOAD] No upload URL in response")
                return None

        # Step 2: Upload file in chunks
        chunk_size = 256 * 1024  # 256KB
        bytes_sent = 0
        completed_vid = None  # set if a chunk response already returned the final video
        with open(video_path, "rb") as f:
            while bytes_sent < file_size:
                chunk = f.read(chunk_size)
                if not chunk:
                    break
                start = bytes_sent
                end = bytes_sent + len(chunk) - 1
                content_range = f"bytes {start}-{end}/{file_size}"

                for attempt in range(3):
                    try:
                        put_req = urllib.request.Request(
                            upload_url,
                            data=chunk,
                            headers={
                                "Content-Length": str(len(chunk)),
                                "Content-Range": content_range,
                            },
                            method="PUT"
                        )
                        with urllib.request.urlopen(put_req, timeout=120) as put_resp:
                            if put_resp.status in (200, 201):
                                # Upload already complete - final response has the video
                                result = json.loads(put_resp.read())
                                completed_vid = result.get("id")
                                break
                            if put_resp.status != 308:
                                if attempt < 2:
                                    time.sleep(2)
                                    continue
                            break
                    except urllib.error.HTTPError as e:
                        # HTTP 308 = Resume Incomplete = chunk accepted, keep going
                        if e.code == 308:
                            break
                        if attempt < 2:
                            time.sleep(2)
                            continue
                        raise
                    except (urllib.error.URLError, OSError):
                        if attempt < 2:
                            time.sleep(2)
                            continue
                        raise

                bytes_sent += len(chunk)

        # Step 3: Get result
        if completed_vid:
            print(f"  [OK] Uploaded: https://youtu.be/{completed_vid}")
            return completed_vid
        try:
            final_req = urllib.request.Request(upload_url, method="PUT")
            with urllib.request.urlopen(final_req, timeout=30) as final_resp:
                if final_resp.status in (200, 201):
                    result = json.loads(final_resp.read())
                    vid = result.get("id")
                    if vid:
                        print(f"  [OK] Uploaded: https://youtu.be/{vid}")
                        return vid
        except urllib.error.HTTPError as e:
            # If 200-level from chunk upload, parse the response
            if e.code in (200, 201):
                result = json.loads(e.read())
                vid = result.get("id")
                if vid:
                    print(f"  [OK] Uploaded: https://youtu.be/{vid}")
                    return vid
            print(f"  [UPLOAD] Finalize failed (HTTP {e.code})")
            return None

        print("  [UPLOAD] Could not determine video ID")
        return None

    except Exception as e:
        print(f"  [UPLOAD] Error: {e}")
        return None


def _upload_thumbnail(token: str, video_id: str, thumbnail_path: str) -> bool:
    """Upload a thumbnail for an already-published video."""
    if not os.path.isfile(thumbnail_path):
        return False
    try:
        boundary = "----ThumbnailBoundary" + hashlib.md5(str(time.time()).encode()).hexdigest()[:16]
        with open(thumbnail_path, "rb") as f:
            img_data = f.read()
        body = (
            f"--{boundary}\r\n"
            f"Content-Disposition: form-data; name=\"thumbnail\"; filename=\"thumb.png\"\r\n"
            f"Content-Type: image/png\r\n\r\n"
        ).encode("utf-8") + img_data + f"\r\n--{boundary}--\r\n".encode("utf-8")

        req = urllib.request.Request(
            f"https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId={video_id}&uploadType=multipart",
            data=body,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "Content-Length": str(len(body)),
            },
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            if r.status == 200:
                print(f"  [THUMB] Thumbnail uploaded for {video_id}")
                return True
            print(f"  [THUMB] Upload failed (HTTP {r.status})")
            return False
    except Exception as e:
        print(f"  [THUMB] Error: {e}")
        return False


def _add_video_to_playlist(token: str, video_id: str, playlist_title: str) -> bool:
    """Find or create a playlist by title, then add the video to it.
    Uses raw HTTP (no googleapiclient)."""
    try:
        # Step 1: Search for existing playlist by title
        req = urllib.request.Request(
            "https://www.googleapis.com/youtube/v3/playlists?part=snippet&mine=true&maxResults=50",
            headers={"Authorization": f"Bearer {token}"},
            method="GET"
        )
        playlist_id = None
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read())
            for item in data.get("items", []):
                if item["snippet"]["title"] == playlist_title:
                    playlist_id = item["id"]
                    break

        if not playlist_id:
            # Step 2: Create the playlist
            print(f"  [PLAYLIST] Creating '{playlist_title}'...")
            body = json.dumps({
                "snippet": {
                    "title": playlist_title,
                    "description": "Auto-curated shorts from The Crayon Diet",
                },
                "status": {"privacyStatus": "public"}
            }).encode()
            req = urllib.request.Request(
                "https://www.googleapis.com/youtube/v3/playlists?part=snippet,status",
                data=body,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json"
                },
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=15) as r:
                if r.status in (200, 201):
                    result = json.loads(r.read())
                    playlist_id = result.get("id")
                    print(f"  [PLAYLIST] Created: {playlist_title} ({playlist_id})")
                else:
                    print(f"  [PLAYLIST] Failed to create (HTTP {r.status})")
                    return False

        if playlist_id:
            # Step 3: Add video to playlist
            body = json.dumps({
                "snippet": {
                    "playlistId": playlist_id,
                    "resourceId": {
                        "kind": "youtube#video",
                        "videoId": video_id
                    }
                }
            }).encode()
            req = urllib.request.Request(
                "https://www.googleapis.com/youtube/v3/playlistItems?part=snippet",
                data=body,
                headers={
                    "Authorization": f"Bearer {token}",
                    "Content-Type": "application/json"
                },
                method="POST"
            )
            with urllib.request.urlopen(req, timeout=15) as r:
                if r.status in (200, 201):
                    print(f"  [PLAYLIST] Added to '{playlist_title}'")
                    return True
                else:
                    print(f"  [PLAYLIST] Failed to add (HTTP {r.status})")
                    return False
        return False
    except urllib.error.HTTPError as e:
        body = e.read().decode()[:200]
        print(f"  [PLAYLIST] HTTP {e.code}: {body}")
        return False
    except Exception as e:
        print(f"  [PLAYLIST] Error: {e}")
        return False


# -- Discord Bot API -----------------------------------------------

def send_discord_announcement(bot_token: str, channel_ids: list[str],
                              title: str, video_id: str,
                              episode_num: int = 0,
                              description: str = ""):
    """Post a Discord announcement via bot REST API to all channels.

    Uses the video's own YouTube description as the announcement body,
    wrapped in a hype line at top + bottom, with the YouTube link.
    """
    if not bot_token or not channel_ids:
        return False, "No bot token or channel IDs"

    video_url = f"https://youtu.be/{video_id}"
    body = (description or title).strip()
    content = (
        f"NEW EPISODE IS LIVE ON YOUTUBE!\n\n"
        f"{body}\n\n"
        f"Watch the full episode now, and join the Discord for early access to future episodes!\n\n"
        f"{video_url}"
    )

    headers = {
        "Authorization": f"Bot {bot_token}",
        "Content-Type": "application/json",
        "User-Agent": "DiscordBot (https://discord.gg/RTjfPRHddB, 1.0)",
    }
    payload = {"content": content}

    posted = 0
    errors = []
    for cid in channel_ids:
        cid = cid.strip()
        if not cid:
            continue
        try:
            url = f"https://discord.com/api/v10/channels/{cid}/messages"
            data = json.dumps(payload).encode("utf-8")
            req = urllib.request.Request(url, data=data, headers=headers, method="POST")
            with urllib.request.urlopen(req, timeout=15) as r:
                if r.status in (200, 201, 204):
                    posted += 1
                else:
                    errors.append(f"Channel {cid}: HTTP {r.status}")
        except urllib.error.HTTPError as e:
            body = e.read().decode()[:100]
            errors.append(f"Channel {cid}: {e.code} {body}")
        except Exception as e:
            errors.append(f"Channel {cid}: {e}")

    if posted > 0:
        msg = f"Discord announcement sent to {posted}/{len(channel_ids)} channels"
        if errors:
            msg += f" ({len(errors)} failed)"
        print(f"  [DISCORD] {msg}")
        return True, msg
    else:
        msg = f"Discord: all channels failed: {'; '.join(errors[:3])}"
        print(f"  [DISCORD] {msg}")
        return False, msg


# -- Schedule Manager ---------------------------------------------

class ScheduleManager:
    """Manages scheduled upload jobs + short queue with persistence."""

    def __init__(self):
        self.jobs = {}  # Regular schedule jobs (made public)
        self.upload_jobs = {}  # Upload + schedule jobs
        self.short_queue = []  # Short drip-feed queue
        self.lock = threading.Lock()
        self._load()

    def _load(self):
        if SCHEDULE_FILE.exists():
            try:
                data = json.loads(SCHEDULE_FILE.read_text())
                with self.lock:
                    self.jobs = data.get("jobs", {})
                    self.upload_jobs = data.get("upload_jobs", {})
                print(f"[LOAD] {len(self.jobs)} schedule jobs, {len(self.upload_jobs)} upload jobs")
            except Exception as e:
                print(f"[WARN] Could not load schedule file: {e}")
        if QUEUE_FILE.exists():
            try:
                self.short_queue = json.loads(QUEUE_FILE.read_text())
                print(f"[LOAD] {len(self.short_queue)} queued shorts")
            except Exception as e:
                print(f"[WARN] Could not load queue file: {e}")

    def _save(self):
        try:
            data = {"jobs": self.jobs, "upload_jobs": self.upload_jobs}
            tmp = SCHEDULE_FILE.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, indent=2, default=str))
            tmp.replace(SCHEDULE_FILE)
        except Exception as e:
            print(f"[ERROR] Failed to save schedule: {e}")
        try:
            QUEUE_FILE.write_text(json.dumps(self.short_queue, indent=2))
        except Exception as e:
            print(f"[ERROR] Failed to save queue: {e}")

    # -- Legacy: make unlisted->public at scheduled time --
    def add_publish_job(self, video_id: str, publish_at: str, title: str,
                         discord_bot_token: str = "",
                         discord_channel_ids: list[str] | None = None,
                         description: str = "",
                         episode_num: int = 0):
        """Add a job to make an already-uploaded video public at a specific time."""
        job_id = f"pub_{video_id}_{int(time.time())}"
        try:
            dt = datetime.fromisoformat(publish_at.replace("Z", "+00:00"))
        except Exception as e:
            return {"status": "error", "message": f"Invalid publish_at: {e}"}

        job = {
            "job_id": job_id, "video_id": video_id, "publish_at": dt.isoformat(),
            "title": title, "discord_bot_token": discord_bot_token,
            "discord_channel_ids": discord_channel_ids or [],
            "description": description, "episode_num": episode_num,
            "status": "pending", "created_at": datetime.now(timezone.utc).isoformat(),
            "result": ""
        }
        with self.lock:
            self.jobs[job_id] = job
            self._save()
        print(f"[PUBLISH] Job {job_id}: '{title}' -> public at {dt.isoformat()}")
        return {"status": "ok", "job_id": job_id, "publish_at": dt.isoformat()}

    # -- New: upload + native schedule --
    def add_upload_job(self, video_path: str, title: str, description: str,
                        tags: list[str], publish_at: str | None = None,
                        episode_num: int = 0, is_short: bool = False,
                        short_num: int = 0,
                        thumbnail_path: str = "",
                        discord_bot_token: str = "",
                        discord_channel_ids: list[str] | None = None):
        """Add a job to upload a video to YouTube with optional scheduling."""
        job_id = f"up_{hashlib.md5(video_path.encode()[:16]).hexdigest()}_{int(time.time())}"
        job = {
            "job_id": job_id, "video_path": video_path, "title": title,
            "description": description, "tags": tags,
            "publish_at": publish_at, "episode_num": episode_num,
            "is_short": is_short, "short_num": short_num,
            "thumbnail_path": thumbnail_path,
            "discord_bot_token": discord_bot_token,
            "discord_channel_ids": discord_channel_ids or [],
            "status": "pending", "created_at": datetime.now(timezone.utc).isoformat(),
            "result": "", "video_id": None
        }
        with self.lock:
            self.upload_jobs[job_id] = job
            self._save()
        print(f"[UPLOAD] Job {job_id}: '{title}' queued{' at ' + publish_at if publish_at else ''}")
        return {"status": "ok", "job_id": job_id}

    # -- Short queue management --
    def add_short_to_queue(self, video_path: str, title: str, description: str,
                           tags: list[str], episode_num: int, short_num: int,
                           discord_bot_token: str = "",
                           discord_channel_ids: list[str] | None = None):
        """Add a short to the drip-feed queue. Calculates publish time."""
        # Find next available 2-hour slot
        now = datetime.now(timezone.utc)
        latest = now
        for item in self.short_queue:
            pa = item.get("publish_at")
            if pa:
                try:
                    dt = datetime.fromisoformat(pa.replace("Z", "+00:00"))
                    if dt > latest:
                        latest = dt
                except:
                    pass
        if latest < now:
            latest = now
        if not self.short_queue:
            next_time = now + timedelta(minutes=2)
        else:
            next_time = latest + timedelta(minutes=SHORT_GAP_MINUTES)
        publish_at = next_time.strftime("%Y-%m-%dT%H:%M:%SZ")

        entry = {
            "video_path": video_path, "title": title, "description": description,
            "tags": tags, "episode_num": episode_num, "short_num": short_num,
            "publish_at": publish_at, "video_id": None, "status": "pending",
            "discord_bot_token": discord_bot_token,
            "discord_channel_ids": discord_channel_ids or [],
            "created_at": now.isoformat()
        }
        with self.lock:
            self.short_queue.append(entry)
            self._save()
        print(f"[QUEUE] Short {episode_num}#{short_num}: '{title}' -> scheduled at {publish_at}")
        return {"status": "ok", "publish_at": publish_at}

    def process_short_queue(self):
        """Upload the next DUE pending item from the short queue (public upload)."""
        token = _get_token()
        if not token:
            return

        with self.lock:
            pending = [e for e in self.short_queue if e["status"] == "pending"]
            if not pending:
                return
            # Only process entries whose publish time has arrived
            now = datetime.now(timezone.utc)
            entry = None
            for e in pending:
                pa = e.get("publish_at")
                if not pa:
                    entry = e
                    break
                try:
                    if datetime.fromisoformat(pa.replace("Z", "+00:00")) <= now:
                        entry = e
                        break
                except Exception:
                    entry = e
                    break
            if not entry:
                return  # nothing due yet

        print(f"\n[QUEUE] Processing short {entry['episode_num']}#{entry['short_num']}: {entry['title']}")
        vid = _upload_video(
            token, entry["video_path"], entry["title"], entry["description"],
            entry["tags"], publish_at=None, is_short=True  # public, at the right time
        )
        if vid:
            with self.lock:
                for e in self.short_queue:
                    if e["video_path"] == entry["video_path"]:
                        e["status"] = "uploaded"
                        e["video_id"] = vid
                        break
                self._save()
            # Add to shorts playlist
            _add_video_to_playlist(token, vid, YOUTUBE_SHORTS_PLAYLIST)
            # Discord announcement 60s after upload
            print(f"  [DISCORD] Waiting 60s before posting announcement...")
            time.sleep(60)
            bt = entry.get("discord_bot_token", "")
            ci = entry.get("discord_channel_ids", [])
            if bt and ci:
                send_discord_announcement(bt, ci, entry["title"], vid,
                                          entry["episode_num"])
        else:
            with self.lock:
                for e in self.short_queue:
                    if e["video_path"] == entry["video_path"]:
                        e["status"] = "failed"
                        break
                self._save()

    def get_due_publish_jobs(self):
        """Get legacy publish jobs that are due."""
        now = datetime.now(timezone.utc)
        due = []
        with self.lock:
            for job_id, job in self.jobs.items():
                if job["status"] != "pending":
                    continue
                try:
                    pub_at = datetime.fromisoformat(job["publish_at"])
                    if pub_at <= now:
                        due.append(job)
                except:
                    continue
        return due

    def mark_completed(self, job_id: str, success: bool, message: str = ""):
        with self.lock:
            if job_id in self.jobs:
                self.jobs[job_id]["status"] = "completed" if success else "failed"
                self.jobs[job_id]["result"] = message
                self.jobs[job_id]["completed_at"] = datetime.now(timezone.utc).isoformat()
                self._save()

    def get_pending_publishes(self):
        with self.lock:
            pending = [j for j in self.jobs.values() if j["status"] == "pending"]
            pending.sort(key=lambda j: j.get("publish_at", ""))
            return pending

    def get_upload_jobs(self):
        with self.lock:
            return list(self.upload_jobs.values())

    def get_short_queue(self):
        with self.lock:
            return list(self.short_queue)

    def get_completed(self, limit=20):
        with self.lock:
            done = [j for j in self.jobs.values() if j["status"] != "pending"]
            done.sort(key=lambda j: j.get("completed_at", ""), reverse=True)
            return done[:limit]

    # -- Upload job processing --
    def get_pending_upload_jobs(self):
        """Get all upload jobs with pending status."""
        with self.lock:
            pending = [j for j in self.upload_jobs.values() if j.get("status") == "pending"]
            pending.sort(key=lambda j: j.get("created_at", ""))
            return pending

    def mark_upload_result(self, job_id: str, success: bool, video_id: str = "", message: str = ""):
        """Mark an upload job as completed or failed."""
        with self.lock:
            if job_id in self.upload_jobs:
                self.upload_jobs[job_id]["status"] = "completed" if success else "failed"
                self.upload_jobs[job_id]["video_id"] = video_id
                self.upload_jobs[job_id]["result"] = message
                self.upload_jobs[job_id]["completed_at"] = datetime.now(timezone.utc).isoformat()
                self._save()
                return True
        return False

    def process_pending_uploads(self):
        """Process upload jobs that are DUE (publish time reached or no publish_at).

        Uploads at the scheduled time as a normal public upload (no native
        YouTube publishAt scheduling - that triggers rate limits).
        """
        token = _get_token()
        if not token:
            return

        pending = self.get_pending_upload_jobs()
        if not pending:
            return

        now = datetime.now(timezone.utc)
        for job in pending:
            # Skip jobs whose publish time hasn't arrived yet
            pa = job.get("publish_at")
            if pa:
                try:
                    pub_dt = datetime.fromisoformat(pa.replace("Z", "+00:00"))
                    if pub_dt > now:
                        continue
                except Exception:
                    pass

            jid = job["job_id"]
            vpath = job["video_path"]
            print(f"\n  [UPLOAD] Processing: {job['title']}")
            if not os.path.isfile(vpath):
                print(f"  [UPLOAD] File not found: {vpath}, marking failed")
                self.mark_upload_result(jid, False, "", f"File not found: {vpath}")
                continue

            vid = _upload_video(
                token, vpath, job["title"], job["description"],
                job.get("tags", []),
                publish_at=None,  # upload as public now
                is_short=job.get("is_short", False)
            )
            if vid:
                ep_num = job.get("episode_num", 0)
                print(f"  [UPLOAD] {job['title']} -> https://youtu.be/{vid}")
                thumb_path = job.get("thumbnail_path", "")
                if not thumb_path or not os.path.isfile(thumb_path) or not _upload_thumbnail(token, vid, thumb_path):
                    self.mark_upload_result(jid, False, vid, "Video uploaded but custom thumbnail attachment failed")
                    print("  [FAIL] Custom thumbnail attachment failed")
                    continue
                self.mark_upload_result(jid, True, vid, "Uploaded successfully with custom thumbnail")

                # Add to shorts playlist
                if job.get("is_short", False):
                    _add_video_to_playlist(token, vid, YOUTUBE_SHORTS_PLAYLIST)

                # Discord announcement after short delay
                bt = job.get("discord_bot_token", "")
                ci = job.get("discord_channel_ids", [])
                if bt and ci:
                    print(f"  [DISCORD] Waiting 60s before posting announcement...")
                    time.sleep(60)
                    send_discord_announcement(bt, ci, job["title"], vid, ep_num)
            else:
                self.mark_upload_result(jid, False, "", "YouTube upload failed")
                print(f"  [UPLOAD] Failed: {job['title']}")


# -- Background Loops ---------------------------------------------

def scheduler_loop(scheduler: ScheduleManager):
    """Check for due publish jobs every POLL_INTERVAL seconds."""
    print(f"[PUBLISHER] Running (check every {POLL_INTERVAL}s)")
    while True:
        try:
            due = scheduler.get_due_publish_jobs()
            for job in due:
                print(f"\n[EXECUTE PUBLISH] {job['title']}")
                success, msg = True, f"Published: {job['video_id']}"
                print(f"  [YT] {msg}")
                bt = job.get("discord_bot_token", "")
                ci = job.get("discord_channel_ids", [])
                if bt and ci:
                    send_discord_announcement(
                        bt, ci, job["title"], job["video_id"],
                        job.get("episode_num", 0), job.get("description", "")
                    )
                scheduler.mark_completed(job["job_id"], True, msg)
        except Exception as e:
            print(f"[PUBLISHER ERROR] {e}")
            import traceback
            traceback.print_exc()
        time.sleep(POLL_INTERVAL)


def queue_loop(scheduler: ScheduleManager):
    """Process the short queue every QUEUE_INTERVAL seconds."""
    print(f"[QUEUELOOP] Running (check every {QUEUE_INTERVAL}s)")
    while True:
        try:
            scheduler.process_short_queue()
        except Exception as e:
            print(f"[QUEUELOOP ERROR] {e}")
        time.sleep(QUEUE_INTERVAL)


def upload_loop(scheduler: ScheduleManager):
    """Process pending upload jobs every 30 seconds."""
    print(f"[UPLOADLOOP] Running (check every 30s)")
    while True:
        try:
            scheduler.process_pending_uploads()
        except Exception as e:
            print(f"[UPLOADLOOP ERROR] {e}")
        time.sleep(30)


# -- HTTP Server ---------------------------------------------------

class ScheduleHTTPHandler(BaseHTTPRequestHandler):
    scheduler = None

    def log_message(self, format, *args):
        if "/health" not in args[0]:
            print(f"[HTTP] {self.client_address[0]} - {format % args}")

    def _send_json(self, data, status=200):
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(json.dumps(data, default=str).encode("utf-8"))

    def _read_body(self):
        length = int(self.headers.get("Content-Length", 0))
        if length == 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/")

        if path == "/health":
            self._send_json({
                "status": "ok", "service": "crayon-diet-schedule-server-v2",
                "pending_publishes": len(self.scheduler.get_pending_publishes()),
                "upload_jobs": len(self.scheduler.get_upload_jobs()),
                "short_queue": len(self.scheduler.get_short_queue()),
                "time": datetime.now(timezone.utc).isoformat()
            })
        elif path == "/status":
            self._send_json({
                "pending_publishes": self.scheduler.get_pending_publishes(),
                "upload_jobs": self.scheduler.get_upload_jobs(),
                "short_queue": self.scheduler.get_short_queue(),
                "completed": self.scheduler.get_completed(20),
            })
        else:
            self._send_json({"error": "Not found"}, 404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path.rstrip("/")

        if path == "/publish":
            """Legacy: make an already-uploaded video public at a time."""
            try:
                body = self._read_body()
            except Exception as e:
                self._send_json({"status": "error", "message": f"Invalid JSON: {e}"}, 400)
                return
            required = ["video_id", "publish_at", "title"]
            missing = [r for r in required if r not in body]
            if missing:
                self._send_json({"status": "error", "message": f"Missing: {', '.join(missing)}"}, 400)
                return
            bot_token = body.get("discord_bot_token", body.get("discord_webhook", ""))
            channel_ids = body.get("discord_channel_ids", [])
            result = self.scheduler.add_publish_job(
                video_id=body["video_id"], publish_at=body["publish_at"],
                title=body["title"], discord_bot_token=bot_token,
                discord_channel_ids=channel_ids,
                description=body.get("description", ""),
                episode_num=body.get("episode_num", 0)
            )
            self._send_json(result, 200 if result.get("status") == "ok" else 400)

        elif path == "/upload":
            """Upload a video. If publish_at is set, defer to the background
            loop which uploads AS PUBLIC at the scheduled time (no native
            YouTube publishAt scheduling - rate limited). Otherwise upload now.
            """
            try:
                body = self._read_body()
            except Exception as e:
                self._send_json({"status": "error", "message": f"Invalid JSON: {e}"}, 400)
                return
            required = ["video_path", "title", "description", "tags"]
            missing = [r for r in required if r not in body]
            if missing:
                self._send_json({"status": "error", "message": f"Missing: {', '.join(missing)}"}, 400)
                return

            publish_at = body.get("publish_at")

            if publish_at:
                # Deferred: queue for background upload at the scheduled time
                result = self.scheduler.add_upload_job(
                    video_path=body["video_path"], title=body["title"],
                    description=body["description"], tags=body["tags"],
                    publish_at=publish_at,
                    episode_num=body.get("episode_num", 0),
                    is_short=body.get("is_short", False),
                    short_num=body.get("short_num", 0),
                    thumbnail_path=body.get("thumbnail_path", ""),
                    discord_bot_token=body.get("discord_bot_token", body.get("discord_webhook", "")),
                    discord_channel_ids=body.get("discord_channel_ids", [])
                )
                if result.get("status") == "ok":
                    result["scheduled"] = True
                    result["publish_at"] = publish_at
                    result["message"] = f"Deferred - will upload & publish at {publish_at}"
                self._send_json(result, 200 if result.get("status") == "ok" else 400)
                return

            # No publish_at -> upload immediately as public
            sync = body.get("sync", True)  # Default: synchronous upload

            if sync:
                # Upload immediately and wait for result
                token = _get_token()
                if not token:
                    self._send_json({"status": "error", "message": "Could not get YouTube token"}, 401)
                    return

                vpath = body["video_path"]
                if not os.path.isfile(vpath):
                    self._send_json({"status": "error", "message": f"File not found: {vpath}"}, 400)
                    return

                print(f"\n  [UPLOAD] Synchronous upload: {body['title']}")
                vid = _upload_video(
                    token, vpath, body["title"], body["description"],
                    body["tags"],
                    publish_at=None,  # public immediately
                    is_short=body.get("is_short", False)
                )
                if vid:
                    ep_num = body.get("episode_num", 0)

                    thumb_path = body.get("thumbnail_path", "")
                    if not thumb_path or not os.path.isfile(thumb_path) or not _upload_thumbnail(token, vid, thumb_path):
                        print("  [FAIL] Video uploaded but custom thumbnail attachment failed")
                        return

                    # Add to shorts playlist
                    if body.get("is_short", False):
                        _add_video_to_playlist(token, vid, YOUTUBE_SHORTS_PLAYLIST)

                    # Discord announcement in background thread (uploads are public
                    # immediately, no 60s processing delay - don't block the response)
                    bt = body.get("discord_bot_token", body.get("discord_webhook", ""))
                    ci = body.get("discord_channel_ids", [])
                    if bt and ci:
                        def _announce(bot_tok=bt, chans=ci, ttl=body["title"], vid_id=vid, ep=ep_num,
                                      desc=body.get("description", "")):
                            try:
                                time.sleep(10)
                                send_discord_announcement(bot_tok, chans, ttl, vid_id, ep, desc)
                            except Exception as e:
                                print(f"  [DISCORD] Background announce error: {e}")
                        threading.Thread(target=_announce, daemon=True).start()

                    self._send_json({
                        "status": "ok",
                        "video_id": vid,
                        "youtube_url": f"https://youtu.be/{vid}",
                        "publish_at": body.get("publish_at", ""),
                    })
                else:
                    self._send_json({"status": "error", "message": "YouTube upload failed"}, 500)
            else:
                # Async: queue for background upload loop
                result = self.scheduler.add_upload_job(
                    video_path=body["video_path"], title=body["title"],
                    description=body["description"], tags=body["tags"],
                    publish_at=body.get("publish_at"),
                    episode_num=body.get("episode_num", 0),
                    is_short=body.get("is_short", False),
                    short_num=body.get("short_num", 0),
                    thumbnail_path=body.get("thumbnail_path", ""),
                    discord_bot_token=body.get("discord_bot_token", body.get("discord_webhook", "")),
                    discord_channel_ids=body.get("discord_channel_ids", [])
                )
                self._send_json(result, 200 if result.get("status") == "ok" else 400)

        elif path == "/schedule":
            """Schedule an already-uploaded video (video_id provided).
            Used by the main pipeline's _send_to_schedule_server() fallback.
            The schedule server now does native publishAt, so this just records the job
            and waits for the publish time to send Discord announcement.
            """
            try:
                body = self._read_body()
            except Exception as e:
                self._send_json({"status": "error", "message": f"Invalid JSON: {e}"}, 400)
                return
            required = ["video_id", "publish_at", "title"]
            missing = [r for r in required if r not in body]
            if missing:
                self._send_json({"status": "error", "message": f"Missing: {', '.join(missing)}"}, 400)
                return
            bot_token = body.get("discord_bot_token", body.get("discord_webhook", ""))
            channel_ids = body.get("discord_channel_ids", [])
            result = self.scheduler.add_publish_job(
                video_id=body["video_id"], publish_at=body["publish_at"],
                title=body["title"], discord_bot_token=bot_token,
                discord_channel_ids=channel_ids,
                description=body.get("description", ""),
                episode_num=body.get("episode_num", 0)
            )
            self._send_json(result, 200 if result.get("status") == "ok" else 400)

        elif path == "/queue_short":
            """Add a short to the drip-feed queue."""
            try:
                body = self._read_body()
            except Exception as e:
                self._send_json({"status": "error", "message": f"Invalid JSON: {e}"}, 400)
                return
            required = ["video_path", "title", "description", "tags", "episode_num", "short_num"]
            missing = [r for r in required if r not in body]
            if missing:
                self._send_json({"status": "error", "message": f"Missing: {', '.join(missing)}"}, 400)
                return
            result = self.scheduler.add_short_to_queue(
                video_path=body["video_path"], title=body["title"],
                description=body["description"], tags=body["tags"],
                episode_num=body["episode_num"], short_num=body["short_num"],
                discord_bot_token=body.get("discord_bot_token", body.get("discord_webhook", "")),
                discord_channel_ids=body.get("discord_channel_ids", [])
            )
            self._send_json(result, 200 if result.get("status") == "ok" else 400)

        else:
            self._send_json({"error": "Not found"}, 404)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()


def main():
    print(r"""
  ==============================================
    CRAYON DIET SCHEDULE SERVER v4
    Uploads + publishes AT the scheduled time
    No native YouTube scheduling (rate limits)
    Short queue drip-feed (every 2 hours)
    Discord announcements
    Port 8771
  ==============================================
    """)

    scheduler = ScheduleManager()
    ScheduleHTTPHandler.scheduler = scheduler

    # Background threads
    t1 = threading.Thread(target=scheduler_loop, args=(scheduler,), daemon=True)
    t1.start()
    t2 = threading.Thread(target=queue_loop, args=(scheduler,), daemon=True)
    t2.start()
    t3 = threading.Thread(target=upload_loop, args=(scheduler,), daemon=True)
    t3.start()

    # Threading so long uploads don't block /health, /status or new jobs
    server = ThreadingHTTPServer(("0.0.0.0", PORT), ScheduleHTTPHandler)
    print(f"[SERVER] Listening on http://0.0.0.0:{PORT}")
    print(f"[SERVER] Endpoints:")
    print(f"  POST /upload       - Upload now, or defer to publish at scheduled time")
    print(f"  POST /schedule     - Schedule already-uploaded video for Discord announcement")
    print(f"  POST /queue_short  - Add short to drip-feed queue (2hr spacing)")
    print(f"  GET  /status       - View all jobs & queues")
    print(f"  GET  /health       - Alive check")
    print(f"")
    print(f"[SERVER] Deferred jobs upload AS PUBLIC at their scheduled time")
    print(f"[SERVER] Upload loop: processes due uploads every 30s")
    print(f"\n[SERVER] Ready.")

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print(f"\n[SERVER] Shutting down...")
        server.shutdown()


if __name__ == "__main__":
    main()
