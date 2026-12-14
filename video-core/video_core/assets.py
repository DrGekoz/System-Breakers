"""Asset collection: pull the real pictures and clips an entry is about.

Breadth first, then filter — Joe's brief is "as many as possible, but not all". The
scraper therefore walks every source on the entry's own page and keeps everything that
survives a relevance test, rather than capping at N per entry.

Sources, in preference order:
  1. ``og:image`` / ``twitter:image``              -> role ``hero``
  2. ``<img>`` with alt text (incl. srcset/data-src) -> roles by alt/context
  3. ``<video>`` / ``<source>`` / linked .mp4/.webm  -> role ``demo``
  4. README/embedded images on repo pages           -> role ``readme``
  5. same-page links whose anchor text shares the entry's entities -> scrape again

Deliberate reuse: the Deleted Reddit Stories scraper taught us that a site whose rendered
pages are bot-walled usually still serves a JSON API. Where an entry is a GitHub repo we
therefore read the README through the API instead of scraping the rendered page.
"""

from __future__ import annotations

import hashlib
import io
import re
import urllib.parse
from urllib.parse import urlparse as _urlparse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Sequence


def _safe_parse(url: str) -> urllib.parse.ParseResult:
    """urlparse that never raises on a malformed link.

    READMEs in the wild carry half-written URLs, and a single stray '[' in a host makes
    ``urlparse`` raise ValueError('Invalid IPv6 URL'). Iceberg ep001 died in the assets
    stage on exactly that (2026-12-09), after 21 minutes of voicing, so an unparseable
    candidate is skipped instead of taking the episode down.
    """
    try:
        return _urlparse(url)
    except ValueError:
        return urllib.parse.ParseResult("", "", "", "", "", "")

import numpy as np
import requests
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageFont

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

IMAGE_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif", ".bmp"}
VIDEO_EXT = {".mp4", ".webm", ".mov", ".m4v"}
SKIP_URL_PATTERNS = (
    "doubleclick", "googletagmanager", "google-analytics", "facebook.com/tr",
    "pixel.", "/ads/", "spacer", "1x1", "blank.gif", "gravatar", "avatar",
)

# Site furniture, not content. GitHub's rendered repo page in particular is mostly
# marketing chrome ("platform", "copilot", "changelog" thumbnails) that has nothing to
# do with the repo being covered — Joe's "as many as possible, but not all" line.
FURNITURE_HOSTS = {
    "github.githubassets.com",
    "assets-cdn.github.com",
    "avatars.githubusercontent.com",
    "collector.github.com",
}
FURNITURE_PATH_HINTS = (
    "/favicon", "sprite", "/site-assets/", "/press-kit/", "/images/nav/",
)
# Roles that are content by construction — kept without a keyword match.
TRUSTED_ROLES = {"hero", "readme", "demo", "terminal", "chart", "diagram"}

MAX_ASSET_BYTES = 40 * 1024 * 1024
MAX_IMAGE_DIM = 4096
MAX_PAGES_PER_ENTRY = 4
DHASH_DUP_DISTANCE = 6

ROLE_BY_HINT: tuple[tuple[str, str], ...] = (
    ("terminal", "terminal"),
    ("console", "terminal"),
    ("cli", "terminal"),
    ("command", "terminal"),
    ("logo", "logo"),
    ("icon", "logo"),
    ("screenshot", "ui"),
    ("screen", "ui"),
    ("dashboard", "ui"),
    ("interface", "ui"),
    ("demo", "demo"),
    ("preview", "demo"),
    ("benchmark", "chart"),
    ("chart", "chart"),
    ("graph", "chart"),
    ("diagram", "diagram"),
    ("architecture", "diagram"),
)


# --------------------------------------------------------------------------- types


@dataclass(frozen=True)
class Candidate:
    url: str
    role: str = "ui"
    alt: str = ""
    page_url: str = ""
    official: bool = False
    kind: str = "image"


