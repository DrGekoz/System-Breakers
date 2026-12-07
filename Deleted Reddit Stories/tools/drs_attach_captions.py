"""Attach a built captions.srt to an already-published episode.

`upload_episode_canonical.py` attaches captions only when captions.srt exists
AT UPLOAD TIME. ep18's captions were built after the upload, so the video went
live with caption_id: null. This attaches them to the existing video_id and
writes the id back into youtube_upload_result.json, without re-uploading.

    python tools/drs_attach_captions.py --episode episodes/episode_018
"""
import argparse, json, sys
from pathlib import Path

ROOT = Path(r"F:\aaaaaVIBECODING\System Breakers\Deleted Reddit Stories")
sys.path.insert(0, str(ROOT / "python"))

import upload_episode_canonical as up  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True)
    ap.add_argument("--video-id", default="")
    ap.add_argument("--force-legacy", action="store_true",
                    help="override the captions policy (do not use)")
    args = ap.parse_args()

    # HARD RULE (Joe, 2026-12-05): no caption track is ever uploaded to YouTube;
    # its auto-captions are used on every channel. This tool existed to backfill
    # ep18-style misses and is kept only for the explicit legacy override.
    if not args.force_legacy:
        print("[captions] disabled by policy: YouTube auto-captions are used; "
              "no caption track will be attached", flush=True)
        return 0

    ep = Path(args.episode).resolve()
    res_p = ep / "youtube_upload_result.json"
    res = json.loads(res_p.read_text(encoding="utf-8"))
    video_id = args.video_id or res.get("video_id")
    if not video_id:
        print("no video_id in youtube_upload_result.json and none passed", file=sys.stderr)
        return 2

    srt = ep / "captions.srt"
    if not srt.exists():
        print(f"missing {srt} - run build_captions.py first", file=sys.stderr)
        return 2
    cues = srt.read_text(encoding="utf-8", errors="replace").count("-->")
    print(f"attaching {cues} cues from {srt.name} to video {video_id}")

    from googleapiclient.discovery import build
    from googleapiclient.http import MediaFileUpload

    # Same client construction and the same caption snippet shape that
    # upload_episode_canonical.main() uses, so this is the identical path.
    yt = build("youtube", "v3", credentials=up._creds())
    cap_list = yt.captions().list(part="snippet", videoId=video_id).execute()
    existing = next((item for item in cap_list.get("items", [])
                     if item.get("snippet", {}).get("language") == "en"
                     and item.get("snippet", {}).get("name") == "English"
                     and not item.get("snippet", {}).get("isDraft", False)), None)
    if existing:
        cid = existing.get("id")
        print("reusing existing verified English caption track", cid)
    else:
        cap = yt.captions().insert(
            part="snippet",
            body={"snippet": {"videoId": video_id, "language": "en", "name": "English",
                              "isDraft": False}},
            media_body=MediaFileUpload(str(srt), mimetype="application/octet-stream"),
        ).execute()
        cid = cap.get("id")
    print("caption_id:", cid)
    if not cid:
        raise RuntimeError("YouTube did not return a caption id; receipt will not be updated")
    readback = yt.captions().list(part="snippet", videoId=video_id).execute()
    verified = next((item for item in readback.get("items", [])
                     if item.get("id") == cid
                     and item.get("snippet", {}).get("language") == "en"
                     and item.get("snippet", {}).get("name") == "English"
                     and not item.get("snippet", {}).get("isDraft", False)), None)
    if not verified:
        raise RuntimeError(f"YouTube caption track read-back failed for {video_id} / {cid}")

    res["caption_id"] = cid
    tmp = res_p.with_suffix(res_p.suffix + ".tmp")
    tmp.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(res_p)
    print("wrote", res_p)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())