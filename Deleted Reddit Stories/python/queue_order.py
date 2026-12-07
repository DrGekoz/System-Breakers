"""Stable ordering helpers for explicitly numbered multipart Reddit stories.

Two detection levels:

  * STRICT - an explicit keyword token: "Part 2", "Pt1/2", "Chapter IV",
    "Episode 6", "Book 3". Safe on any title.
  * LOOSE - additionally a TRAILING number or ROMAN numeral ("The Fangs of
    Dracula XII"). Joe's rule (2026-10-09) is that every part of a story stays in
    the same episode, and that series carries no "part" keyword at all, so the
    trailing form has to be recognised.

Loose detection is only acted on when TWO OR MORE items share the resulting
series key (`order_episode_parts` requires that), so a one-off title ending in a
number is never grouped. Trailing roman numerals must also be CANONICAL
(VIII yes, "div" no) so ordinary words are not misread as numerals.
"""
from __future__ import annotations

import re
import unicodedata

_PART = re.compile(r"\b(?:part|pt|chapter|ch|episode|ep|book|vol(?:ume)?)\s*\.?\s*"
                   r"(\d+|[ivxlcdm]+)(?:\s*/\s*\d+)?\b", re.I)
# A number/numeral at the very END of the title: "... Dracula XII", "... (2)".
_TRAILING = re.compile(r"(?:[\s\-–—:,(]+)(\d{1,3}|[ivxlcdm]{1,9})\s*[\)\]\.!?]*\s*$", re.I)
# A series opener that carries no numeral at all: "Uncle Wayne (Prologue)". Treated
# as part 0 so it sorts before Part 2/3/4 AND shares their series key - otherwise
# the prologue lands in its own episode and the rest of the series references a
# opening the viewer never heard.
_PROLOGUE = re.compile(r"\b(?:prologue|prelude)\b", re.I)
_ROMAN_VALUES = (("m", 1000), ("cm", 900), ("d", 500), ("cd", 400),
                 ("c", 100), ("xc", 90), ("l", 50), ("xl", 40),
                 ("x", 10), ("ix", 9), ("v", 5), ("iv", 4), ("i", 1))


def _int_to_roman(n: int) -> str:
    out = []
    for sym, val in _ROMAN_VALUES:
        while n >= val:
            out.append(sym)
            n -= val
    return "".join(out)


def _roman_to_int(token: str) -> int | None:
    """A CANONICAL roman numeral -> int, else None.

    Only canonical spellings pass: "xii" -> 12, while "div" (parses to 506 but is
    not how 506 is written) is rejected, so ordinary words cannot be read as part
    numbers. The old table held only i..x, so a series numbered in roman past ten
    ("The Fangs of Dracula IV / VII / XII / XVIII") was seen as unrelated stories
    and could be split across episodes.
    """
    t = (token or "").strip().lower()
    if not t or any(c not in "ivxlcdm" for c in t):
        return None
    total, i = 0, 0
    while i < len(t):
        for sym, val in _ROMAN_VALUES:
            if t.startswith(sym, i):
                total += val
                i += len(sym)
                break
        else:
            return None
    if not total or _int_to_roman(total) != t:
        return None
    return total


def part_number(title: str, loose: bool = False) -> int | None:
    """The part number of a title, or None when it is not a numbered part."""
    text = title or ""
    m = _PART.search(text)
    if m:
        token = m.group(1).lower()
        return int(token) if token.isdigit() else _roman_to_int(token)
    if _PROLOGUE.search(text):
        return 0
    if not loose:
        return None
    m = _TRAILING.search(text)
    if not m:
        return None
    token = m.group(1).lower()
    return int(token) if token.isdigit() else _roman_to_int(token)


def _strip_part(title: str, loose: bool) -> str:
    text = _PART.sub(" ", title or "")
    text = _PROLOGUE.sub(" ", text)
    if loose:
        text = _TRAILING.sub(" ", text)
    return text


def series_key(title: str, author: str = "", loose: bool = False) -> str | None:
    title = _strip_part(title, loose)
    title = re.sub(r"\b(?:finale|conclusion|continued)\b", " ", title, flags=re.I)
    title = unicodedata.normalize("NFKD", title).encode("ascii", "ignore").decode().lower()
    title = re.sub(r"[^a-z0-9]+", " ", title).strip()
    if not title:
        return None
    author = re.sub(r"[^a-z0-9]+", " ", (author or "").lower()).strip()
    return f"{author}|{title}"


# Author-index order overrides for H4V30N1YH311. These IDs were resolved from
# the author's Full Series index links; the index order is authoritative even
# where post titles use missing/stylized part numbers.
_H4V30_GOD_REWRITTEN_IDS = (
    "1rlltey", "1rmnbx5", "1rncopi", "1ro6oiu", "1rp11gu",
    "1rqwdu1", "1rspb83", "1s1013p", "1s5pso6", "1sby3ss",
    "1se8m7y", "1sjqx1v", "1t5dk69", "1t6aavq", "1ufcnvb",
)
_H4V30_WENDIGOON_IDS = ("1rogrh5", "1rparn3", "1rq6jce")
_H4V30_FULL_SERIES_ORDER = {
    pid: ("h4v30n1yh311|god of hunger rewritten", n)
    for n, pid in enumerate(_H4V30_GOD_REWRITTEN_IDS, 1)
}
_H4V30_FULL_SERIES_ORDER.update({
    pid: ("h4v30n1yh311|wendigoon is not human", n)
    for n, pid in enumerate(_H4V30_WENDIGOON_IDS, 1)
})