@dataclass
class Asset:
    index: int
    path: Path
    url: str
    page_url: str
    role: str
    slug: str
    alt: str
    kind: str
    width: int
    height: int
    size_bytes: int
    audio: str = "unknown"  # silent | music | speech, filled by audio_class
    duration_sec: float = 0.0

    @property
    def is_video(self) -> bool:
        return self.kind == "video"


@dataclass
class Entry:
    """One thing the episode covers."""

    id: str
    title: str
    url: str
    description: str = ""
    kind: str = "article"  # repo | article | paper
    extra_urls: list[str] = field(default_factory=list)

    @property
    def terms(self) -> list[str]:
        raw = f"{self.title} {self.description}"
        tokens = re.findall(r"[a-z0-9][a-z0-9\-]{2,}", raw.lower())
        stop = {
            "the", "and", "for", "with", "that", "this", "from", "your", "you",
            "are", "was", "have", "has", "its", "into", "over", "new", "now",
            "github", "http", "https", "www", "com", "org",
        }
        return [t for t in dict.fromkeys(tokens) if t not in stop]


# --------------------------------------------------------------------------- helpers


def slugify(text: str, limit: int = 42) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")
    return (s[:limit].rstrip("_")) or "asset"


def _ext_of(url: str, default: str = ".jpg") -> str:
    path = _safe_parse(url).path
    ext = Path(path).suffix.lower()
    return ext if ext in IMAGE_EXT | VIDEO_EXT else default


def _role_for(alt: str, default: str = "ui") -> str:
    a = (alt or "").lower()
    for hint, role in ROLE_BY_HINT:
        if hint in a:
            return role
    return default


def _overlap_score(terms: Sequence[str], text: str) -> int:
    if not text:
        return 0
    low = text.lower()
    return sum(1 for t in terms if t in low)


def dhash(img: Image.Image, size: int = 8) -> int:
    """64-bit difference hash for near-duplicate detection."""
    small = img.convert("L").resize((size + 1, size), Image.LANCZOS)
    arr = np.asarray(small, dtype=np.int16)
    diff = arr[:, 1:] > arr[:, :-1]
    bits = 0
    for bit in diff.flatten():
        bits = (bits << 1) | int(bit)
    return bits


def _hamming(a: int, b: int) -> int:
    return bin(a ^ b).count("1")


def _is_skippable(url: str) -> bool:
    low = url.lower()
    if any(p in low for p in SKIP_URL_PATTERNS):
        return True
    parts = _safe_parse(low)
    if parts.netloc in FURNITURE_HOSTS:
        return True
    if any(h in parts.path for h in FURNITURE_PATH_HINTS):
        return True
    return False


def _absolutise(base: str, url: str) -> str | None:
    if not url:
        return None
    url = url.strip()
    if url.startswith("data:"):
        return None
    if url.startswith("//"):
        return "https:" + url
    return urllib.parse.urljoin(base, url)


def _srcset_best(srcset: str) -> str:
    best_url, best_w = "", -1
    for part in srcset.split(","):
        bits = part.strip().split()
        if not bits:
            continue
        url = bits[0]
        width = 0
        if len(bits) > 1 and bits[1].endswith("w"):
            try:
                width = int(bits[1][:-1])
            except ValueError:
                width = 0
        if width > best_w:
            best_url, best_w = url, width
    return best_url


# --------------------------------------------------------------------------- scraper


