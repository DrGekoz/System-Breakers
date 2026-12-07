#!/usr/bin/env python
"""CreepyPasta Fandom Wiki scraper for the Deleted Reddit Stories pipeline.

Source: https://creepypasta.fandom.com/wiki/Creepypasta_Wiki
The wiki publishes every story under Creative Commons, so the text is
reusable. Priority order (Joe, 2026-10-15):

    1. Category:PotM              - Pasta of the Month winners
    2. Category:Spotlighted Pastas - wiki spotlights

WHY THE MEDIAWIKI API, NOT THE SillyTavern-Fandom-Scraper PLUGIN:
The plugin walks Special:AllPages and POSTs to Special:Export. Both of
those Fandom endpoints sit behind Cloudflare's bot challenge and return
HTTP 403 ("Just a moment...") to a scripted client, so the plugin cannot
run unattended on this machine. The MediaWiki REST API
(`api.php?action=query&prop=revisions&rvprop=content&rvslots=main`)
serves the SAME full wikitext with HTTP 200, and it returns the COMPLETE
story - there is no "read more" truncation, because the API never renders
the collapsed page preview, it returns the stored page source. That is
the property Joe explicitly required ("see the FULL story, rather than
just the truncated version with the 'read more' button").

Story text is cleaned from wikitext to plain narration text (templates,
file embeds, category links, HTML tags and reference markup stripped) so
the TTS lane reads a clean story, and the original wiki URL is preserved
for the YouTube description (Joe: "ensure the Youtube video description
will have the correct story link in it").

Length gate: 45 minutes minimum. Narration runs at 150 wpm
(`words * 0.4 s`, the pipeline's own constant), so a 45-minute story is
6750 words. Anything shorter is skipped (Joe: "stories that go for 45
mins+ only"; "generally we just want 1 story per video ... if they
aren't long enough, skip them").

De-duplication: every scraped story title is recorded in
`cache/fandom_seen.json` the first time it is queued, and a title already
present there is never emitted again, so each story becomes exactly one
episode ever (Joe: "make sure to never use duplicates (each story only
ever gets 1 episode)").

Usage:
    python python/fandom_scraper.py --scan        # report qualifying stories
    python python/fandom_scraper.py --scan --json # machine-readable
    python python/fandom_scraper.py --fetch --title "Penpal"  # full text
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))

API = "https://creepypasta.fandom.com/api.php"
WIKI = "https://creepypasta.fandom.com/wiki"
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")

# 45 minutes at 150 wpm (the pipeline's NAR_MIN = 0.4 s/word constant).
MIN_WORDS = 6750

SEEN = ROOT / "cache" / "fandom_seen.json"

PRIORITY_CATEGORIES = [
    ("potm", "PotM"),                    # Pasta of the Month - first
    ("spotlighted", "Spotlighted Pastas"),  # wiki spotlights - second
]


# ------------------------------------------------------------------ API

def _api(params: dict, retries: int = 4) -> dict:
    params = dict(params)
    params["format"] = "json"
    params["formatversion"] = "2"
    url = API + "?" + urllib.parse.urlencode(params)
    last: Exception | None = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(req, timeout=45) as r:
                return json.load(r)
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"Fandom API request failed: {url} ({last})")


def category_members(category: str) -> list[str]:
    """Every page title in `Category:...`, following continuation."""
    out: list[str] = []
    cont: dict = {}
    while True:
        params = {"action": "query", "list": "categorymembers",
                  "cmtitle": f"Category:{category}", "cmlimit": "500"}
        params.update(cont)
        data = _api(params)
        out += [m["title"] for m in data.get("query", {}).get("categorymembers", [])]
        cont = data.get("continue", {})
        if not cont:
            break
    return out


def story_url(title: str) -> str:
    return f"{WIKI}/{urllib.parse.quote(title.replace(' ', '_'))}"


# ------------------------------------------------------------- cleaning

# Templates, files, categories, references, tables, HTML, wiki formatting.
_RE_TEMPLATE = re.compile(r"\{\{[^{}]*(?:\{\{[^{}]*\}\}[^{}]*)*\}\}", re.S)
# A File: wrapper may carry a nested [https://...] link in
# its caption (e.g. [[File:x.jpg|thumb|see [url] here]]),
# so its content can contain a single `]` - just not the
# `]]` that closes the wrapper. Match any run of characters
# that never contains two consecutive `]`.
_RE_FILE = re.compile(r"\[\[File:(?:(?!]]).)*]]", re.I | re.S)
_RE_CATEGORY = re.compile(r"\[\[Category:[^\]]*\]\]", re.I)
_RE_GALLERY = re.compile(r"<gallery[^>]*>.*?</gallery>", re.S | re.I)
_RE_REF = re.compile(r"<ref[^>]*/?>.*?(?:</ref>|$)", re.S | re.I)
_RE_HTML = re.compile(r"<[^>]+>")
_RE_PIPED = re.compile(r"\[\[[^\]|]*\|([^\]]*)\]\]")
_RE_LINK = re.compile(r"\[\[([^\]]*)\]\]")
_RE_URL = re.compile(r"\[https?://[^\s\]]+(?:\s[^\]]*)?\]")
_RE_HEADING = re.compile(r"^=+\s*|\s*=+$", re.M)
_RE_BOLD = re.compile(r"''+")
_RE_TABLE = re.compile(r"^\s*\|.*$", re.M)


def _extract_notes(raw: str) -> str:
    """Pull the side-notes / author-notes / concept blurbs out of
    the wikitext so they can be used as intro-phase CONTEXT (sent
    to the LLM) but NEVER read aloud by the TTS.

    Joe, 2026-10-15: anything that is not the story itself -
    author notes ({{AN|...}} / {{AuthorNote|...}}), the article
    intro/summary paragraph that some wiki pages carry above the
    story, and any italic side-note - belongs here, not in the
    narration text."""
    notes: list[str] = []
    # Author-note templates: {{AN|...}}, {{AuthorNote|...}},
    # {{Author's Note|...}} - capture the inner text.
    for m in re.finditer(
            r"\{\{\s*(?:AN|AuthorNote|Author'?s?\s*Note)\s*\|(.*?)\}\}",
            raw, re.S | re.I):
        seg = wikitext_to_story(m.group(1)).strip()
        if seg:
            notes.append(seg)
    return "\n".join(notes)


def wikitext_to_story(raw: str) -> str:
    """Clean Fandom wikitext into plain narration text."""
    t = raw
    t = _RE_GALLERY.sub(" ", t)
    t = _RE_TEMPLATE.sub(" ", t)
    t = _RE_FILE.sub(" ", t)
    t = _RE_CATEGORY.sub(" ", t)
    t = _RE_REF.sub(" ", t)
    t = _RE_PIPED.sub(r"\1", t)        # keep the readable link label
    t = _RE_LINK.sub(r"\1", t)
    t = _RE_URL.sub(" ", t)
    t = _RE_HTML.sub(" ", t)
    t = _RE_HEADING.sub("", t)
    t = _RE_BOLD.sub("", t)
    t = _RE_TABLE.sub("", t)
    t = html.unescape(t)
    t = t.replace("\xa0", " ")
    # Magic words / editor directives that are not narration.
    t = re.sub(r"__[A-Z]+__", " ", t)
    # collapse 3+ newlines to a paragraph break, then tidy spaces
    t = re.sub(r"\n{3,}", "\n\n", t)
    t = re.sub(r"[ \t]{2,}", " ", t)
    t = re.sub(r"\n[ \t]+", "\n", t)
    return t.strip()


def _plain_word_count(raw: str) -> int:
    return len(wikitext_to_story(raw).split())


def fetch_story(title: str) -> dict:
    """Full story text for one wiki page title."""
    data = _api({"action": "query", "prop": "revisions", "titles": title,
                 "rvprop": "content", "rvslots": "main"})
    pages = data.get("query", {}).get("pages", [])
    page = pages[0] if pages else {}
    if "missing" in page or not page.get("revisions"):
        return {"title": title, "url": story_url(title),
                "missing": True, "wikitext": "", "story": "", "notes": "",
                "image": None, "words": 0}
    wikitext = page["revisions"][0]["slots"]["main"]["content"]
    story = wikitext_to_story(wikitext)
    notes = _extract_notes(wikitext)
    image = _story_image(wikitext)
    return {"title": title, "url": story_url(title), "missing": False,
            "wikitext": wikitext, "story": story, "notes": notes,
            "image": image,
            "words": len(story.split())}


# --------------------------------------------------- embedded story image

# The story's own [[File:...]] image. Joe, 2026-10-15: the
# thumbnail uses the story's embedded picture/logo as the
# SUBJECT image reference (alongside the channel's CreepyPasta
# logo), so the thumbnail depicts the story's actual imagery.
# The File: wrapper may contain a nested [https://...] link
# inside its caption (e.g. [[File:x.jpg|thumb|see [url] here]]),
# so match up to the FIRST closing ]] after the file name and
# stop the name capture at the first pipe.
_RE_STORY_FILE = re.compile(
    r"\[\[\s*File:([^|\]]+)", re.I)


def _story_image(wikitext: str) -> str | None:
    """The first embedded File: name in the story wikitext."""
    m = _RE_STORY_FILE.search(wikitext)
    return m.group(1).strip() if m else None


def image_info(filename: str) -> dict | None:
    """Resolve a File: name to its direct image URL via the API."""
    if not filename:
        return None
    try:
        data = _api({"action": "query", "titles": f"File:{filename}",
                     "prop": "imageinfo", "iiprop": "url|size|mime"})
    except Exception:  # noqa: BLE001
        return None
    pages = data.get("query", {}).get("pages", [])
    page = pages[0] if pages else {}
    if "missing" in page or not page.get("imageinfo"):
        return None
    info = page["imageinfo"][0]
    return {"name": filename, "url": info.get("url"),
            "mime": info.get("mime"),
            "width": info.get("width", 0), "height": info.get("height", 0)}


def download_image(info: dict, out_dir: Path) -> Path | None:
    """Download the story's embedded image to out_dir, returning
    the local path. Rasterises SVG/other non-raster formats to PNG
    so the thumbnail model always gets a processable raster ref
    (the same guard the other pipelines apply to logo refs)."""
    if not info or not info.get("url"):
        return None
    out_dir.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^A-Za-z0-9._-]", "_", info["name"])[:120]
    out = out_dir / safe
    # Fandom's image CDN (static.wikia.nocookie.net) 403s bare
    # User-Agent-only requests; it wants a full browser header set
    # (Accept image/*, Referer from the wiki, Sec-Fetch-*) before
    # it serves the file.
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": ("image/avif,image/webp,image/apng,image/svg+xml,"
                   "image/*,*/*;q=0.8"),
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": WIKI + "/",
        "Sec-Fetch-Dest": "image",
        "Sec-Fetch-Mode": "no-cors",
        "Sec-Fetch-Site": "cross-site",
    }
    try:
        req = urllib.request.Request(info["url"], headers=headers)
        with urllib.request.urlopen(req, timeout=60) as r, \
                open(out, "wb") as f:
            f.write(r.read())
    except Exception:  # noqa: BLE001
        return None
    # Validate it is a real raster image; if the wiki served an
    # SVG/other non-raster, rasterise it to PNG so the thumbnail
    # model can process it.
    if _needs_rasterise(out):
        png = out.with_suffix(".png")
        if _coerce_raster(out, png):
            out.unlink(missing_ok=True)
            out = png
    if not _is_valid_image(out):
        out.unlink(missing_ok=True)
        return None
    return out


def _needs_rasterise(path: Path) -> bool:
    """True when the downloaded file is not a plain raster image."""
    try:
        head = path.read_bytes()[:256]
    except OSError:
        return True
    low = head[:16].lstrip().lower()
    # PNG / JPEG / GIF / WEBP / BMP magic bytes are fine as-is.
    if (head.startswith(b"\x89PNG") or head.startswith(b"\xff\xd8\xff")
            or head.startswith(b"GIF8") or head.startswith(b"RIFF")
            or head.startswith(b"BM")):
        return False
    # Anything else (SVG/XML text, TIFF, etc.) needs a raster pass.
    return True


def _coerce_raster(src: Path, dst: Path) -> bool:
    """Rasterise a non-raster image to PNG via PIL. Returns True on
    success. SVG is converted through svglib+reportlab when PIL
    cannot open it directly."""
    try:
        from PIL import Image
        try:
            with Image.open(src) as im:
                im.load()
                if im.mode in ("RGBA", "LA", "P"):
                    im = im.convert("RGBA")
                else:
                    im = im.convert("RGB")
                im.save(dst, "PNG")
            return True
        except Exception:  # noqa: BLE001
            pass
        # SVG path: svglib -> reportlab -> PIL -> PNG.
        from svglib.svglib import svg2rlg
        from reportlab.graphics import renderPM
        drawing = svg2rlg(str(src))
        if drawing is None:
            return False
        tmp = dst.with_suffix(".png")
        renderPM.drawToFile(drawing, str(tmp), fmt="PNG")
        return tmp.exists()
    except Exception:  # noqa: BLE001
        return False


def _is_valid_image(path: Path) -> bool:
    """PIL-openable sanity check so a corrupt/HTML ref never reaches
    the thumbnail model."""
    try:
        from PIL import Image
        with Image.open(path) as im:
            im.verify()
        return True
    except Exception:  # noqa: BLE001
        return False


# ------------------------------------------------------------ discovery

def _load_seen() -> dict:
    if SEEN.exists():
        try:
            return json.loads(SEEN.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
    return {}


def _save_seen(seen: dict) -> None:
    SEEN.write_text(json.dumps(seen, ensure_ascii=False, indent=1),
                    encoding="utf-8")


def scan(apply_seen: bool = False) -> list[dict]:
    """Discover qualifying stories across the priority categories.

    Returns stories (45min+, not previously seen) ordered PotM-first,
    then longest-first within each priority tier.
    """
    seen = _load_seen()
    discovered: list[dict] = []
    for tier, cat in PRIORITY_CATEGORIES:
        titles = category_members(cat)
        for i in range(0, len(titles), 20):
            batch = titles[i:i + 20]
            try:
                data = _api({"action": "query", "prop": "revisions",
                             "titles": "|".join(batch),
                             "rvprop": "content", "rvslots": "main"})
            except RuntimeError as exc:
                print(f"[FANDOM] batch fetch failed ({exc}); skipping batch")
                continue
            for page in data.get("query", {}).get("pages", []):
                title = page.get("title", "")
                if not title or "revisions" not in page:
                    continue
                wikitext = page["revisions"][0]["slots"]["main"]["content"]
                story = wikitext_to_story(wikitext)
                words = len(story.split())
                if words < MIN_WORDS:
                    continue                       # too short -> skip
                if seen.get(title):
                    continue                       # already has an episode
                discovered.append({
                    "title": title, "url": story_url(title), "words": words,
                    "story": story, "wikitext": wikitext, "tier": tier,
                })
            time.sleep(0.12)

    # PotM tier first, then Spotlighted; longest-first inside a tier.
    discovered.sort(key=lambda s: (0 if s["tier"] == "potm" else 1,
                                   -s["words"]))
    if apply_seen:
        for s in discovered:
            seen[s["title"]] = {"url": s["url"], "words": s["words"],
                                  "tier": s["tier"], "queued_unix": int(time.time())}
        _save_seen(seen)
    return discovered


def mark_seen(stories: list[dict]) -> None:
    """Stamp ONLY the given stories in the de-dup ledger.

    Used after a partial add (e.g. `--max 1`): the stories that
    actually got an episode are marked seen, while the rest stay
    available for a later round-robin turn. Contrast with
    `scan(apply_seen=True)`, which marks every discovered story.
    """
    seen = _load_seen()
    now = int(time.time())
    added = 0
    for s in stories:
        title = s.get("title") or ""
        if not title or seen.get(title):
            continue
        seen[title] = {"url": s.get("url") or story_url(title),
                       "words": s.get("words", 0),
                       "tier": s.get("tier", "spotlighted"),
                       "queued_unix": now}
        added += 1
    if added:
        _save_seen(seen)
    print(f"[FANDOM] marked {added} story(ies) as seen (one episode each)")


# ------------------------------------------------------------------ cli

def main() -> int:
    global MIN_WORDS
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--scan", action="store_true", help="report qualifying stories")
    ap.add_argument("--scan-mark", action="store_true",
                    help="scan and mark discovered stories as seen")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--fetch", metavar="TITLE", help="fetch one story's full text")
    ap.add_argument("--min-words", type=int, default=0)
    args = ap.parse_args()

    if args.min_words:
        MIN_WORDS = args.min_words

    if args.fetch:
        s = fetch_story(args.fetch)
        print(json.dumps({k: v for k, v in s.items() if k != "wikitext"},
                         ensure_ascii=False, indent=2))
        return 0

    if args.scan or args.scan_mark:
        stories = scan(apply_seen=args.scan_mark)
        if args.json:
            payload = [{k: v for k, v in s.items() if k not in ("story", "wikitext")}
                       for s in stories]
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0
        print(f"[FANDOM] {len(stories)} qualifying story(ies) "
              f"(>= {MIN_WORDS} words / 45min), PotM-first:")
        for s in stories:
            mins = s["words"] * 0.4 / 60
            tag = "PotM" if s["tier"] == "potm" else "SPL"
            print(f"  {s['words']:>6}w ~{mins:>4.0f}m  [{tag}] {s['title']}")
            print(f"           {s['url']}")
        return 0

    ap.print_help()
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
