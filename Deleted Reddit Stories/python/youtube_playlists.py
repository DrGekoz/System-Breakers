"""Playlist assignment for Deleted Reddit Stories uploads.

Joe's rule (2026-10-09): a Reddit Horror Stories episode goes into the
"Reddit Horror Stories" playlist, and a confessions episode into the
"Reddit Confessions" playlist - both on the Split Node channel.

The episode KIND is read from `episode_kind.json`, written by `run_episode.py`
when the episode is prepared, because the queue cannot answer reliably at
publish time: `queue_admin repack` renumbers episodes, and a published episode
is purged from the queue entirely.

CLI:
    python python/youtube_playlists.py --list                 # playlists on the channel
    python python/youtube_playlists.py --episode episodes/episode_026   # dry: which playlist
    python python/youtube_playlists.py --episode <dir> --video-id <id>  # add it
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# kind -> playlist title
PLAYLIST_FOR_KIND = {
    "reddit_stories_submitted": "Reddit Horror Stories",
    "confessions_scraped": "Reddit Confessions",
    "original_fiction": "Split Node Originals",
    "creepypasta_fandom_wiki": "CreepyPasta Stories",
}
DEFAULT_KIND = "reddit_stories_submitted"
KIND_FILE = "episode_kind.json"


def _number_from(ep: Path) -> int | None:
    m = re.fullmatch(r"episode_(\d+)", Path(ep).name)
    return int(m.group(1)) if m else None


def kind_of(ep: Path | str, number: int | None = None) -> str:
    """The episode's content kind, strongest source first.

    1. `episode_kind.json` in the episode folder (authoritative - written at prep);
    2. the queue, by episode number (only valid while the episode is still queued);
    3. default: a submitted-stories episode.
    """
    ep = Path(ep)
    marker = ep / KIND_FILE
    if marker.exists():
        try:
            kind = str((json.loads(marker.read_text(encoding="utf-8")) or {}).get("kind") or "")
            if kind in PLAYLIST_FOR_KIND:
                return kind
        except (OSError, ValueError):
            pass
    num = number if number is not None else _number_from(ep)
    if num is not None:
        try:
            sys.path.insert(0, str(ROOT / "python"))
            import episode_queue
            return episode_queue.episode_type(num)
        except Exception:  # noqa: BLE001 - a purged/renumbered episode must not break upload
            pass
    return DEFAULT_KIND


def playlist_title_for(ep: Path | str, number: int | None = None) -> str:
    return PLAYLIST_FOR_KIND.get(kind_of(ep, number), PLAYLIST_FOR_KIND[DEFAULT_KIND])


# ------------------------------------------------------------------ API helpers

def _youtube():
    sys.path.insert(0, str(ROOT / "python"))
    from googleapiclient.discovery import build
    from upload_episode_canonical import _creds
    return build("youtube", "v3", credentials=_creds(), cache_discovery=False)


def list_playlists(youtube) -> list[dict]:
    out, token = [], None
    while True:
        r = youtube.playlists().list(part="snippet,contentDetails", mine=True,
                                     maxResults=50, pageToken=token).execute()
        out.extend(r.get("items", []))
        token = r.get("nextPageToken")
        if not token:
            break
    return out


def find_or_create(youtube, title: str) -> str:
    """The playlist id for `title`, creating it on the channel if missing."""
    wanted = title.strip().lower()
    for p in list_playlists(youtube):
        if (p["snippet"].get("title") or "").strip().lower() == wanted:
            return p["id"]
    created = youtube.playlists().insert(
        part="snippet,status",
        body={"snippet": {"title": title, "description": ""},
              "status": {"privacyStatus": "public"}}).execute()
    print(f"[PLAYLIST] created '{title}' ({created['id']})", flush=True)
    return created["id"]


def already_in(youtube, playlist_id: str, video_id: str) -> bool:
    token = None
    while True:
        r = youtube.playlistItems().list(part="contentDetails", playlistId=playlist_id,
                                         maxResults=50, pageToken=token).execute()
        for it in r.get("items", []):
            if (it.get("contentDetails") or {}).get("videoId") == video_id:
                return True
        token = r.get("nextPageToken")
        if not token:
            break
    return False


def add_video(youtube, ep: Path | str, video_id: str, number: int | None = None,
              retries: int = 4) -> dict:
    """Put `video_id` in this episode's playlist. Idempotent, retried."""
    title = playlist_title_for(ep, number)
    pid = find_or_create(youtube, title)
    if already_in(youtube, pid, video_id):
        return {"playlist": title, "playlist_id": pid, "added": False,
                "reason": "already in playlist"}
    last = None
    for attempt in range(1, retries + 1):
        try:
            youtube.playlistItems().insert(part="snippet", body={
                "snippet": {"playlistId": pid,
                            "resourceId": {"kind": "youtube#video", "videoId": video_id}}}
            ).execute()
            return {"playlist": title, "playlist_id": pid, "added": True, "attempt": attempt}
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt < retries:
                time.sleep(min(30, 5 * attempt))
    raise RuntimeError(f"playlist insert failed for {video_id} -> {title}: {last}")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--list", action="store_true", help="list the channel's playlists")
    ap.add_argument("--episode", help="episode folder, to show/populate its playlist")
    ap.add_argument("--video-id", help="with --episode: add this video to the playlist")
    args = ap.parse_args()

    if args.list:
        for p in list_playlists(_youtube()):
            print(f"  {p['id']}  {p['snippet']['title']}  "
                  f"({p['contentDetails']['itemCount']} videos)")
        return 0
    if args.episode:
        ep = Path(args.episode)
        print(json.dumps({"episode": ep.name, "kind": kind_of(ep),
                          "playlist": playlist_title_for(ep)}, indent=2))
        if args.video_id:
            print(json.dumps(add_video(_youtube(), ep, args.video_id), indent=2))
        return 0
    ap.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
