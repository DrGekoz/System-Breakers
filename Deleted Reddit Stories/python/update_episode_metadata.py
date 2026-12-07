"""Re-apply an episode's local metadata to its already-uploaded YouTube video.

The pipeline uploads once, but some metadata is only known to be wrong after the
fact - a regenerated title, a corrected description, a repaired tag list. This
re-applies `description_meta.json` (title, description, tags) to the existing
video instead of re-uploading a multi-gigabyte episode.

    python python/update_episode_metadata.py --episode episodes/episode_014
    python python/update_episode_metadata.py --episode episodes/episode_014 --video-id ABC123

It reads the current snippet first and only overwrites the fields it owns, so
category, made-for-kids flag and language are preserved rather than wiped by a
partial videos.update call.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
PY = ROOT / "python"
if str(PY) not in sys.path:
    sys.path.insert(0, str(PY))


def _video_id(ep: Path, override: str = "") -> str:
    if override:
        return override
    for name in ("youtube_upload_result.json", "upload_result.json"):
        path = ep / name
        if not path.exists():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        vid = str(data.get("video_id") or data.get("id") or "").strip()
        if vid:
            return vid
    raise SystemExit(f"no uploaded video id for {ep}; pass --video-id")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True)
    ap.add_argument("--video-id", default="")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    ep = Path(args.episode).resolve()
    meta_path = ep / "description_meta.json"
    if not meta_path.exists():
        raise SystemExit(f"missing {meta_path}")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    title = str(meta.get("title") or "").strip()
    description = str(meta.get("description") or "").strip()
    tags = [str(t) for t in (meta.get("upload_tags") or []) if str(t).strip()]
    if not title:
        raise SystemExit("description_meta.json has no title")

    import upload_episode_canonical as upc
    from googleapiclient.discovery import build

    youtube = build("youtube", "v3", credentials=upc._creds(), cache_discovery=False)
    vid = _video_id(ep, args.video_id)

    current = youtube.videos().list(part="snippet", id=vid).execute()
    items = current.get("items") or []
    if not items:
        raise SystemExit(f"video {vid} not found on this channel")
    snippet = items[0]["snippet"]
    before = {"title": snippet.get("title"), "tags": len(snippet.get("tags") or []),
              "description_chars": len(snippet.get("description") or "")}

    snippet["title"] = title
    snippet["description"] = description
    if tags:
        snippet["tags"] = tags

    if args.dry_run:
        print(json.dumps({"video_id": vid, "before": before,
                          "would_set": {"title": title, "tags": len(tags),
                                        "description_chars": len(description)}}, indent=2))
        return 0

    youtube.videos().update(part="snippet",
                            body={"id": vid, "snippet": snippet}).execute()

    # Read the change back - a 200 from update() is not proof the field landed.
    check = youtube.videos().list(part="snippet", id=vid).execute()
    after = (check.get("items") or [{}])[0].get("snippet", {})
    ok = after.get("title") == title
    print(json.dumps({
        "video_id": vid,
        "url": f"https://youtu.be/{vid}",
        "before": before,
        "after": {"title": after.get("title"),
                  "tags": len(after.get("tags") or []),
                  "description_chars": len(after.get("description") or "")},
        "verified": bool(ok),
    }, indent=2, ensure_ascii=False))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
