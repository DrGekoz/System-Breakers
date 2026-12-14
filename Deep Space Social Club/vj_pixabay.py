import json
import os
import subprocess
import shutil
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://pixabay.com/api/videos/"
DEFAULT_MIN_WIDTH = 1280


def is_16_9(width, height) -> bool:
    """Return True only for an exact 16:9 pixel dimension."""
    try:
        width = int(width)
        height = int(height)
    except (TypeError, ValueError):
        return False
    return width > 0 and height > 0 and width * 9 == height * 16


def probe_video(path: str | Path) -> dict:
    """Probe the downloaded video and return its actual video dimensions."""
    result = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries",
            "stream=codec_type,width,height,duration:format=duration",
            "-of", "json", str(path),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    data = json.loads(result.stdout)
    video = next(
        (stream for stream in data.get("streams", [])
         if stream.get("codec_type") == "video"),
        None,
    )
    if not video:
        raise RuntimeError("downloaded file has no video stream")
    duration = video.get("duration") or data.get("format", {}).get("duration")
    return {
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "duration": float(duration or 0),
    }


def validate_vj(path: str | Path, min_width: int = DEFAULT_MIN_WIDTH) -> dict:
    """Validate an existing VJ file before it is allowed into the render."""
    actual = probe_video(path)
    if not is_16_9(actual["width"], actual["height"]):
        raise RuntimeError(
            f"VJ loop must be exact 16:9, got {actual['width']}x{actual['height']}"
        )
    if actual["width"] < int(min_width) or actual["duration"] <= 0:
        raise RuntimeError("VJ loop failed minimum resolution or duration validation")
    return actual


def _candidate_videos(data: dict, min_width: int) -> list[dict]:
    """Collect unique, declared-16:9 candidates in best-quality order."""
    candidates = []
    seen_urls = set()
    for hit in data.get("hits", []):
        variants = hit.get("videos") or {}
        for variant_name, item in variants.items():
            if not isinstance(item, dict):
                continue
            url = item.get("url")
            width = item.get("width", 0)
            height = item.get("height", 0)
            if not url or url in seen_urls:
                continue
            if int(width or 0) < min_width or not is_16_9(width, height):
                continue
            seen_urls.add(url)
            candidates.append({
                "url": url,
                "width": int(width),
                "height": int(height),
                "variant": variant_name,
            })
    candidates.sort(key=lambda item: item["width"] * item["height"], reverse=True)
    return candidates


def search_and_download(query, out_path, min_width=DEFAULT_MIN_WIDTH):
    """Download the best valid 16:9 Pixabay VJ loop, trying the next result on failure."""
    key = os.getenv("PIXABAY_API_KEY") or "57211604-2ec14519d34efc663b45c3497"
    if not key:
        raise RuntimeError("PIXABAY_API_KEY is not configured")
    params = urllib.parse.urlencode({
        "key": key,
        "q": query,
        "video_type": "film",
        "category": "backgrounds",
        "safesearch": "true",
        "per_page": 20,
    })
    with urllib.request.urlopen(API + "?" + params, timeout=30) as response:
        data = json.load(response)

    candidates = _candidate_videos(data, int(min_width))
    if not candidates:
        raise RuntimeError("No declared 16:9 Pixabay VJ loop found")

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.unlink(missing_ok=True)
    failures = []

    for attempt, candidate in enumerate(candidates, 1):
        temp = out.with_name(f".{out.name}.pixabay-{attempt}.tmp")
        temp.unlink(missing_ok=True)
        try:
            print(
                f"[PIXABAY VJ] candidate {attempt}/{len(candidates)} "
                f"{candidate['width']}x{candidate['height']}",
                flush=True,
            )
            request = urllib.request.Request(candidate["url"], headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(request, timeout=120) as response, temp.open('wb') as stream:
                shutil.copyfileobj(response, stream)
            actual = validate_vj(temp, min_width=min_width)
            os.replace(temp, out)
            return {
                "source": "pixabay",
                "query": query,
                "url": candidate["url"],
                "path": str(out),
                "width": actual["width"],
                "height": actual["height"],
                "aspect_ratio": "16:9",
                "duration": actual["duration"],
                "attempts": attempt,
            }
        except Exception as error:
            failures.append(
                f"{attempt}:{candidate['width']}x{candidate['height']}:{error}"
            )
            temp.unlink(missing_ok=True)
            print(f"[PIXABAY VJ] skipped candidate {attempt}: {error}", flush=True)

    raise RuntimeError(
        f"No valid 16:9 Pixabay VJ loop found after {len(candidates)} candidates: "
        + " | ".join(failures)
    )


def download_glitch_library(out_dir, count=5, min_width=DEFAULT_MIN_WIDTH):
    """Download distinct, validated 16:9 glitch clips for DSSC transitions."""
    out = Path(out_dir); out.mkdir(parents=True, exist_ok=True)
    results=[]
    for index in range(1, int(count)+1):
        target=out/f"glitch_{index:02d}.mp4"
        result=search_and_download(f"glitch abstract video {index}", target, min_width=min_width)
        result['index']=index
        results.append(result)
    (out/'glitch_manifest.json').write_text(json.dumps({'count':len(results),'clips':results},indent=2)+'\n',encoding='utf-8')
    return results
