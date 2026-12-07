"""Which source links belong in an episode description, per show.

Joe's rule (2026-12-07): every link printed in a description must be verifiable evidence for what
that episode actually covers - and "the same story" means something different on each show:

    radio    ONE story   -> the verified same-story dossier built in ``radio.py``
    sauce    4-6 tools   -> one link per tool the script names, and that link must be the tool
                            itself, not an article or a publisher page about it
    iceberg  one subject -> every entry is about the ladder's one subject

Before this existed, every non-radio episode printed the whole 26-item discovery slate plus inset
pages (Wikipedia portraits, stock photos), so descriptions carried links to things the episode
never mentioned.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

# Hosts that publish *about* things. A link on one of these is coverage, not the project itself,
# so it never counts as evidence that a tool or repo is what the description says it is.
PUBLISHERS = {
    "medium.com", "substack.com", "dev.to", "hashnode.dev", "reddit.com", "news.ycombinator.com",
    "twitter.com", "x.com", "youtube.com", "youtu.be", "linkedin.com", "facebook.com",
    "instagram.com", "tiktok.com", "wikipedia.org", "wikimedia.org", "britannica.com",
    "nytimes.com", "washingtonpost.com", "theguardian.com", "bbc.co.uk", "bbc.com", "cnn.com",
    "reuters.com", "bloomberg.com", "theverge.com", "arstechnica.com", "techcrunch.com",
    "engadget.com", "wired.com", "zdnet.com", "theregister.com", "venturebeat.com", "pcmag.com",
    "newsweek.com", "forbes.com", "businessinsider.com", "techradar.com", "tomshardware.com",
    "stackoverflow.com", "quora.com", "gist.github.com", "pastebin.com", "notion.site",
}

# Words that identify nothing: an entry sharing only these with the ladder is not connected to it.
GENERIC = {
    "the", "and", "for", "with", "from", "that", "this", "into", "your", "you", "are", "was", "were",
    "has", "have", "had", "its", "his", "her", "their", "they", "them", "but", "not", "all", "any",
    "can", "will", "may", "one", "two", "new", "now", "how", "why", "what", "when", "who", "use",
    "used", "using", "via", "out", "off", "over", "under", "more", "most", "less", "than", "then",
    "also", "just", "like", "make", "made", "get", "got", "set", "run", "runs", "tool", "tools",
    "project", "projects", "repo", "repos", "github", "library", "libraries", "framework", "app",
    "apps", "code", "software", "open", "source", "free", "release", "released", "version", "based",
    "simple", "fast", "small", "lightweight", "modern", "awesome", "best", "easy", "powerful",
}

_WORD = re.compile(r"[a-z0-9][a-z0-9.+#_-]*")
_GH_SLUG = re.compile(r"github\.com/([\w.-]+)/([\w.-]+)", re.IGNORECASE)


def _tokens(text: str) -> set[str]:
    return {w.strip("._-") for w in _WORD.findall((text or "").lower()) if len(w) > 2} - GENERIC


def entry_name(entry: dict) -> str:
    """The tool/project name an entry stands for: its title, else its GitHub slug."""
    title = (entry.get("title") or "").strip()
    if title:
        return title
    match = _GH_SLUG.search(entry.get("url") or "")
    return match.group(2) if match else ""


def _name_forms(entry: dict) -> set[str]:
    """Every spelling the narration might use for this entry."""
    forms: set[str] = set()
    name = entry_name(entry)
    if name:
        forms.add(name.lower())
    match = _GH_SLUG.search(entry.get("url") or "")
    if match:
        forms.add(match.group(2).lower())
        forms.add(f"{match.group(1)}/{match.group(2)}".lower())
    for token in list(forms):
        for part in re.split(r"[-_.\s/]+", token):
            if len(part) > 2:
                forms.add(part)
    return {f for f in forms if f}


def covered_entries(entries: list[dict], script_text: str) -> list[dict]:
    """Entries the script actually names, in order of first mention."""
    low = " " + re.sub(r"[^a-z0-9]+", " ", (script_text or "").lower()) + " "
    found: list[tuple[int, int, dict]] = []
    for index, entry in enumerate(entries or []):
        positions = [low.find(" " + form.replace("-", " ").replace("_", " ") + " ")
                     for form in _name_forms(entry)]
        hits = [p for p in positions if p >= 0]
        if hits:
            found.append((min(hits), index, entry))
    return [entry for _, _, entry in sorted(found, key=lambda row: (row[0], row[1]))]


def _host(url: str) -> str:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    for prefix in ("www.", "m.", "old."):
        if host.startswith(prefix):
            host = host[len(prefix):]
    return host


def _is_publisher(host: str) -> bool:
    return any(host == p or host.endswith("." + p) for p in PUBLISHERS)


def link_is_self(entry: dict) -> tuple[bool, str]:
    """True when the entry's URL is the thing itself, not a page that merely mentions it."""
    url = (entry.get("url") or "").strip()
    if not url:
        return False, "no url"
    match = _GH_SLUG.search(url)
    if match:
        return True, "github repo"
    host = _host(url)
    if _is_publisher(host):
        return False, "publisher page, not the project"
    name_tokens = _tokens(entry_name(entry))
    if not name_tokens:
        return False, "entry has no name to verify"
    if name_tokens <= _tokens(host):
        return True, "domain is the project"
    path = urlsplit(url).path.rstrip("/")
    last = path.rsplit("/", 1)[-1].rsplit(".", 1)[0] if path else ""
    if last and name_tokens <= _tokens(last):
        return True, "name is the whole page slug"
    return False, "url does not name the entry"