class AssetScraper:
    def __init__(self, timeout: int = 25, session: requests.Session | None = None) -> None:
        self.timeout = timeout
        self.session = session or requests.Session()
        self.session.headers.update({"User-Agent": UA, "Accept-Language": "en-AU,en;q=0.9"})

    # -- page discovery --------------------------------------------------

    def fetch_html(self, url: str) -> str:
        try:
            r = self.session.get(url, timeout=self.timeout)
            r.raise_for_status()
            ctype = r.headers.get("Content-Type", "")
            if "html" not in ctype and "xml" not in ctype:
                return ""
            return r.text
        except requests.RequestException:
            return ""

    def candidates_for(self, entry: Entry) -> list[Candidate]:
        """All plausible assets across the entry page and related pages."""
        terms = entry.terms
        pages = [entry.url] + list(entry.extra_urls)
        seen_pages: set[str] = set()
        candidates: list[Candidate] = []

        for page in pages:
            if page in seen_pages or len(seen_pages) >= MAX_PAGES_PER_ENTRY:
                continue
            seen_pages.add(page)
            html = self.fetch_html(page)
            if not html:
                continue
            candidates.extend(self._candidates_from_html(html, page, terms, official=True))

            if entry.kind == "repo":
                candidates.extend(self._readme_candidates(entry.url, page))

            # Other coverage of the same story, within reach.
            for related in self._related_pages(html, page, terms):
                if related in seen_pages or len(seen_pages) >= MAX_PAGES_PER_ENTRY:
                    continue
                seen_pages.add(related)
                rhtml = self.fetch_html(related)
                if rhtml:
                    candidates.extend(
                        self._candidates_from_html(rhtml, related, terms, official=False)
                    )

        return self._dedupe_candidates(candidates)

    def _candidates_from_html(
        self, html: str, page_url: str, terms: Sequence[str], official: bool
    ) -> list[Candidate]:
        soup = BeautifulSoup(html, "lxml")
        out: list[Candidate] = []

        for prop in ("og:image", "twitter:image", "og:image:secure_url"):
            tag = soup.find("meta", attrs={"property": prop}) or soup.find(
                "meta", attrs={"name": prop}
            )
            if tag and tag.get("content"):
                url = _absolutise(page_url, tag["content"])
                if url:
                    out.append(
                        Candidate(url=url, role="hero", alt="", page_url=page_url,
                                  official=official, kind="image")
                    )

        for img in soup.find_all("img"):
            src = (
                img.get("src")
                or img.get("data-src")
                or img.get("data-original")
                or img.get("data-lazy-src")
                or ""
            )
            if not src and img.get("srcset"):
                src = _srcset_best(img["srcset"])
            url = _absolutise(page_url, src)
            if not url or _is_skippable(url):
                continue
            ext = _ext_of(url)
            kind = "video" if ext in VIDEO_EXT else "image"
            alt = (img.get("alt") or "").strip()
            out.append(
                Candidate(
                    url=url,
                    role=_role_for(alt),
                    alt=alt,
                    page_url=page_url,
                    official=official,
                    kind=kind,
                )
            )

        for video in soup.find_all("video"):
            poster = video.get("poster")
            if poster:
                purl = _absolutise(page_url, poster)
                if purl:
                    out.append(
                        Candidate(url=purl, role="demo", alt="video poster",
                                  page_url=page_url, official=official, kind="image")
                    )
            srcs = [video.get("src")] + [s.get("src") for s in video.find_all("source")]
            for src in srcs:
                url = _absolutise(page_url, src or "")
                if url and _ext_of(url, ".mp4") in VIDEO_EXT:
                    out.append(
                        Candidate(url=url, role="demo", alt="embedded demo",
                                  page_url=page_url, official=official, kind="video")
                    )

        for a in soup.find_all("a", href=True):
            href = a["href"].lower()
            ext = Path(_safe_parse(href).path).suffix.lower()
            if ext in VIDEO_EXT:
                url = _absolutise(page_url, a["href"])
                if url:
                    out.append(
                        Candidate(url=url, role="demo", alt=a.get_text(strip=True)[:120],
                                  page_url=page_url, official=official, kind="video")
                    )

        return out

    def _readme_candidates(self, repo_url: str, page_url: str) -> list[Candidate]:
        """Repo README images via the GitHub API (rendered pages are flakier)."""
        m = re.search(r"github\.com/([^/]+)/([^/#?]+)", repo_url)
        if not m:
            return []
        owner, repo = m.group(1), m.group(2)
        out: list[Candidate] = []
        try:
            api = self.session.get(
                f"https://api.github.com/repos/{owner}/{repo}/readme",
                headers={"Accept": "application/vnd.github.raw+json"},
                timeout=self.timeout,
            )
            if api.status_code != 200:
                return []
            readme = api.text
        except requests.RequestException:
            return []

        # Only explicit README media, never repository chrome, social previews or plain links.
        readme = re.sub(r'(?ms)^\s*```[^\n]*\n.*?^\s*```[^\n]*$', '', readme)
        base = f"https://raw.githubusercontent.com/{owner}/{repo}/HEAD/"
        for alt, raw_url in re.findall(r"!\[([^\]]*)\]\((<?[^)\s>]+)>?", readme):
            url = _absolutise(base, raw_url.lstrip('<'))
            if url and not _is_skippable(url):
                out.append(Candidate(url, _role_for(alt, 'readme'), alt.strip(), page_url, True,
                                     'video' if _ext_of(url) in VIDEO_EXT else 'image'))
        for item in self._candidates_from_html(readme, base, [repo], official=True):
            if item.role != 'hero' and not _is_skippable(item.url):
                out.append(Candidate(item.url, item.role, item.alt, page_url, True, item.kind))
        for raw_url in re.findall(r'(?<![!\w])https://[^\s<>)]+', readme):
            url = raw_url.rstrip('.,')
            parsed = _safe_parse(url)
            direct_video = _ext_of(url) in VIDEO_EXT or (
                parsed.netloc == 'github.com' and parsed.path.startswith('/user-attachments/assets/'))
            if direct_video and not _is_skippable(url):
                out.append(Candidate(url, 'demo', f'{repo} README demo', page_url, True, 'video'))
        return out

    def _related_pages(
        self, html: str, page_url: str, terms: Sequence[str]
    ) -> list[str]:
        """Same-site links likely to be other coverage of this same story."""
        soup = BeautifulSoup(html, "lxml")
        host = _safe_parse(page_url).netloc
        scored: list[tuple[int, str]] = []
        for a in soup.find_all("a", href=True):
            url = _absolutise(page_url, a["href"])
            if not url:
                continue
            if _safe_parse(url).netloc != host:
                continue
            if url.rstrip("/") == page_url.rstrip("/"):
                continue
            text = a.get_text(" ", strip=True)
            score = _overlap_score(terms, text)
            if score >= 2:
                scored.append((score, url))
        scored.sort(reverse=True)
        out: list[str] = []
        for _, url in scored:
            if url not in out:
                out.append(url)
        return out[:2]

    def _dedupe_candidates(self, candidates: Iterable[Candidate]) -> list[Candidate]:
        out: list[Candidate] = []
        seen: set[str] = set()
        for c in candidates:
            key = c.url.split("?")[0]
            if key in seen:
                continue
            seen.add(key)
            out.append(c)
        # heroes and official assets first, then demos
        def rank(c: Candidate) -> tuple[int, int]:
            role_rank = {"hero": 0, "demo": 1, "readme": 2, "ui": 3, "terminal": 4,
                         "chart": 5, "diagram": 6, "logo": 7}.get(c.role, 9)
            return (0 if c.official else 1, role_rank)

        return sorted(out, key=rank)

    # -- download --------------------------------------------------------

    def collect(
        self,
        entry: Entry,
        out_dir: Path,
        limit: int | None = None,
        min_relevance: int = 1,
        *, readme_only: bool = False,
    ) -> list[Asset]:
        """Download and validate every relevant asset for one entry."""
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        terms = entry.terms
        assets: list[Asset] = []
        seen_hashes: list[int] = []
        index = 0

        candidates = (self._dedupe_candidates(self._readme_candidates(entry.url, entry.url + '#readme'))
                      if readme_only else self.candidates_for(entry))
        for candidate in candidates:
            if limit is not None and len(assets) >= limit:
                break

            relevance = _overlap_score(
                terms,
                " ".join(
                    [
                        candidate.alt,
                        urllib.parse.unquote(Path(_safe_parse(candidate.url).path).name),
                        candidate.page_url,
                    ]
                ),
            )
            trusted = candidate.role in TRUSTED_ROLES
            named = "screenshot" in (candidate.alt or "").lower() or "screenshot" in (
                candidate.url.lower()
            )
            if not candidate.official and relevance < min_relevance:
                continue
            if candidate.official and not trusted and not named and relevance < min_relevance:
                continue  # nav chrome and marketing furniture

            asset = self._download(candidate, out_dir, index + 1, entry)
            if asset is None:
                continue
            if asset.kind == "image":
                try:
                    with Image.open(asset.path) as im:
                        h = dhash(im)
                except Exception:  # noqa: BLE001
                    asset.path.unlink(missing_ok=True)
                    continue
                if any(_hamming(h, prev) <= DHASH_DUP_DISTANCE for prev in seen_hashes):
                    asset.path.unlink(missing_ok=True)
                    continue
                seen_hashes.append(h)

            index += 1
            asset.index = index
            assets.append(asset)

        return assets

    def _download(
        self, candidate: Candidate, out_dir: Path, index: int, entry: Entry
    ) -> Asset | None:
        ext = _ext_of(candidate.url, ".mp4" if candidate.kind == "video" else ".jpg")
        base = f"{index:02d}_{candidate.role}_{slugify(candidate.alt or Path(_safe_parse(candidate.url).path).stem)}"
        target = out_dir / f"{base}{ext}"

        if candidate.kind == "video":
            return self._download_video(candidate, target, index, entry)

        try:
            r = self.session.get(candidate.url, timeout=self.timeout, stream=True)
            if r.status_code != 200:
                return None
            declared = int(r.headers.get("Content-Length") or 0)
            if declared > MAX_ASSET_BYTES:
                return None
            buf = io.BytesIO()
            for chunk in r.iter_content(65536):
                buf.write(chunk)
                if buf.tell() > MAX_ASSET_BYTES:
                    return None
            data = buf.getvalue()
        except requests.RequestException:
            return None

        if len(data) < 2048:
            return None
        # Magic-byte check: html/svg masquerading as an image is the classic trap.
        if data[:5] in (b"<?xml", b"<!doc") or data[:5].lower() == b"<svg ":
            return None
        if not (
            data[:3] == b"\xff\xd8\xff"
            or data[:8] == b"\x89PNG\r\n\x1a\n"
            or data[:6] in (b"GIF87a", b"GIF89a")
            or (data[:4] == b"RIFF" and data[8:12] == b"WEBP")
        ):
            return None

        target.write_bytes(data)
        try:
            with Image.open(target) as im:
                im.load()
                width, height = im.size
                if max(width, height) > MAX_IMAGE_DIM:
                    scale = MAX_IMAGE_DIM / max(width, height)
                    im = im.resize((int(width * scale), int(height * scale)), Image.LANCZOS)
                    im.save(target)
                    width, height = im.size
        except Exception:  # noqa: BLE001
            target.unlink(missing_ok=True)
            return None

        if width < 240 or height < 140:
            target.unlink(missing_ok=True)
            return None

        kind = "gif" if target.suffix.lower() == ".gif" else "image"
        return Asset(
            index=index,
            path=target,
            url=candidate.url,
            page_url=candidate.page_url,
            role=candidate.role,
            slug=base,
            alt=candidate.alt,
            kind=kind,
            width=width,
            height=height,
            size_bytes=len(data),
        )

    def _download_video(
        self, candidate: Candidate, target: Path, index: int, entry: Entry
    ) -> Asset | None:
        url = candidate.url
        try:
            if "youtube.com" in url or "youtu.be" in url or "vimeo.com" in url:
                target = target.with_suffix(".mp4")
                self._yt_dlp(url, target)
            else:
                r = self.session.get(url, timeout=self.timeout, stream=True)
                if r.status_code != 200:
                    return None
                with open(target, "wb") as fh:
                    written = 0
                    for chunk in r.iter_content(1 << 16):
                        written += len(chunk)
                        if written > MAX_ASSET_BYTES:
                            fh.close()
                            target.unlink(missing_ok=True)
                            return None
                        fh.write(chunk)
        except (requests.RequestException, OSError):
            target.unlink(missing_ok=True)
            return None

        if not target.is_file() or target.stat().st_size < 20_000:
            target.unlink(missing_ok=True)
            return None

        duration = video_duration(target)
        if duration <= 0.5:
            target.unlink(missing_ok=True)
            return None

        return Asset(
            index=index,
            path=target,
            url=url,
            page_url=candidate.page_url,
            role="demo",
            slug=target.stem,
            alt=candidate.alt,
            kind="video",
            width=0,
            height=0,
            size_bytes=target.stat().st_size,
            duration_sec=duration,
        )

    def _yt_dlp(self, url: str, target: Path) -> None:
        import subprocess
        import sys

        cmd = [
            sys.executable, "-m", "yt_dlp",
            "-f", "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080]/b",
            "--no-playlist", "--quiet", "--no-warnings",
            "--merge-output-format", "mp4",
            "-o", str(target), url,
        ]
        subprocess.run(cmd, capture_output=True, timeout=600, check=False)


