"""The three shows: what each one covers, how it finds it, and how it is written."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

from .assets import Entry

UA = {"User-Agent": "Mozilla/5.0 (compatible; GEKZ-pipeline/1.0)"}

TECH_FEEDS = [
    "https://techcrunch.com/feed/",
    "https://www.theverge.com/rss/index.xml",
    "https://arstechnica.com/feed/",
    "https://feeds.arstechnica.com/arstechnica/technology-lab",
    "https://www.engadget.com/rss.xml",
    "https://hnrss.org/frontpage",
    "https://github.blog/feed/",
    "https://www.theregister.com/headlines.atom",
]


# --------------------------------------------------------------------------- fetching


def _get(url: str, timeout: int = 25) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _plain(text: str) -> str:
    from bs4 import BeautifulSoup
    return ' '.join(BeautifulSoup(text, 'html.parser').get_text(' ', strip=True).split())


def fetch_feed(url: str, limit: int = 25) -> list[dict]:
    try:
        raw = _get(url)
    except Exception:  # noqa: BLE001
        return []
    out: list[dict] = []
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return []

    for item in root.iter():
        tag = item.tag.split("}")[-1]
        if tag not in {"item", "entry"}:
            continue
        title = link = summary = published = ""
        for child in item:
            ctag = child.tag.split("}")[-1]
            if ctag == "title":
                title = _plain(child.text or '')
            elif ctag == "link":
                link = child.get("href") or (child.text or "").strip()
            elif ctag in {"description", "summary", "content", "encoded"}:
                candidate = _plain(''.join(child.itertext()))
                if len(candidate) > len(summary):
                    summary = candidate
            elif ctag in {"pubDate", "published", "updated"}:
                published = (child.text or "").strip()
        if title and link:
            out.append({"title": title, "url": link, "summary": summary[:2800],
                        "published": published, "feed": url})
        if len(out) >= limit:
            break
    return out


def hn_front_page(limit: int = 20) -> list[dict]:
    try:
        data = json.loads(_get("https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage=30"))
    except Exception:  # noqa: BLE001
        return []
    out = []
    for hit in data.get("hits", [])[:limit]:
        title = hit.get("title") or ""
        url = hit.get("url") or f"https://news.ycombinator.com/item?id={hit.get('objectID')}"
        if title:
            out.append({"title": title, "url": url,
                        "summary": (hit.get("story_text") or "")[:400],
                        "points": hit.get("points", 0), "feed": "hn"})
    return out


def github_new_repos(days: int = 21, min_stars: int = 120, limit: int = 40) -> list[dict]:
    since = (dt.date.today() - dt.timedelta(days=days)).isoformat()
    q = f"created:>{since} stars:>{min_stars}"
    url = (
        "https://api.github.com/search/repositories?"
        + urllib.parse.urlencode({"q": q, "sort": "stars", "order": "desc", "per_page": limit})
    )
    headers = dict(UA)
    token = os.environ.get("GITHUB_TOKEN") or _token_from_env()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            data = json.loads(r.read().decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001
        return []
    out = []
    for repo in data.get("items", []):
        out.append(
            {
                "title": repo.get("full_name", ""),
                "url": repo.get("html_url", ""),
                "summary": repo.get("description") or "",
                "stars": repo.get("stargazers_count", 0),
                "language": repo.get("language") or "",
                "created": (repo.get("created_at") or "")[:10],
                "topics": repo.get("topics") or [],
            }
        )
    return out


def _token_from_env() -> str | None:
    env_file = Path.home() / "AppData/Local/hermes/.env"
    if not env_file.is_file():
        return None
    for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.strip().startswith("GITHUB_TOKEN="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None


def repo_exists(url: str) -> bool:
    """Verify an entry against GitHub before it can go on screen."""
    m = url.rstrip("/").split("github.com/")
    if len(m) != 2:
        return False
    api = f"https://api.github.com/repos/{m[1]}"
    headers = dict(UA)
    token = os.environ.get("GITHUB_TOKEN") or _token_from_env()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        with urllib.request.urlopen(urllib.request.Request(api, headers=headers), timeout=20) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False


# --------------------------------------------------------------------------- show specs


@dataclass
class ShowSpec:
    id: str
    name: str
    register: str
    target_minutes: float
    cold_open: str
    structure: str
    system_prompt: str
    sign_off: str
    entries: list[dict] = field(default_factory=list)

    def words_target(self) -> int:
        from .config import words_for_minutes

        return words_for_minutes(self.target_minutes, self.register)


RADIO = ShowSpec(
    id="radio",
    name="GEKZ Radio",
    register="excited",
    target_minutes=15.0,
    cold_open=("One cold open that states the single thing this story is about, in two sentences, "
               "and why it landed today."),
    structure=(
        "ONE story, told properly: what happened, the specific numbers, who is affected, the "
        "timeline, why it matters, and the honest caveat or what is still unknown. No second story, "
        "no roundup. End with a sign-off."
    ),
    system_prompt=(
        "You write the daily script for GEKZ Radio, a fast, high-energy technology news show that "
        "covers exactly ONE story per episode. "
        "Voice: excited but not manic, plain Australian English, short sentences, no corporate "
        "waffle, no hype adjectives you cannot back up. You never invent a number: every figure "
        "must come from the source material you are given. If a figure is not in the sources, "
        "describe the thing without it. Never mention that you are an AI."
    ),
    sign_off="Close with one short sign-off line naming the show.",
)

SAUCE = ShowSpec(
    id="sauce",
    name="The Sauce",
    register="sauce",
    target_minutes=10.5,
    cold_open="One cold open naming the single most interesting tool and why it is worth eight minutes.",
    structure=(
        "Cover 4 to 6 new tools. For each: what it is in one plain sentence, what it replaces, "
        "the one detail that makes it different, and who should not bother. End with a sign-off."
    ),
    system_prompt=(
        "You write The Sauce, a daily show about newly released developer and AI tools. Voice: "
        "wry, knowing, amused, slightly smug, as if letting the viewer in on something most "
        "people have not found yet. Plain Australian English. You only describe tools that exist "
        "in the material you are given, with their real star counts and real descriptions. Never "
        "invent a feature. Never mention that you are an AI."
    ),
    sign_off="Close with one short sign-off line naming the show.",
)

ICEBERG = ShowSpec(
    id="iceberg",
    name="Iceberg Videos",
    register="iceberg",
    target_minutes=24.0,
    cold_open="One cold open that states the premise: how deep this goes, and that most people never get past the top.",
    structure=(
        "Descend through five tiers, from widely known to genuinely obscure, one tier at a time. "
        "Each entry gets its tier, its name, and two or three sentences of why it matters. Vary "
        "the pacing: short entries near the top, longer and stranger as you go deeper."
    ),
    system_prompt=(
        "You write Iceberg Videos, a measured documentary series about how deep a technical "
        "subject really goes. Voice: calm, deliberate, slightly sceptical, a pragmatic engineer "
        "explaining something without selling it. Plain Australian English. You only name real, "
        "verifiable public projects, papers and documented incidents - never a product of your "
        "own imagination, never a local tool, never anything belonging to the channel's owner. "
        "Never mention that you are an AI."
    ),
    sign_off="Close with one short sign-off line naming the show.",
)

SHOWS = {"radio": RADIO, "sauce": SAUCE, "iceberg": ICEBERG}


def _repo_context(repo: dict) -> dict:
    url = str(repo.get('url') or '')
    match = re.fullmatch(r'https://github\.com/([\w.-]+/[\w.-]+)/?',url,re.ASCII)
    if not match:
        return repo
    for filename in ('README.md','readme.md','README.rst'):
        try:
            raw = _get(f'https://raw.githubusercontent.com/{match[1]}/HEAD/{filename}',timeout=6).decode('utf-8','replace')[:16000]
        except (OSError, ValueError):
            continue
        raw = re.sub(r'(?ms)^\s*```.*?^\s*```[^\n]*',' ',raw)
        raw = re.sub(r'!\[[^\]]*\]\([^\n]*?\)',' ',raw)
        raw = re.sub(r'\[([^\]]+)\]\([^)]+\)',r'\1',raw)
        if text := _plain(raw):
            return {**repo,'summary':f"{repo.get('summary') or ''}\nREADME: {text[:2500]}"}
    return repo


def discover(show: ShowSpec, limit: int = 14) -> list[dict]:
    """Candidate material, with the source URL kept for attribution and scraping."""
    if show.id == "radio":
        with ThreadPoolExecutor(max_workers=6) as pool:
            feeds = list(pool.map(lambda feed: fetch_feed(feed, limit=8), TECH_FEEDS))
        feeds.append(hn_front_page(limit=12))
        # Round-robin sources rather than filling the slate with the first feed.
        items = [group[i] for i in range(max(map(len,feeds),default=0)) for group in feeds if i < len(group)]
        seen: set[str] = set()
        out: list[dict] = []
        for it in items:
            key = it["title"].lower()[:70]
            if key in seen:
                continue
            seen.add(key)
            out.append(it)
        return out[:limit]

    if show.id == "sauce":
        repos = github_new_repos(days=21, min_stars=120, limit=limit)
        if len(repos) < 10:
            older = github_new_repos(days=60, min_stars=120, limit=limit)
            known = {r['url'] for r in repos}
            repos.extend(r for r in older if r['url'] not in known)
        with ThreadPoolExecutor(max_workers=6) as pool:
            repos = list(pool.map(_repo_context,repos[:limit]))
        return [
            {
                "title": r["title"],
                "url": r["url"],
                "summary": r.get("summary") or "",
                "stars": r.get("stars"),
                "language": r.get("language"),
            }
            for r in repos
        ]

    # Iceberg: the showrunner prompt generates the entry ladder itself; episodes.py verifies
    # each URL against GitHub before the entry is allowed on screen.
    return []


ICEBERG_TIERS = [
    ("1", "Everyone has heard of this", 100_000, 10_000_000),
    ("2", "Well known if you work in tech", 20_000, 120_000),
    ("3", "Known to specialists", 4_000, 25_000),
    ("4", "Rarely discussed", 600, 6_000),
    ("5", "Almost nobody knows this", 0, 900),
]

ICEBERG_SHOWRUNNER = (
    "You are the showrunner for Iceberg Videos. Produce the entry ladder for one episode.\n\n"
    "RULES - these are hard:\n"
    "- Every entry must be a REAL, PUBLICLY VERIFIABLE project, paper, standard or documented "
    "incident. Give the real URL. If you are not certain an item exists, leave it out.\n"
    "- NO self-promotion, NO local or private tools, NO invented product names, NO entries "
    "belonging to the channel owner.\n"
    "- Entries are ordered from widely known (tier 1) to genuinely obscure (tier 5).\n"
    "- Star counts on the GitHub repos must fall in the tier's range.\n"
    "- Three-part filter for every entry: (a) what is it, (b) why does it exist, (c) why does "
    "almost nobody know it at this tier.\n\n"
    "Return JSON: {\"subject\": \"<the episode subject>\", \"entries\": ["
    "{\"tier\": 1, \"title\": \"<name>\", \"url\": \"<real url>\", "
    "\"why\": \"<two or three sentences>\"}]}"
)


def iceberg_entries(llm, count: int = 18) -> list[dict]:
    """Ask the showrunner for the ladder, then drop anything that will not verify."""
    tiers = "\n".join(
        f"  tier {t}: {label} (~{lo:,}-{hi:,} GitHub stars)" for t, label, lo, hi in ICEBERG_TIERS
    )
    user = (
        f"Build an entry ladder of about {count} entries across exactly these five tiers:\n"
        f"{tiers}\n\n"
        "Return the JSON described in your instructions."
    )
    data = llm.json_call(ICEBERG_SHOWRUNNER, user, temperature=0.8, max_tokens=12000)
    rows = data.get("entries") or []
    subject = (data.get("subject") or "how deep this goes").strip()

    verified: list[dict] = []
    for row in rows:
        url = (row.get("url") or "").strip()
        title = (row.get("title") or "").strip()
        if not title or not url:
            continue
        if "github.com" in url and not repo_exists(url):
            continue
        try:
            tier = int(row.get("tier") or 1)
        except (TypeError, ValueError):
            tier = 1
        tier = max(1, min(5, tier))
        verified.append(
            {
                "title": title,
                "url": url,
                "summary": (row.get("why") or "")[:500],
                "tier": tier,
                "tier_label": next((lbl for t, lbl, _, _ in ICEBERG_TIERS if t == str(tier)),
                                   "deep"),
                "subject": subject,
            }
        )
    return verified
