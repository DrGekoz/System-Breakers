"""Set / replace the YouTube thumbnail on an ALREADY-PUBLISHED episode.

Used when a thumbnail must be regenerated (e.g. the on-image text was wrong)
and the live video needs the corrected one. It NEVER re-uploads the video - it
only calls `thumbnails().set` on the existing video id, verifies the channel is
Split Node, reads the result back, and updates `youtube_upload_result.json`.

`publishable`/upload state is not touched; the video itself is permanent.

    python tools/drs_set_thumbnail.py --episode episodes/episode_024
    python tools/drs_set_thumbnail.py --episode episodes/episode_024 --video-id Yy3qWVSF9B4
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
PY = ROOT / "python"
sys.path.insert(0, str(PY))

from googleapiclient.discovery import build  # noqa: E402
from googleapiclient.http import MediaFileUpload  # noqa: E402

import upload_episode_canonical as up  # noqa: E402


def _source_newer(src: Path, out: Path) -> bool:
    """True when `src` is newer than `out` (so the derived jpg is stale)."""
    try:
        return Path(src).stat().st_mtime > Path(out).stat().st_mtime
    except OSError:
        return True


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True)
    ap.add_argument("--video-id", default=None)
    ap.add_argument("--thumbnail", default=None,
                    help="thumbnail image (default: <ep>/thumbnail_youtube.jpg then thumbnail_codex.png)")
    args = ap.parse_args()

    ep = Path(args.episode)
    video_id = args.video_id
    if not video_id:
        rec = ep / "youtube_upload_result.json"
        if not rec.exists():
            raise SystemExit(f"no --video-id and no {rec}")
        video_id = json.loads(rec.read_text(encoding="utf-8")).get("video_id")
    if not video_id:
        raise SystemExit("could not resolve a video id")

    if args.thumbnail:
        source = Path(args.thumbnail)
    else:
        # thumbnail_codex.png is the freshly GENERATED master; the
        # thumbnail_youtube.jpg is only its derived YouTube copy, so the png
        # must win - preferring the jpg re-set the STALE image after a regen.
        source = next((p for p in (ep / "thumbnail_codex.png",
                                   ep / "thumbnail_final.jpg",
                                   ep / "thumbnail_youtube.jpg")
                       if p.exists()), None)
    if not source:
        raise SystemExit(f"no thumbnail image found in {ep}")

    jpg = up._thumbnail_jpeg(source, ep / "thumbnail_youtube.jpg", force=_source_newer(source, ep / "thumbnail_youtube.jpg"))
    creds = up._creds()
    yt = build("youtube", "v3", credentials=creds)

    owner = yt.channels().list(part="snippet", mine=True).execute()
    items = owner.get("items") or []
    if not items or items[0].get("id") != up.CHANNEL_ID:
        got = items[0].get("id") if items else None
        raise SystemExit(f"wrong channel: expected {up.CHANNEL_ID}, got {got}")

    resp = yt.thumbnails().set(
        videoId=video_id,
        media_body=MediaFileUpload(str(jpg), mimetype="image/jpeg"),
    ).execute()

    readback = yt.videos().list(part="snippet,status", id=video_id).execute()
    got_items = readback.get("items") or []
    if not got_items:
        raise SystemExit(f"thumbnail set returned but video {video_id} not readable")

    rec_path = ep / "youtube_upload_result.json"
    record = {}
    if rec_path.exists():
        try:
            record = json.loads(rec_path.read_text(encoding="utf-8"))
        except Exception:
            record = {}
    record.update({
        "video_id": video_id,
        "url": f"https://youtu.be/{video_id}",
        "watch_url": f"https://www.youtube.com/watch?v={video_id}",
        "thumbnail_set": True,
        "thumbnail_kind": resp.get("kind"),
        "thumbnail_replaced_at": datetime.now(timezone.utc).isoformat(),
        "thumbnail_source": str(source),
    })
    rec_path.write_text(json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")

    print(json.dumps({
        "video_id": video_id,
        "url": f"https://youtu.be/{video_id}",
        "thumbnail_source": str(jpg),
        "thumbnail_bytes": jpg.stat().st_size,
        "set_response_kind": resp.get("kind"),
        "readback_title": got_items[0].get("snippet", {}).get("title"),
        "readback_thumbnails": list((got_items[0].get("snippet", {}).get("thumbnails") or {}).keys()),
    }, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