# --------------------------------------------------------------------------- misc


def video_duration(path: Path) -> float:
    import subprocess

    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True, timeout=60,
    )
    try:
        return float(proc.stdout.strip())
    except (TypeError, ValueError):
        return 0.0


def is_silent(path: Path) -> bool:
    """True when the clip has no meaningful audio energy at all."""
    import subprocess

    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-i", str(path), "-af", "volumedetect",
         "-f", "null", "-"],
        capture_output=True, text=True, timeout=180,
    )
    text = proc.stderr
    if "Audio:" not in text:
        return True  # no audio stream at all
    mean = re.search(r"mean_volume:\s*(-?[\d.]+) dB", text)
    if not mean:
        return True
    return float(mean.group(1)) < -50.0


def attribution_lines(assets: Sequence[Asset]) -> list[str]:
    """Deduplicated source list for the description."""
    seen: list[str] = []
    for a in assets:
        label = a.page_url or a.url
        if label and label not in seen:
            seen.append(label)
    return seen


def fallback_card(text: str, out_path: Path, width: int = 1920, height: int = 1080,
                  subtitle: str = "") -> Path:
    """Deterministic card used when a page yields nothing usable."""
    img = Image.new("RGB", (width, height), (12, 12, 16))
    draw = ImageDraw.Draw(img)
    for y in range(height):
        shade = int(12 + 18 * (y / height))
        draw.line([(0, y), (width, y)], fill=(shade, shade, shade + 4))
    try:
        font_big = ImageFont.truetype("C:/Windows/Fonts/bahnschrift.ttf", 92)
        font_small = ImageFont.truetype("C:/Windows/Fonts/consola.ttf", 38)
    except OSError:
        font_big = ImageFont.load_default()
        font_small = ImageFont.load_default()

    words = (text or "Untitled").split()
    lines: list[str] = []
    current = ""
    for w in words:
        trial = f"{current} {w}".strip()
        if draw.textlength(trial, font=font_big) > width * 0.8 and current:
            lines.append(current)
            current = w
        else:
            current = trial
    if current:
        lines.append(current)
    lines = lines[:4]

    line_h = 108
    top = height / 2 - (len(lines) * line_h) / 2 - (40 if subtitle else 0)
    for i, line in enumerate(lines):
        tw = draw.textlength(line, font=font_big)
        draw.text(((width - tw) / 2, top + i * line_h), line, font=font_big,
                  fill=(240, 238, 232))
    if subtitle:
        tw = draw.textlength(subtitle, font=font_small)
        draw.text(((width - tw) / 2, top + len(lines) * line_h + 30), subtitle,
                  font=font_small, fill=(150, 150, 160))

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_path, quality=92)
    return out_path
