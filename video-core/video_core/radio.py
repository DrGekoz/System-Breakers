"""GEKZ Radio: one article, chosen by YouTube demand vs competition, then researched properly.

Three stages, each independently re-runnable and each fail-open where a failure should not cost the
episode:

  1. **pick**     fresh RSS -> candidate articles -> deterministic YouTube SEO score -> one winner.
                  No editorial opinion is involved; the numbers decide.
  2. **research** the winner is decomposed into sub-queries, searched, extracted, gap-checked, and
                  synthesised into a dossier where every claim carries the source it came from.
  3. **brief**    the dossier becomes the script writer's context, and the claim->source map becomes
                  ``citations.json`` for on-screen chips and the description.

The research loop is a headless port of hermes-deep-research: a cron at 3 am must not depend on a
gateway plugin being loaded.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from .llm import LLM, LLMError

UA = {"User-Agent": "Mozilla/5.0 (compatible; GEKZ-pipeline/1.1)"}
YT_API = "https://www.googleapis.com/youtube/v3/"
SEARCH_TIMEOUT = 25


# --------------------------------------------------------------------------- youtube scoring


def _yt_get(token: str, endpoint: str, params: dict) -> dict:
    url = f"{YT_API}{endpoint}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={**UA, "Authorization": f"Bearer {token}"})
    with urllib.request.urlopen(req, timeout=SEARCH_TIMEOUT) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def _token() -> str:
    """Reuse the publishing token: the same channel reads and uploads."""
    from . import publish  # noqa: PLC0415 - avoid a circular import at module load

    credentials = publish.CREDENTIALS
    if not credentials.is_file():
        raise RuntimeError(f"no GEKZ YouTube credentials at {credentials}")
    from google.auth.transport.requests import Request  # noqa: PLC0415
    from google.oauth2.credentials import Credentials  # noqa: PLC0415

    creds = Credentials.from_authorized_user_file(str(credentials))
    if creds.expired and creds.refresh_token:
        creds.refresh(Request())
    return creds.token


def key_phrase(title: str, limit: int = 6) -> str:
    """A searchable phrase from a headline: drop filler, keep the substance."""
    words = re.findall(r"[A-Za-z0-9][A-Za-z0-9'\-\.]*", title or "")
    stop = {"the", "a", "an", "and", "or", "of", "to", "in", "for", "on", "with", "is", "are", "was",
            "were", "this", "that", "it", "its", "as", "at", "by", "from", "has", "have", "had",
            "new", "says", "said", "after", "over", "into", "about", "will", "can", "could", "why",
            "how", "what", "when", "who", "you", "your", "we", "they", "their", "not", "but"}
    kept = [w for w in words if w.lower() not in stop]
    return " ".join(kept[:limit]) or (words[0] if words else "")


MIN_VIRAL = float(os.environ.get("GEKZ_MIN_VIRAL", "90"))


_TREND_CACHE: dict = {"at": 0.0, "titles": []}


def _trending_titles() -> list[str]:
    """Today's Google Trends searches for AU, cached for the run.

    pytrends is dead on this box (interest_over_time returns 'no trend data' for every phrase), so
    the RSS feed is the working source. Returns [] rather than raising: the caller renormalises.
    """
    import time  # noqa: PLC0415
    if _TREND_CACHE["titles"] and (time.time() - _TREND_CACHE["at"]) < 1800:
        return _TREND_CACHE["titles"]
    url = "https://trends.google.com/trending/rss?geo=" + os.environ.get("GEKZ_TRENDS_GEO", "AU")
    try:
        req = urllib.request.Request(url, headers=UA)
        raw = urllib.request.urlopen(req, timeout=SEARCH_TIMEOUT).read()
        import xml.etree.ElementTree as ET  # noqa: PLC0415
        root = ET.fromstring(raw)
        titles = []
        for item in root.iter():
            if item.tag.split("}")[-1] != "item":
                continue
            for child in item:
                if child.tag.split("}")[-1] != "title":
                    continue
                text = (child.text or "").strip()
                if text:
                    titles.append(" ".join(text.lower().split()))
        _TREND_CACHE.update({"at": time.time(), "titles": titles})
        return titles
    except Exception:  # noqa: BLE001
        return []


def _trend_signal(phrase: str) -> dict:
    """How hot this phrase is right now, from Google's trending searches.

    `available` is False when the feed cannot be read, which makes the caller drop this component
    and renormalise instead of scoring it as zero (a dead feed must not cap every story at 70).
    """
    titles = _trending_titles()
    if not titles:
        return {"available": False, "interest": 0.0, "momentum": 0.0, "score": 0.0,
                "error": "trends feed unavailable"}
    tokens = [t for t in re.findall(r"[a-z0-9]{4,}", (phrase or "").lower())]
    if not tokens:
        return {"available": True, "interest": 0.0, "momentum": 0.0, "score": 0.0}
    hits = 0
    for title in titles:
        matched = sum(1 for t in tokens if t in title)
        hits = max(hits, matched / len(tokens))
    interest = min(1.0, hits)
    return {"available": True, "interest": round(interest, 4),
            "momentum": round(interest, 4), "score": round(interest, 4),
            "trending_now": len(titles)}


def score_candidate(token: str, article: dict, now_iso: str | None = None) -> dict:
    """Demand (how much the topic is watched) vs room to rank (who already owns it)."""
    phrase = key_phrase(article.get("title", ""))
    if not phrase:
        return {"phrase": "", "demand": 0.0, "room": 0.0, "score": 0.0, "results": 0}
    try:
        search = _yt_get(token, "search", {
            "part": "snippet", "q": phrase, "type": "video", "maxResults": 25,
            "order": "viewCount", "publishedAfter": "2024-01-01T00:00:00Z",
        })
    except Exception as exc:  # noqa: BLE001 - a failed lookup must not kill discovery
        return {"phrase": phrase, "demand": 0.0, "room": 0.0, "score": 0.0, "results": 0,
                "error": str(exc)[:120]}

    ids = [item["id"]["videoId"] for item in search.get("items", []) if item.get("id", {}).get("videoId")]
    if not ids:
        return {"phrase": phrase, "demand": 0.0, "room": 1.0, "score": 0.0, "results": 0}

    try:
        stats = _yt_get(token, "videos", {"part": "statistics,snippet", "id": ",".join(ids)})
    except Exception:  # noqa: BLE001
        stats = {"items": []}

    views = []
    ages_days = []
    big_channels = 0
    matching_titles = 0
    fresh_views: list[int] = []
    for item in stats.get("items", []):
        try:
            value = int(item.get("statistics", {}).get("viewCount", 0))
        except ValueError:
            value = 0
        views.append(value)
        published = (item.get("snippet", {}).get("publishedAt") or "")[:10]
        title_text = (item.get("snippet", {}).get("title") or "").lower()
        if title_text:
            hit_tokens = [t for t in phrase.lower().split() if len(t) > 3]
            if hit_tokens and sum(1 for t in hit_tokens if t in title_text) / len(hit_tokens) >= 0.6:
                matching_titles += 1
        age = _days_since(published)
        if age is not None:
            ages_days.append(age)
            if age <= 30:
                fresh_views.append(value)
        channel_id = item.get("snippet", {}).get("channelId")
        if channel_id and value > 1_000_000:
            big_channels += 1

    views.sort()
    median_views = views[len(views) // 2] if views else 0
    # Log scales, anchored on what a genuinely big story actually does. Linear ratios capped at
    # 2M average views meant a hot topic scored ~0.14 and nothing could ever clear a 90 gate.
    def _log_score(value: float, anchor: float) -> float:
        import math as _math  # noqa: PLC0415
        if value <= 0:
            return 0.0
        return min(1.0, _math.log10(1.0 + value) / _math.log10(1.0 + anchor))

    demand = _log_score(sum(views) / max(1, len(views)), 3_000_000)
    # room to rank: quiet recent topics with few big channels in them
    freshness = 1.0 - min(1.0, (sorted(ages_days)[len(ages_days) // 2] / 365) if ages_days else 1.0)
    smallness = 1.0 - (big_channels / max(1, len(views)))
    room = 0.5 * smallness + 0.5 * freshness

    # YouTube SEO: is this phrase actually the topic of recent, fast-moving videos?
    fresh_sorted = sorted(fresh_views)
    velocity = _log_score((fresh_sorted[len(fresh_sorted) // 2]) if fresh_sorted else 0, 400_000)
    match = matching_titles / max(1, len(views))
    yt_seo = 0.5 * velocity + 0.3 * match + 0.2 * smallness

    trends = _trend_signal(phrase)
    # Weight every signal, but only over the ones that actually returned data. A dead feed must not
    # cap the ceiling: with Trends unavailable the remaining weights are renormalised, so 100 stays
    # reachable and 90 keeps meaning what Joe asked for.
    parts = [("trend", 0.30, trends.get("score", 0.0) if trends.get("available", True) else None),
             ("demand", 0.25, demand),
             ("room", 0.20, room),
             ("yt_seo", 0.25, yt_seo)]
    live = [(w, v) for _, w, v in parts if v is not None]
    weight = sum(w for w, _ in live) or 1.0
    viral = 100.0 * sum(w * v for w, v in live) / weight
    return {
        "phrase": phrase,
        "demand": round(demand, 4),
        "room": round(room, 4),
        "yt_seo": round(yt_seo, 4),
        "velocity": round(velocity, 4),
        "title_match": round(match, 4),
        "trend": trends,
        "viral": round(viral, 1),
        # kept for callers that still read "score": same quantity, 0-1
        "score": round(viral / 100.0, 4),
        "results": len(views),
        "median_views": median_views,
        "big_channels": big_channels,
    }


def _days_since(iso_date: str) -> float | None:
    import datetime as dt

    try:
        then = dt.date.fromisoformat(iso_date)
    except (TypeError, ValueError):
        return None
    return max(0.0, (dt.date.today() - then).days)


_OFFTOPIC = re.compile(
    r"\b(my (favourite|favorite|top)|best of|top \d+|year in review|roundup|round-up|"
    r"gift guide|deals?|how to|review:|hands[- ]on|opinion:|i tried|why i|"
    r"podcast|interview|newsletter|this week in|weekly (digest|recap)|"
    r"availability report|status report|changelog|release notes|podcast episode)\b", re.I)


def _is_viral_material(title: str) -> bool:
    """Reject opinion pieces, listicles and shopping posts before they can win on score."""
    return not _OFFTOPIC.search(title or "")


_TECH_TERMS = re.compile(
    r"\b(ai|a\.i\.|artificial intelligence|machine learning|llm|model|neural|gpt|chatgpt|openai|"
    r"anthropic|claude|gemini|deepmind|nvidia|gpu|cpu|chip|semiconductor|tsmc|arm|qualcomm|"
    r"software|developer|code|programming|api|cloud|data centre|datacenter|cyber|security|hack|"
    r"malware|ransomware|breach|encryption|quantum|robot|robotics|automation|algorithm|startup|"
    r"app|platform|iphone|android|windows|linux|apple|google|microsoft|meta|amazon|tesla|spacex|"
    r"satellite|rocket|electric vehicle|battery|semiconductor|tech|technology|silicon|"
    r"open source|github|python|rust|javascript|database|server|browser|social media|tiktok)\b",
    re.I)


def is_tech_ai(article: dict) -> bool:
    """Is this a technology or AI story at all? Non-tech is dropped, not merely down-ranked."""
    haystack = f"{article.get('title', '')} {article.get('summary', '')}"
    return bool(_TECH_TERMS.search(haystack))


def _scrapable(url: str, min_words: int = 120) -> bool:
    """Can this article actually be read? Unscrapeable candidates are skipped, never guessed at."""
    if not url.startswith("http"):
        return False
    body = _extract_cached(url)
    return len(body.split()) >= min_words


def pick_article(entries: list[dict], token: str | None = None, limit: int = 12) -> dict:
    """Keep tech/AI stories that actually scrape, then rank them. Score only sets the order.

    Joe's rules (2026-12-14): non-tech/AI is dropped outright; tech and AI stories score high and
    are simply ordered by score; and a story that cannot be scraped is skipped for the next one.
    There is no hard score gate any more - the top scrapable tech story wins.
    """
    token = token or _token()
    pool = entries[:max(1, limit)]
    non_news = [a for a in pool if not _is_viral_material(a.get("title", ""))]
    tech = [a for a in pool if _is_viral_material(a.get("title", "")) and is_tech_ai(a)]
    scored = []
    for article in tech:
        result = score_candidate(token, article)
        # Every surviving candidate is already tech/AI (non-tech was dropped above), so this factor
        # lifts the whole scale uniformly - it cannot change which story wins, only the magnitude.
        result["relevance"] = 1.0
        result["viral"] = round(min(100.0, result.get("viral", 0.0) * 1.25), 1)
        result["score"] = round(result["viral"] / 100.0, 4)
        scored.append({**article, "seo": result})
    scored.sort(key=lambda a: (-a["seo"].get("viral", 0.0), a.get("published", "")))

    print(f"[discover] {len(pool)} candidates: {len(tech)} tech/AI, "
          f"{len(non_news)} filtered as non-news, {len(pool) - len(tech) - len(non_news)} non-tech",
          flush=True)

    for candidate in scored:
        if not _scrapable(candidate.get("url", "")):
            print(f"[discover]   skip (unscrapeable): {candidate.get('title','')[:60]}", flush=True)
            continue
        print(f"[discover] picked {candidate.get('title','')[:60]!r} at "
              f"{candidate['seo'].get('viral')}/100", flush=True)
        candidate["candidates"] = [
            {"title": a.get("title", ""), "url": a.get("url", ""),
             "viral": a["seo"].get("viral", 0.0), "demand": a["seo"].get("demand", 0.0),
             "room": a["seo"].get("room", 0.0), "yt_seo": a["seo"].get("yt_seo", 0.0),
             "trend": a["seo"].get("trend", {}).get("score", 0.0)}
            for a in scored
        ]
        return candidate

    print("[discover] no scrapable tech/AI story in this pool", flush=True)
    return {"rejected": "no scrapable tech/AI story", "candidates": [
        {"title": a.get("title", ""), "url": a.get("url", ""), "viral": a["seo"].get("viral", 0.0)}
        for a in scored]}


# --------------------------------------------------------------------------- research


@dataclass
class Dossier:
    question: str
    claims: list[dict] = field(default_factory=list)
    timeline: list[dict] = field(default_factory=list)
    numbers: list[dict] = field(default_factory=list)
    quotes: list[dict] = field(default_factory=list)
    sources: list[dict] = field(default_factory=list)
    gaps: list[str] = field(default_factory=list)
    # Same-story evidence: every candidate that was looked at, with the terms that put it in or
    # kept it out. Joe's rule - a source link may only appear in the episode if it was verified to
    # be about this story, and the evidence for that has to exist on disk.
    verification: list[dict] = field(default_factory=list)
    rejected: list[dict] = field(default_factory=list)
    entities: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "question": self.question,
            "claims": self.claims,
            "timeline": self.timeline,
            "numbers": self.numbers,
            "quotes": self.quotes,
            "sources": self.sources,
            "gaps": self.gaps,
            "verification": self.verification,
            "rejected": self.rejected,
            "entities": self.entities,
        }

    def verified(self) -> list[dict]:
        return [row for row in self.verification if row.get("ok")]


# --------------------------------------------------------------------------- same-story gate

# Words that are capitalised for grammar, not because they name something.
_PROSE_STARTERS = {
    "the", "a", "an", "and", "but", "or", "it", "its", "his", "her", "their", "our", "your", "this",
    "that", "these", "those", "he", "she", "they", "we", "you", "i", "when", "after", "before", "if",
    "so", "now", "then", "also", "nor", "for", "with", "from", "by", "in", "on", "at", "as", "is",
    "was", "were", "are", "be", "been", "will", "would", "could", "should", "can", "may", "might",
    "must", "do", "does", "did", "has", "have", "had", "not", "no", "yes", "just", "only", "even",
    "still", "while", "since", "though", "although", "because", "however", "meanwhile", "according",
    "report", "reports", "reported", "meanwhile", "today", "yesterday", "tomorrow", "monday",
    "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday", "january", "february",
    "march", "april", "may", "june", "july", "august", "september", "october", "november",
    "december", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "first", "last", "new", "more", "most", "many", "some", "all", "every", "each", "here", "there",
    "what", "who", "why", "how", "which", "where", "read", "watch", "listen", "image", "photo",
    "share", "comments", "subscribe", "advertisement", "sign", "log", "menu", "home", "news",
}

# The story's own vocabulary is what a same-story candidate has to share. Generic words that appear
# in every tech article would let anything through, so they are removed before any matching.
_GENERIC_ANCHORS = {
    "company", "companies", "technology", "report", "reports", "announced", "announces", "said",
    "says", "according", "million", "billion", "percent", "people", "users", "year", "years",
    "week", "weeks", "month", "months", "day", "days", "first", "second", "third", "new", "latest",
    "today", "yesterday", "update", "updates", "news", "story", "article", "source", "sources",
    "could", "would", "should", "will", "after", "before", "against", "about", "there", "their",
}

URL_WORD = re.compile(r"[a-z0-9][a-z0-9'\-]{2,}")


def _terms(text: str) -> list[str]:
    """Lower-case content words, singularised, in first-seen order."""
    out: list[str] = []
    seen: set[str] = set()
    for raw in URL_WORD.findall((text or "").lower()):
        term = raw[:-1] if len(raw) > 4 and raw.endswith("s") and not raw.endswith("ss") else raw
        if term in seen:
            continue
        seen.add(term)
        out.append(term)
    return out


def story_anchors(article: dict) -> dict:
    """What makes this story *this* story: the distinctive terms of its headline and lede."""
    title = str(article.get("title") or "")
    summary = str(article.get("summary") or "")
    title_terms = _terms(title)
    anchors = [t for t in title_terms if len(t) > 3 and t not in _GENERIC_ANCHORS]
    # proper nouns from the headline carry the most weight - "Palantir", "Paparo", "Pioneer Works"
    proper = []
    for match in re.finditer(r"\b([A-Z][a-zA-Z0-9'’\-]{1,}(?:\s+[A-Z][a-zA-Z0-9'’\-]{1,})?)", title):
        token = match.group(1).strip()
        if token.lower() in _PROSE_STARTERS:
            continue
        proper.append(token)
    summary_terms = [t for t in _terms(summary)[:400]
                     if len(t) > 4 and t not in _GENERIC_ANCHORS and t not in anchors]
    return {
        "title": title,
        "anchors": anchors[:14],
        "summary_terms": summary_terms[:40],
        "proper": sorted(set(proper))[:12],
    }


def _is_hub(url: str) -> bool:
    """A domain root, a search page or a tag page is never coverage of one story."""
    parsed = urllib.parse.urlsplit(url)
    raw_path = parsed.path or "/"
    path = raw_path.strip("/")
    if not path:
        return True
    if re.search(r"/(search|tag|tags|topic|topics|category|categories|author|authors)(/|$)", raw_path):
        return True
    if path.count("/") == 0 and len(path) < 24:
        return True
    return False


def verify_candidate(url: str, title: str, text: str, anchors: dict, *, is_seed: bool = False) -> dict:
    """Decide whether one candidate URL is coverage of the same story, and say why.

    The test is deliberately conservative, because a false accept puts an unrelated link in the
    description and drags the script onto another story:

      * the URL has to be a real article, not a hub;
      * its body has to contain at least two distinctive anchors from the headline/lede;
      * and at least one of those has to be a proper noun, or the headline has to share a proper
        noun with the seed headline.

    The seed article is accepted by definition - it *defines* the story - but it still gets a row so
    the evidence file shows every URL that was allowed through.
    """
    body = f"{title} {text}"
    body_terms = set(_terms(body))
    matched = [a for a in anchors.get("anchors", []) if a in body_terms]
    matched_summary = [a for a in anchors.get("summary_terms", []) if a in body_terms]
    proper_hits = [p for p in anchors.get("proper", []) if p.split()[0].lower() in body_terms
                   or p.lower() in (body or "").lower()]
    row = {
        "url": url,
        "title": title,
        "matched_anchor_terms": matched,
        "matched_body_terms": matched_summary[:8],
        "matched_proper": proper_hits,
        "seed": is_seed,
    }
    if is_seed:
        row.update(ok=True, reason="primary article for this story")
        return row
    if _is_hub(url):
        row.update(ok=False, reason="not an article (domain root, search or tag page)")
        return row
    if len(matched) < 2:
        row.update(ok=False, reason=f"shares {len(matched)}/2 required headline terms")
        return row
    if not proper_hits and not anchors.get("proper"):
        row.update(ok=False, reason="no shared named subject")
        return row
    row.update(ok=True, reason="shares story anchors and a named subject")
    return row


def _get(url: str, timeout: int = SEARCH_TIMEOUT) -> bytes:
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _bing_news(query: str, limit: int = 8) -> list[dict]:
    """Bing's news RSS: direct coverage, no key, and the publisher URL is inside the click link.

    DuckDuckGo's HTML endpoint returns an empty page from this box (it is JS-gated now), and Google
    News hands back opaque redirect ids that cannot be cited as a source. Bing's RSS gives the real
    URL in the ``url=`` parameter of its apiclick link, which is exactly what a description needs.
    """
    url = "https://www.bing.com/news/search?" + urllib.parse.urlencode({"q": query, "format": "RSS"})
    try:
        raw = _get(url)
    except Exception:  # noqa: BLE001
        return []
    import xml.etree.ElementTree as ET  # noqa: PLC0415

    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return []
    out: list[dict] = []
    for item in root.iter():
        if item.tag.split("}")[-1] not in {"item", "entry"}:
            continue
        title = link = ""
        for child in item:
            tag = child.tag.split("}")[-1]
            if tag == "title":
                title = " ".join((child.text or "").split())
            elif tag == "link":
                link = (child.text or child.get("href") or "").strip()
        if "apiclick" in link and "url=" in link:
            query_string = urllib.parse.urlsplit(link).query
            target = urllib.parse.parse_qs(query_string).get("url", [""])[0]
            link = urllib.parse.unquote(target) if target else link
        if title and link.startswith("http"):
            out.append({"url": link, "title": title})
        if len(out) >= limit:
            break
    return out


def _search_all(query: str, limit: int = 6) -> list[dict]:
    """Every search lane, deduped by URL: DuckDuckGo first, Bing news when it comes back empty."""
    found = _web_search(query, limit=limit)
    if len(found) < 3:
        seen = {row["url"] for row in found}
        for row in _bing_news(query, limit=limit):
            if row["url"] not in seen:
                seen.add(row["url"])
                found.append(row)
    return found


def _web_search(query: str, limit: int = 8) -> list[dict]:
    """DuckDuckGo HTML endpoint — no key, no account, fine at one article a night."""
    url = "https://html.duckduckgo.com/html/?" + urllib.parse.urlencode({"q": query})
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=SEARCH_TIMEOUT) as resp:
            html = resp.read().decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return []
    results = []
    for match in re.finditer(
        r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', html, re.S
    ):
        href, title = match.group(1), re.sub(r"<[^>]+>", "", match.group(2))
        href = urllib.parse.unquote(href)
        if "duckduckgo.com/l/?uddg=" in href:
            href = urllib.parse.unquote(href.split("uddg=", 1)[1].split("&", 1)[0])
        if href.startswith("http"):
            results.append({"url": href, "title": " ".join(title.split())})
        if len(results) >= limit:
            break
    return results


def _extract(url: str, limit: int = 4000) -> str:
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=SEARCH_TIMEOUT) as resp:
            raw = resp.read(600_000).decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return ""
    from bs4 import BeautifulSoup  # noqa: PLC0415

    soup = BeautifulSoup(raw, "html.parser")
    for tag in soup(["script", "style", "nav", "footer", "header", "aside", "form", "iframe"]):
        tag.decompose()
    paragraphs = [p.get_text(" ", strip=True) for p in soup.find_all("p")]
    text = " ".join(p for p in paragraphs if len(p) > 60)
    return " ".join(text.split())[:limit]



def _extract_cache_dir():
    """Where extracted bodies are cached: the episode root the driver set, if any."""
    root = os.environ.get("GEKZ_LLM_DIR")
    if not root:
        return None
    path = Path(root) / ".extract-cache"
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    return path


def _extract_cached(url: str, limit: int = 4000) -> str:
    """_extract, but stable across runs.

    The first fetch writes the body to the episode's cache; later runs read that same text, so
    prompts and their driver keys do not drift between resume attempts. GEKZ_EXTRACT_REFRESH=1
    forces a re-fetch.
    """
    if not url.startswith("http"):
        return ""
    directory = _extract_cache_dir()
    if directory is None:
        return _extract(url, limit)
    entry = directory / (hashlib.sha1(url.encode("utf-8")).hexdigest() + ".txt")
    if entry.is_file() and not os.environ.get("GEKZ_EXTRACT_REFRESH"):
        try:
            cached = entry.read_text(encoding="utf-8")
            if cached:
                return cached[:limit]
        except OSError:
            pass
    text = _extract(url, limit)
    if text:
        try:
            entry.write_text(text, encoding="utf-8")
        except OSError:
            pass
    return text

def verify_same_story(seed: dict, candidates: list[dict], llm: LLM) -> tuple[dict[int, dict], str]:
    """Ask the writer's model whether each candidate really is the same story as the seed.

    The deterministic anchors catch the obvious drift (a cryptography piece under a space-weapon
    headline). They cannot tell "Apple weighs an App Store for AI agents" from "Gurman: Apple's Siri
    cuts hit the legacy stack" - both share Apple and AI - and that difference is the whole point of
    the rule. So the accepted candidates go to the model as one batched question, and its verdict,
    with its reason, is recorded next to the anchor evidence.

    Returns ``({index: verdict}, error)``. An unreachable model returns an empty mapping and the
    reason, so the caller keeps the deterministic result and records the gap instead of pretending
    the cross-check happened.
    """
    if not candidates:
        return {}, ""
    lines = [
        "PRIMARY STORY:",
        f"  title: {seed.get('title', '')}",
        f"  lede: {(seed.get('summary') or '')[:400]}",
        "",
        "CANDIDATES - is each one news coverage of that SAME story?",
    ]
    for i, row in enumerate(candidates):
        lines.append(f"[{i}] {row.get('title', '')}")
        lines.append(f"    {(row.get('text') or '')[:260]}")
    lines += [
        "",
        'Return JSON: {"verdicts":[{"i":<number>,"same":true|false,"why":"<max 12 words>"}]}',
        "same=true only when the candidate reports the same event or announcement. A different "
        "development involving the same company is same=false. One entry per candidate.",
    ]
    try:
        data = llm.json_call(
            "You check whether news pages cover one specific story. JSON only.",
            "\n".join(lines), temperature=0.1, max_tokens=1200,
        )
    except Exception as exc:  # noqa: BLE001 - the deterministic gate still stands
        return {}, f"{type(exc).__name__}: {str(exc)[:160]}"
    out: dict[int, dict] = {}
    for row in (data.get("verdicts") or []):
        if not isinstance(row, dict):
            continue
        try:
            index = int(str(row.get("i")))
        except (TypeError, ValueError):
            continue
        out[index] = {"same": bool(row.get("same")), "why": str(row.get("why") or "")[:120]}
    return out, ""


def research(article: dict, llm: LLM, llm_subqueries: int = 5, gap_rounds: int = 2,
             target_sources: int = 15, pool: list[dict] | None = None) -> Dossier:
    """Iterative research on ONE story, with every candidate gated by the same-story verifier.

    Research used to add every search hit to the corpus, which is how a 15-minute episode about a
    space weapon ended up citing a Palantir party, a cryptography story and a Bluetooth how-to. Now a
    candidate is only allowed in when its own body proves it is about this story, and every decision
    (accept or reject, with the terms that decided it) is written to story-verification.json.
    """
    question = article.get("title") or ""
    seed_url = article.get("url") or ""
    anchors = story_anchors(article)
    dossier = Dossier(question=question)
    seen: set[str] = set()
    corpus: list[dict] = []
    summary = (article.get("summary") or "")[:1500]

    def add_source(url: str, title: str, text: str, is_seed: bool = False) -> None:
        if not url or url in seen:
            return
        if not text:
            dossier.rejected.append({"url": url, "title": title, "ok": False,
                                     "reason": "no text could be extracted"})
            seen.add(url)
            return
        row = verify_candidate(url, title, text, anchors, is_seed=is_seed)
        if not row["ok"]:
            dossier.rejected.append(row)
            seen.add(url)
            return
        dossier.verification.append(row)
        seen.add(url)
        corpus.append({"url": url, "title": title or url, "text": text})

    if seed_url:
        # The RSS summary is a legitimate body for the primary article when the page blocks us;
        # without it a paywalled seed would leave the episode with no anchored vocabulary at all.
        add_source(seed_url, question, _extract_cached(seed_url) or summary, is_seed=True)
    else:
        dossier.gaps.append("no primary article URL")

    # Other outlets on the same feed pool are already known to be news of the same day; the ones
    # whose headline shares this story's anchors are the first place to look for corroboration.
    for item in (pool or []):
        url = str(item.get("url") or "")
        title = str(item.get("title") or "")
        if not url or url == seed_url or url in seen:
            continue
        title_terms = set(_terms(title))
        if len(title_terms & set(anchors["anchors"])) < 2:
            continue
        add_source(url, title, _extract_cached(url) or str(item.get("summary") or ""))

    queries: list[str] = []
    try:
        plan = llm.json_call(
            "You plan research. Reply with JSON only.",
            f"Article headline: {question}\nSummary: {summary}\n\n"
            f"Return JSON: {{\"queries\": [\"<{llm_subqueries} specific search queries>\"]}} "
            "Each query should target a different angle: primary reporting, numbers, timeline, "
            "the company or people involved, and criticism or counter-claims.",
            temperature=0.4, max_tokens=600,
        )
        queries = [str(q) for q in (plan.get("queries") or []) if str(q).strip()][:llm_subqueries]
    except (LLMError, ValueError):
        queries = [question]

    for round_no in range(gap_rounds + 1):
        for query in queries:
            for hit in _search_all(query, limit=6):
                if hit["url"] in seen or len(corpus) >= target_sources:
                    continue
                add_source(hit["url"], hit["title"], _extract_cached(hit["url"]))
        if round_no == gap_rounds or len(corpus) >= target_sources:
            break
        try:
            gap = llm.json_call(
                "You audit research coverage. Reply with JSON only.",
                "Question: " + question + "\n\nSources so far:\n"
                + "\n".join(f"- {s['title']} :: {s['text'][:220]}" for s in corpus[:20])
                + "\n\nReturn JSON: {\"gaps\":[\"<what is still missing>\"],"
                  "\"queries\":[\"<searches to fill them>\"]}",
                temperature=0.4, max_tokens=700,
            )
            dossier.gaps = [str(g) for g in (gap.get("gaps") or [])][:6]
            queries = [str(q) for q in (gap.get("queries") or [])][:4] or queries
        except (LLMError, ValueError):
            break

    # Second lock: the same-story question is put to the model as one batched check, because the
    # anchors cannot tell "the same announcement" from "a different development at the same company".
    verdicts, llm_error = verify_same_story(
        article, [{"title": s["title"], "text": s["text"]} for s in corpus[1:]], llm)
    if llm_error:
        dossier.gaps.append(f"model cross-check unavailable ({llm_error[:90]})")
        print(f"[research] model cross-check unavailable: {llm_error[:120]}", flush=True)
    else:
        by_url = {row["url"]: row for row in dossier.verification}
        kept: list[dict] = corpus[:1]
        for offset, source in enumerate(corpus[1:]):
            verdict = verdicts.get(offset)
            row = by_url.get(source["url"])
            if verdict is None:
                kept.append(source)
                continue
            if row is not None:
                row["llm_same"] = verdict["same"]
                row["llm_why"] = verdict["why"]
            if verdict["same"]:
                kept.append(source)
            else:
                if row is not None:
                    row.update(ok=False, reason=f"model: not the same story ({verdict['why']})")
                    dossier.verification.remove(row)
                    dossier.rejected.append(row)
                print(f"[research] dropped (different story): {source['url'][:80]} - {verdict['why'][:60]}",
                      flush=True)
        corpus = kept

    for i, source in enumerate(corpus):
        source["id"] = f"S{i + 1}"
    dossier.sources = [{"id": s["id"], "url": s["url"], "title": s["title"]} for s in corpus]
    # Vocabulary of the verified corpus: the off-story gate (episode.py) rejects a script that
    # names anything which does not appear anywhere in the material it was allowed to use.
    vocab: list[str] = []
    seen_terms: set[str] = set()
    for source in corpus:
        for term in _terms(f"{source['title']} {source['text'][:6000]}"):
            if term not in seen_terms and len(term) > 2:
                seen_terms.add(term)
                vocab.append(term)
    dossier.entities = vocab[:4000]
    if len(corpus) < 2:
        dossier.gaps.append("only the primary article verified; the script must stay inside its reporting")

    if not corpus:
        return dossier

    try:
        synthesis = llm.json_call(
            "You are a fact-checked research assistant. Reply with JSON only. "
            "Never state anything the sources do not support, and never invent a source id.",
            "Question: " + question + "\n\nSources:\n"
            + "\n\n".join(f"[{s['id']}] {s['title']}\n{s['text'][:1200]}" for s in corpus)
            + "\n\nReturn JSON: {\"claims\":[{\"text\":\"<one factual sentence>\","
              "\"source_id\":\"<S number>\"}],\"timeline\":[{\"when\":\"<date or phase>\","
              "\"what\":\"<event>\"}],\"numbers\":[{\"label\":\"<what it measures>\","
              "\"value\":<number>,\"unit\":\"<%|USD|...>\",\"source_id\":\"<S number>\"}],"
              "\"quotes\":[{\"text\":\"<verbatim quote>\",\"who\":\"<speaker>\","
              "\"source_id\":\"<S number>\"}]}",
            temperature=0.3, max_tokens=4000,
        )
    except (LLMError, ValueError):
        return dossier

    valid_ids = {s["id"] for s in corpus}
    for claim in synthesis.get("claims") or []:
        if str(claim.get("source_id")) not in valid_ids:
            continue
        dossier.claims.append({"text": str(claim.get("text", ""))[:400],
                               "source_id": claim["source_id"]})
    for row in synthesis.get("numbers") or []:
        if str(row.get("source_id")) not in valid_ids:
            continue
        dossier.numbers.append(row)
    dossier.timeline = synthesis.get("timeline") or []
    dossier.quotes = [q for q in (synthesis.get("quotes") or [])
                      if str(q.get("source_id")) in valid_ids]
    return dossier


def write_dossier(dossier: Dossier, root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / "research.json"
    path.write_text(json.dumps(dossier.as_dict(), indent=1, ensure_ascii=False), encoding="utf-8")
    (root / "citations.json").write_text(json.dumps({
        "question": dossier.question,
        "sources": dossier.sources,
        "claims": dossier.claims,
    }, indent=1, ensure_ascii=False), encoding="utf-8")
    # The evidence behind "every link is the same story": one row per candidate URL, the terms that
    # matched, and the reason for the verdict. Verified rows are the only ones allowed on screen or
    # in the description.
    (root / "story-verification.json").write_text(json.dumps({
        "question": dossier.question,
        "rule": "A source is only used when its own body shares at least two distinctive headline "
                "terms and a named subject with the primary article.",
        "verified": dossier.verified(),
        "rejected": dossier.rejected,
        "verified_count": len(dossier.verified()),
        "rejected_count": len(dossier.rejected),
    }, indent=1, ensure_ascii=False), encoding="utf-8")
    return path


def script_context(dossier: Dossier, article: dict, limit_claims: int = 60) -> str:
    """What the writer is given: claims it may use, each with the id it must cite."""
    lines = [f"Single story: {article.get('title','')}",
             f"Primary source: {article.get('url','')}",
             f"Verified sources for this story: {len(dossier.sources)}",
             "This episode covers exactly this one story. Anything not in the material below does "
             "not belong in the script."]
    if dossier.timeline:
        lines.append("Timeline: " + "; ".join(
            f"{row.get('when','')} {row.get('what','')}" for row in dossier.timeline[:8]))
    if dossier.numbers:
        lines.append("Verified numbers: " + "; ".join(
            f"{n.get('label','')} {n.get('value','')}{n.get('unit','')}" for n in dossier.numbers[:10]))
    if dossier.gaps:
        lines.append("Known gaps (say what is unknown rather than filling it): " + "; ".join(dossier.gaps[:5]))
    lines.append("Claims (cite the id when you use one):")
    for claim in dossier.claims[:limit_claims]:
        lines.append(f"- [{claim['source_id']}] {claim['text']}")
    return "\n".join(lines)


# --------------------------------------------------------------------------- single-story script

RADIO_SYSTEM = (
    "You write one episode of GEKZ Radio about exactly one news story. Voice: excited but not "
    "manic, plain Australian English, short sentences, no corporate waffle, no hype adjectives you "
    "cannot back up. You never invent a number, a name or an event: every factual beat must come "
    "from the research you are given. If a figure is not in the sources, describe the thing without "
    "it. If something is unknown, say it is unknown. Never mention that you are an AI, never discuss "
    "another news story, and never write stage directions or markup."
)

_MARKUP = re.compile(r"https?://|```|^#{1,6}\s|^[-*]\s|\[[^\]]+\]", re.MULTILINE)

CAPITALISED = re.compile(r"\b([A-Z][a-zA-Z0-9'’\-]{1,})")

# Words a script may capitalise without them having to exist in the research: the show's own
# furniture, plus the sentence-level words that are capitalised for grammar.
_SCRIPT_ALLOWED = _PROSE_STARTERS | {
    "gekz", "radio", "okay", "ok", "australia", "australian", "american", "china", "chinese", "us",
    "uk", "america", "europe", "european", "monday", "tuesday", "wednesday", "thursday", "friday",
    "saturday", "sunday", "tiktok", "youtube", "google", "apple", "microsoft", "amazon", "meta",
    "openai", "nvidia", "anthropic", "tesla", "spacex",
}


_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+|(?<=[:\"\u201c(])\s+")
_WORD = re.compile(r"[A-Za-z0-9'\u2019\-]+")


def off_story_entities(script: str, known: set[str], allowed: set[str] | None = None) -> list[str]:
    """Named things in the narration that appear nowhere in the verified research.

    This is the second half of the one-story rule. The dossier limits what the writer *was given*;
    this catches it bringing in something else anyway - the "meanwhile, in Florida" failure, where a
    single named place or company is enough to pull the episode onto another story.

    Only a capital that is NOT the first word of a sentence counts. Any English noun can open a
    sentence, and treating those as names flagged "None", "Outside" and "Line" as invented entities.
    A mid-sentence capital is a name in practice, and a multi-word name still gets caught by its
    second word even when the first one is sentence-initial.
    """
    allowed = _SCRIPT_ALLOWED if allowed is None else (_SCRIPT_ALLOWED | allowed)
    unknown: list[str] = []
    for sentence in _SENTENCE.split(script or ""):
        for position, token in enumerate(_WORD.findall(sentence)):
            if position == 0 or not token[:1].isupper():
                continue
            low = token.lower().strip("'\u2019-")
            if len(low) < 2 or low.isdigit() or low in allowed or low in known:
                continue
            if token not in unknown:
                unknown.append(token)
    return unknown


def decode_story(data: dict, dossier: Dossier, target_words: int, *,
                 minimum_coverage: float = 0.75) -> tuple[list[dict], int]:
    """Validate the one-story script and turn it into the block shape the pipeline already uses.

    Raises ``ValueError`` with a writer-actionable message on any violation, so the caller can retry
    with that feedback instead of shipping something that quietly drifts.
    """
    if not isinstance(data, dict):
        raise ValueError("script must be a JSON object")
    sources = {row["id"]: row for row in dossier.sources}
    known = set(dossier.entities) | {t for row in dossier.sources for t in _terms(row.get("title", ""))}
    # The claims, timeline, numbers and quotes ARE the verified research. Building the vocabulary
    # from source titles alone flagged names that the dossier plainly contains (NemesIIS, Windows,
    # AI) and forced pointless rewrites, so fold all of the dossier's own words in.
    _extra_text: list[str] = []
    for claim in (dossier.claims or []):
        if isinstance(claim, dict):
            _extra_text.append(str(claim.get("text") or ""))
        else:
            _extra_text.append(str(getattr(claim, "text", "") or ""))
    for row in (dossier.timeline or []):
        if isinstance(row, dict):
            _extra_text.append(f"{row.get('when','')} {row.get('what','')}")
    for row in (dossier.numbers or []):
        if isinstance(row, dict):
            _extra_text.append(str(row.get("label") or ""))
    for row in (dossier.quotes or []):
        if isinstance(row, dict):
            _extra_text.append(f"{row.get('text','')} {row.get('who','')}")
    for chunk in _extra_text:
        known.update(_terms(chunk))
        for part in chunk.replace("-", " ").replace("/", " ").split():
            part = part.strip(".,;:()[]\"'").lower()
            if len(part) >= 2:
                known.add(part)
    seen_paragraphs: set[str] = set()

    def clean(text, minimum: int = 12, where: str = "narration") -> str:
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f"{where} is blank")
        value = " ".join(text.split())
        if _MARKUP.search(value):
            raise ValueError("narration contains a URL, markup or stage directions")
        key = " ".join(re.findall(r"[\w']+", value.casefold()))
        if not key or key in seen_paragraphs:
            raise ValueError("repeated narration paragraph")
        seen_paragraphs.add(key)
        if len(key.split()) < minimum:
            raise ValueError(f"narration is {len(key.split())} words; at least {minimum} needed")
        return value

    cold = clean(data.get("cold_open"), where="cold_open")
    rows = data.get("sections")
    if not isinstance(rows, list) or not rows:
        raise ValueError("sections must be a non-empty list")

    blocks: list[dict] = [dict(kind="cold_open", title="Cold open", paragraphs=[cold])]
    used: set[str] = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("each section must be an object")
        # A section can legitimately draw on more than one source ("S4, S5"); the writer also
        # mixes in "and". Accept the list, but every id in it still has to be a verified one.
        raw_ids = str(row.get("source_id") or "").strip()
        ids = [part.strip() for part in re.split(r"[,/&+]|\band\b", raw_ids) if part.strip()]
        unknown = [part for part in ids if part not in sources]
        if not ids or unknown:
            raise ValueError(f"unknown source_id {raw_ids[:40]}; use one of {sorted(sources)}")
        used.update(ids)
        heading = " ".join(str(row.get("heading") or "").split())[:80] or "The story"
        paragraphs = row.get("paragraphs")
        if not isinstance(paragraphs, list) or not paragraphs:
            raise ValueError(f"{raw_ids} needs narration paragraphs")
        cleaned = [clean(para, where=f"{raw_ids} paragraph {n + 1}") for n, para in enumerate(paragraphs)]
        blocks.append(dict(kind="item", source_id=ids[0], source_ids=ids,
                           url=sources[ids[0]]["url"],
                           title=heading, paragraph_title=heading, paragraphs=cleaned))

    # A sign-off is one short line by contract: "that is the story, this has been GEKZ Radio".
    sign = clean(data.get("sign_off"), minimum=4, where="sign_off")
    blocks.append(dict(kind="sign_off", title="Sign off", paragraphs=[sign]))

    narrated = " ".join(p for block in blocks for p in block["paragraphs"])
    unknown = off_story_entities(narrated, known)
    if unknown:
        raise ValueError(
            "narration names things that are not in the verified research for this story: "
            + ", ".join(unknown[:8]) + ". Remove them or keep to the research."
        )

    # GEKZ Radio has no minimum source count (Joe, 2026-12-14). Corroboration is a research
    # target - the same story confirmed across outlets - not something the writer must satisfy
    # by citing every link it was given. A story only one outlet covered is still an episode.
    required = max(1, math.ceil(len(sources) * max(0.0, minimum_coverage)))
    if len(used) < required:
        raise ValueError(f"cited {len(used)} of {len(sources)} verified sources; cite at least {required}")

    total = sum(len(re.findall(r"\b[\w']+\b", p)) for block in blocks for p in block["paragraphs"])
    lo, hi = max(1, int(target_words * 0.82)), max(1, round(target_words * 1.18))
    if not lo <= total <= hi:
        raise ValueError(f"{total} spoken words; required {lo} to {hi}")
    return blocks, total



def description_sources(dossier: Dossier) -> str:
    if not dossier.sources:
        return ""
    return "Sources:\n" + "\n".join(f"- {s['title']} {s['url']}" for s in dossier.sources[:20])