def _disconnected(entries: list[dict]) -> list[dict]:
    """Deterministic fallback: ladder entries sharing no subject token with any other entry.

    Only used when no model is available. Ladder entries legitimately chain on thin vocabulary
    (COBOL -> Fortran -> Ada), so this only fires on a ladder big enough for an outlier to stand
    out, and only when an entry shares nothing at all with the rest.
    """
    if len(entries) < 6:
        return []
    sets = [_tokens(f"{e.get('title') or ''} {e.get('summary') or ''}") for e in entries]
    out = []
    for index, tokens in enumerate(sets):
        others = [sets[o] for o in range(len(sets)) if o != index]
        if tokens and not any(tokens & other for other in others):
            out.append(entries[index])
    return out


SUBJECT_SYSTEM = (
    "You check whether every item in a documentary ladder is about the same single subject. "
    "Reply with JSON only."
)


def review_subject(entries: list[dict], llm=None,
                   subject_hint: str = "") -> tuple[list[dict], list[dict]]:
    """Keep the entries that are about one subject; record the rest with a reason.

    Iceberg's ladder is model-generated, so lexical overlap cannot decide membership: COBOL,
    Fortran and Ada are one subject with no shared words. Ask the model for the ladder's subject
    and for the indexes that do not belong to it, and fall back to the deterministic check when
    the model is unavailable rather than dropping good entries on vocabulary alone.
    """
    entries = [e for e in (entries or []) if isinstance(e, dict)]
    if len(entries) < 2:
        return entries, []
    if llm is not None:
        listing = "\n".join(
            f"{i}. {e.get('title') or ''} - {(e.get('summary') or '')[:160]}"
            for i, e in enumerate(entries))
        user = (f"Declared subject: {subject_hint or '(derive it from the ladder)'}\n\n"
                f"Ladder:\n{listing}\n\n"
                'Return JSON: {"subject": "<one line>", "off_subject": [<indexes>], '
                '"reasons": {"<index>": "<short reason>"}}')
        try:
            data = llm.json_call(SUBJECT_SYSTEM, user, temperature=0.0, max_tokens=900)
        except Exception:  # noqa: BLE001 - a reviewer outage must not take the episode down
            data = {}
        if data:
            flagged = set()
            for value in data.get("off_subject") or []:
                if str(value).strip().lstrip("-").isdigit():
                    flagged.add(int(value))
            reasons = {}
            for key, value in (data.get("reasons") or {}).items():
                if str(key).strip().lstrip("-").isdigit():
                    reasons[int(key)] = str(value)
            kept = [e for i, e in enumerate(entries) if i not in flagged]
            rejected = [{**entries[i], "reason": reasons.get(i, "not about the ladder's subject")}
                        for i in sorted(flagged) if 0 <= i < len(entries)]
            return kept, rejected
    dropped = _disconnected(entries)
    dropped_ids = {id(e) for e in dropped}
    return ([e for e in entries if id(e) not in dropped_ids],
            [{**e, "reason": "shares no subject with the ladder"} for e in dropped])


def description_sources(show_id: str, entries: list[dict], script_text: str,
                        llm=None, subject_hint: str = "") -> tuple[list[str], list[dict]]:
    """The URLs a description may print, and the entries rejected with a reason.

    ``radio`` is handled by ``radio.description_sources`` (verified dossier); passing its entries
    through here returns them untouched so callers have one entry point.
    """
    entries = [e for e in (entries or []) if isinstance(e, dict)]
    rejected: list[dict] = []
    kept: list[dict] = []

    if show_id == "radio":
        kept = entries
    elif show_id == "sauce":
        for entry in covered_entries(entries, script_text):
            ok, reason = link_is_self(entry)
            if ok:
                kept.append(entry)
            else:
                rejected.append({**entry, "reason": reason})
    else:  # iceberg, and anything else ladder-shaped
        candidates, rejected = review_subject(entries, llm=llm, subject_hint=subject_hint)
        for entry in candidates:
            ok, reason = link_is_self(entry)
            if ok:
                kept.append(entry)
            else:
                rejected.append({**entry, "reason": reason})

    urls: list[str] = []
    for entry in kept:
        url = entry.get("url")
        if isinstance(url, str) and url and url not in urls:
            urls.append(url)
    return urls, rejected
