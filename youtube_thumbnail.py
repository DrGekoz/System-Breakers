"""Canonical YouTube custom-thumbnail uploader shared by eligible pipelines."""
from pathlib import Path
import time

def upload(video_id: str, thumbnail_path: str, token: str) -> bool:
    p = Path(thumbnail_path)
    if not p.is_file() or p.stat().st_size < 1000:
        return False
    upload_path = p
    if p.suffix.lower() not in (".jpg", ".jpeg") or p.stat().st_size > 1_900_000:
        try:
            from PIL import Image
            upload_path = p.with_suffix(".youtube.jpg")
            Image.open(p).convert("RGB").save(upload_path, "JPEG", quality=88, optimize=True)
        except Exception:
            return False
    if upload_path.stat().st_size > 2_000_000:
        return False
    try:
        import requests
        data = upload_path.read_bytes()
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "image/jpeg"}
        url = f"https://www.googleapis.com/upload/youtube/v3/thumbnails/set?videoId={video_id}"
        for attempt in range(3):
            r = requests.post(url, headers=headers, data=data, timeout=60)
            if r.status_code in (200, 201):
                return True
            if r.status_code not in (408, 429, 500, 502, 503, 504):
                return False
            if attempt < 2:
                time.sleep(2 ** attempt)
    except Exception:
        return False
    return False