def _source_post_id(item: dict) -> str | None:
    url = str(item.get("url") or item.get("source_url") or item.get("permalink") or "")
    match = re.search(r"/comments/([a-z0-9]+)/", url, flags=re.I)
    return match.group(1).lower() if match else None


def is_standalone_full_series(item: dict) -> bool:
    """True for posts explicitly linked under H4V30's Full Series index."""
    return _source_post_id(item) in _H4V30_FULL_SERIES_ORDER


def _parts_of(item: dict) -> tuple[int | None, str | None]:
    post_id = _source_post_id(item)
    if post_id in _H4V30_FULL_SERIES_ORDER:
        series, order = _H4V30_FULL_SERIES_ORDER[post_id]
        return order, series
    title = str(item.get("title") or "")
    explicit_part = part_number(title, loose=True)
    explicit_key = series_key(title, str(item.get("author") or ""), loose=True)
    model_part = item.get("part_number")
    try:
        model_part = int(model_part) if model_part is not None else None
    except (TypeError, ValueError):
        model_part = None
    model_key = re.sub(r"[^a-z0-9]+", " ",
                       str(item.get("series_key") or "").casefold()).strip()
    return (explicit_part if explicit_part is not None else model_part,
            explicit_key or (f"{str(item.get('author') or '').casefold()}|{model_key}"
                             if model_key else None))


def _posted_of(item: dict) -> int:
    """The post timestamp, 0 when unknown (local sources have none)."""
    v = item.get("posted") or item.get("created_utc") or 0
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def series_groups(items: list[dict]) -> list[list[dict]]:
    """Every multipart series in the pool as a list of parts.

    Unlike `order_episode_parts` (which works on ONE episode's items and
    keeps ordinary positions), this scans the WHOLE pool: any series key
    that occurs two or more times anywhere is a series, and its parts are
    returned sorted by (part number, post date, pool position). Items
    that are not part of a series are NOT included in the result.

    Joe's rule (2026-10-11): every part of a story that exists must end
    up in the same episode, in part order, no matter how the episode
    queue is packed. The packer can only guarantee that if it ever sees
    the parts together - so callers must (a) unify a series' theme to
    the theme of its first part BEFORE theme-bucketing, and (b) keep
    parts adjacent in pool order so the atomic-block collapse in
    episode_packer.as_blocks finds them as one contiguous run.
    """
    keys = [_parts_of(it)[1] for it in items]
    counts: dict[str, int] = {}
    for k in keys:
        if k:
            counts[k] = counts.get(k, 0) + 1

    indexed: dict[str, list[tuple[int, int, int, dict]]] = {}
    for i, item in enumerate(items):
        number, key = _parts_of(item)
        if not key or counts.get(key, 0) < 2:
            continue
        # An unnumbered item sharing a series key with numbered siblings is
        # implicitly Part 1 - sort BEFORE any numbered part (10**9 put it last).
        sort_num = number if number is not None else 1
        indexed.setdefault(key, []).append(
            (sort_num, _posted_of(item), i, item))

    out: list[list[dict]] = []
    for key in indexed:
        if len(indexed[key]) < 2:
            continue
        run = sorted(indexed[key], key=lambda x: (x[0], x[1], x[2]))
        out.append([x[3] for x in run])
    return out


def order_episode_parts(items: list[dict]) -> list[dict]:
    """Keep ordinary item positions, but group each multipart story together at
    its first occurrence, parts in order.

    Part order is decided by, in priority:

      1. the explicit part number ("Part 3", "Pt1/2", "Chapter IV", "Prologue" = 0);
      2. the post DATE - an author who reposts the same title as a follow-up
         ("Uncle Wayne", then "Uncle Wayne" again) has no number to go by at all
         (Joe, 2026-10-09: "if they aren't showing part numbers you can go by the
         date / time they were posted");
      3. the original queue position, so nothing moves that need not move.
    """
    keys = [_parts_of(it)[1] for it in items]
    counts: dict[str, int] = {}
    for k in keys:
        if k:
            counts[k] = counts.get(k, 0) + 1

    indexed: dict[str, list[tuple[int, int, int, dict]]] = {}
    for i, item in enumerate(items):
        number, key = _parts_of(item)
        # A lone item is never grouped - an identical title has to occur twice
        # before "same story, next part" is assumed.
        if not key or counts.get(key, 0) < 2:
            continue
        # An unnumbered item sharing a series key with numbered siblings is
        # implicitly Part 1 - sort BEFORE any numbered part (10**9 put it last).
        sort_num = number if number is not None else 1
        indexed.setdefault(key, []).append(
            (sort_num, _posted_of(item), i, item))

    groups = {k: sorted(v, key=lambda x: (x[0], x[1], x[2]))
              for k, v in indexed.items() if len(v) > 1}
    if not groups:
        return list(items)
    first = {k: min(x[2] for x in v) for k, v in groups.items()}
    group_at = {i: k for k, i in first.items()}
    grouped_indexes = {x[2] for v in groups.values() for x in v}
    out: list[dict] = []
    for i, item in enumerate(items):
        if i in group_at:
            out.extend(x[3] for x in groups[group_at[i]])
        elif i not in grouped_indexes:
            out.append(item)
    return out
