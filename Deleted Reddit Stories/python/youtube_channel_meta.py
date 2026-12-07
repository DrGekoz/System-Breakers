"""Fetch a YouTube channel's public metadata (display name, handle, subscriber
count, video count, avatar) with curl, and cache it on disk.

No API key, no OAuth: the channel page is scraped and the values are read out of
the `pageHeaderRenderer` block, which is where YouTube puts the *channel's own*
subscriber count. Do not regex the whole page for "N subscribers" — a channel
page also contains related-channel rows, and those numbers belong to other
channels entirely.

Usage:
    python youtube_channel_meta.py --url https://www.youtube.com/@SplitNode
    python youtube_channel_meta.py --url https://www.youtube.com/@SplitNode --json

Cache: <Deleted Reddit Stories>/cache/youtube_channel_meta.json
Avatar: <System Breakers>/remotion-renderer/public/subscribe/<slug>_avatar.jpg
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]                      # Deleted Reddit Stories
SYSTEM_BREAKERS = ROOT.parent                                   # System Breakers
REMOTION = SYSTEM_BREAKERS / "remotion-renderer"
CACHE = ROOT / "cache" / "youtube_channel_meta.json"
AVATAR_DIR = REMOTION / "public" / "subscribe"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36")

DEFAULT_URL = "https://www.youtube.com/@SplitNode"
# Subscriber counts move slowly; re-scrape weekly unless forced.
MAX_AGE_DAYS = float(os.environ.get("DRS_CHANNEL_META_MAX_AGE_DAYS", "7"))


def _curl(url: str) -> str:
    """GET a page with curl (the channel page is far too big for urllib here)."""
    out = subprocess.run(
        ["curl", "-sL", "--compressed", "-A", UA, "-H", "Accept-Language: en-US,en;q=0.9", url],
        check=True, capture_output=True,
    ).stdout
    return out.decode("utf-8", errors="replace")


def _page_header(html: str) -> str:
    """Return the pageHeaderRenderer JSON blob (the channel's own header).

    Anchor on `"pageHeaderRenderer":{` — a bare `"pageHeaderRenderer"` also occurs
    in `webResponseContextPreloadData.preloadMessageNames`, which is just a list of
    renderer names with none of the channel's own numbers in it.
    """
    i = html.find('"pageHeaderRenderer":{')
    if i < 0:
        i = html.rfind('"pageHeaderRenderer"')
    if i < 0:
        raise RuntimeError("pageHeaderRenderer not found: not a channel page (or a consent wall)")
    # Take a generous window; the header block is self-contained JSON.
    return html[i:i + 20000]


def _slug(url: str, name: str) -> str:
    m = re.search(r"@([A-Za-z0-9_.\-]+)", url) or re.search(r"/channel/([A-Za-z0-9_\-]+)", url)
    base = m.group(1) if m else re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_")
    return base.lower()


def _parse(html: str, url: str) -> dict:
    header = _page_header(html)

    def first(pat: str, default: str | None = None) -> str | None:
        m = re.search(pat, header)
        return m.group(1) if m else default

    name = first(r'"pageTitle":"((?:[^"\\]|\\.)*)"')
    if not name:
        m = re.search(r'<meta property="og:title" content="([^"]*)"', html)
        name = m.group(1) if m else ""
    name = name.replace('\\"', '"').replace("\\u0026", "&").strip()

    handle = first(r'"content":"@([A-Za-z0-9_.\-]+)"')
    handle = f"@{handle}" if handle else ""

    # The channel's own subscriber count + video count live in the second
    # metadataParts row of the header:  [{subscribers},{videos}]
    sub = None
    m = re.search(r'"metadataParts":\[\{"text":\{"content":"([^"]*?subscribers?)"', header)
    if m:
        sub = m.group(1).strip()
    if not sub:
        m = re.search(r'"accessibilityLabel":"([^"]*?subscribers?)"', header)
        sub = m.group(1).strip() if m else ""

    vids = None
    m = re.search(r'"content":"([\d.,KMB]+) videos?"', header)
    if m:
        vids = m.group(1).strip()

    # Avatar: og:image is the 900px channel banner avatar.
    avatar = None
    m = re.search(r'<meta property="og:image" content="([^"]+)"', html)
    if m:
        avatar = m.group(1)
    if not avatar:
        m = re.search(r'"url":"(https://yt3\.googleusercontent\.com/[^"]+)"', header)
        avatar = m.group(1) if m else None

    # Numeric part of "12.4K subscribers" -> "12.4K"
    count = ""
    if sub:
        m = re.match(r"([\d.,]+)\s*([KMB]?)", sub, re.I)
        if m:
            count = m.group(1) + (m.group(2) or "").upper()

    return {
        "name": name,
        "handle": handle,
        "subscriber_count": count,
        "subscriber_text": sub or "",
        "video_count": vids or "",
        "avatar_url": avatar or "",
        "source_url": url,
    }


def _download_avatar(url: str, slug: str) -> Path | None:
    if not url:
        return None
    AVATAR_DIR.mkdir(parents=True, exist_ok=True)
    dest = AVATAR_DIR / f"{slug}_avatar.jpg"
    subprocess.run(["curl", "-sL", "-A", UA, url, "-o", str(dest)], check=True)
    if not dest.exists() or dest.stat().st_size < 2000:
        return None
    try:  # validate it is a real raster image, not an HTML error page
        from PIL import Image
        with Image.open(dest) as im:
            im.verify()
    except Exception:
        dest.unlink(missing_ok=True)
        return None
    return dest


def get_channel_meta(url: str = DEFAULT_URL, force: bool = False,
                     download_avatar: bool = True) -> dict:
    """Cached channel metadata. Fresh cache is reused unless force=True."""
    cache: dict = {}
    if CACHE.exists():
        try:
            cache = json.loads(CACHE.read_text(encoding="utf-8"))
        except Exception:
            cache = {}

    entry = cache.get(url)
    fresh = bool(entry) and (time.time() - float(entry.get("fetched_at", 0))) < MAX_AGE_DAYS * 86400
    if fresh and not force:
        meta = dict(entry)
    else:
        meta = _parse(_curl(url), url)
        meta["fetched_at"] = time.time()
        meta["fetched_at_iso"] = time.strftime("%Y-%m-%d %H:%M:%S")
        cache[url] = meta
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        CACHE.write_text(json.dumps(cache, indent=2), encoding="utf-8")

    slug = _slug(url, meta.get("name", "channel"))
    meta["slug"] = slug
    if download_avatar and meta.get("avatar_url"):
        want = AVATAR_DIR / f"{slug}_avatar.jpg"
        if force or not want.exists():
            _download_avatar(meta["avatar_url"], slug)
        if want.exists():
            meta["avatar_local"] = str(want)
            meta["avatar_public_path"] = f"subscribe/{slug}_avatar.jpg"
            meta["avatar_sha256"] = hashlib.sha256(want.read_bytes()).hexdigest()
    return meta


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default=DEFAULT_URL)
    ap.add_argument("--force", action="store_true", help="ignore the cache")
    ap.add_argument("--json", action="store_true", help="print machine-readable JSON")
    a = ap.parse_args()
    meta = get_channel_meta(a.url, force=a.force)
    if a.json:
        print(json.dumps(meta, indent=2))
    else:
        print(f"{meta['name']} {meta['handle']} | {meta['subscriber_text']} | "
              f"{meta.get('video_count','?')} videos")
        print(f"avatar: {meta.get('avatar_local','(none)')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
