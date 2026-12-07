"""Canonical reader for the Deleted Reddit Stories episode queue.

`cache/Episode Queue.txt` is the authoritative source list for every episode
from 013 onward: which Reddit posts (or local story files) belong to which
episode, in what order. Everything that needs "what is in episode N" reads it
through this module instead of re-parsing the file ad hoc.

    python python/episode_queue.py --episode 13            # URLs, one per line
    python python/episode_queue.py --episode 13 --json     # full item JSON
    python python/episode_queue.py --list                  # episode summary
    python python/episode_queue.py --range 13 37 --json     # several episodes

Item shape::

    {"author": "DrainedOrange", "title": "Georgie Wants Out.",
     "url": "https://www.reddit.com/r/...", "words": 1934}

Custom episodes (014, 015) carry ``local`` instead of ``url`` - the path of a
supplied .txt story file - and are ingested through `import_local_story.py`.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
QUEUE = ROOT / "cache" / "Episode Queue.txt"

# Everything from this marker to EOF is the deferred backlog (accepted submitted
# stories awaiting a Confessions partner). Backlog entries are NOT episodes and
# must never be returned by the main queue reader.
_BACKLOG_MARKER = "\n## BACKLOG"


def _main_text(text: str) -> str:
    idx = text.find(_BACKLOG_MARKER)
    return text[:idx] if idx != -1 else text


_ITEM = re.compile(r"^\d+\.\s+\*\*(.+?)\*\*\s+-\s+(.*)$")
_URL = re.compile(r"^\s*-\s+(https?://\S+)")
_LOCAL = re.compile(r"^\s*-\s+local source:\s*(.+?)\s*$")
_WORDS = re.compile(r"^\s*-\s+([\d,]+)\s+words?\s*->")
_POSTED = re.compile(r"^\s*-\s+posted:\s*(\d+)\s*$")
_THEME = re.compile(r"^\s*-\s+theme:\s*([a-z_]+)\s*$")


def load(path: Path | str = QUEUE) -> dict[int, list[dict]]:
    """Parse the queue into ``{episode_number: [item, ...]}``."""
    text = Path(path).read_text(encoding="utf-8")
    episodes: dict[int, list[dict]] = {}
    for block in re.split(r"\n##\s+EP", "\n" + _main_text(text))[1:]:
        lines = block.split("\n")
        try:
            number = int(re.match(r"(\d+)", lines[0].strip()).group(1))
        except Exception:
            continue
        items: list[dict] = []
        current: dict | None = None
        for line in lines:
            m = _ITEM.match(line.strip())
            if m:
                current = {"author": m.group(1).strip(), "title": m.group(2).strip(),
                           "url": "", "local": "", "words": 0, "posted": 0}
                items.append(current)
                continue
            if current is None:
                continue
            for rx, key in ((_URL, "url"), (_LOCAL, "local")):
                m = rx.match(line)
                if m:
                    current[key] = m.group(1).strip()
                    break
            else:
                m = _WORDS.match(line)
                if m:
                    current["words"] = int(m.group(1).replace(",", ""))
                    continue
                m = _POSTED.match(line)
                if m:
                    current["posted"] = int(m.group(1))
                    continue
                m = _THEME.match(line)
                if m:
                    current["video_type"] = m.group(1)
                    # A CreepyPasta Fandom Wiki item is recognised on
                    # reload by its theme, because the canonical queue
                    # text does not carry a `source` field. Stamp it
                    # here so the proof/content gates keep exempting
                    # it from the Reddit author-link + LLM story gates
                    # across every repack (Joe, 2026-10-15).
                    if current["video_type"] == "creepypasta_fandom_wiki":
                        current["source"] = "creepypasta_fandom_wiki"
        episodes[number] = items
    return episodes


def episode(number: int) -> list[dict]:
    return load().get(int(number), [])


def urls(number: int) -> list[str]:
    return [i["url"] for i in episode(number) if i.get("url")]


def local_source(number: int) -> dict | None:
    """Return the first local-source item for an episode, if it has one."""
    for item in episode(number):
        if item.get("local"):
            return item
    return None


def episode_type(number: int, path: Path | str = QUEUE) -> str:
    """Return the explicit content mode from an episode header.

    Old queue entries without a marker are regular submitted Reddit stories;
    confessions are a distinct scraped-source format and must use compassionate
    packaging in run_episode.py.
    """
    text = Path(path).read_text(encoding="utf-8")
    for block in re.split(r"\n##\s+EP", "\n" + _main_text(text))[1:]:
        lines = block.split("\n")
        try:
            ep = int(re.match(r"(\d+)", lines[0].strip()).group(1))
        except Exception:
            continue
        if ep != int(number):
            continue
        header = lines[0]
        m = re.search(r"\bkind=(reddit_stories_submitted|confessions_scraped)\b", header, re.I)
        if m:
            return m.group(1).lower()
        label = header.lower()
        return "confessions_scraped" if "confessions" in label else "reddit_stories_submitted"
    raise KeyError(f"EP{number} is not in {path}")


def episode_theme(number: int, path: Path | str = QUEUE) -> str:
    """Return the episode's story THEME (its `kind=` value) or "" when it has none.

    Each story theme is its own episode type - creepypasta, released_files,
    journal_entry, internet_log, urban_legend (Joe, 2026-10-09). `episode_type()`
    stays canonical (`reddit_stories_submitted` / `confessions_scraped`) so every
    existing pipeline caller keeps working; this reads the finer distinction.
    """
    text = Path(path).read_text(encoding="utf-8")
    for block in re.split(r"\n##\s+EP", "\n" + _main_text(text))[1:]:
        lines = block.split("\n")
        try:
            ep = int(re.match(r"(\d+)", lines[0].strip()).group(1))
        except Exception:
            continue
        if ep != int(number):
            continue
        m = re.search(r"\bkind=([a-z_]+)\b", lines[0], re.I)
        kind = (m.group(1).lower() if m else "")
        return "" if kind in ("confessions_scraped", "reddit_stories_submitted") else kind
    raise KeyError(f"EP{number} is not in {path}")


def episodes_available() -> list[int]:
    return sorted(load())


def main() -> int:
    ap = argparse.ArgumentParser(description="Deleted Reddit Stories episode queue reader")
    ap.add_argument("--episode", type=int)
    ap.add_argument("--range", nargs=2, type=int, metavar=("FROM", "TO"))
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    data = load()
    if args.list:
        for n in sorted(data):
            items = data[n]
            words = sum(i.get("words", 0) for i in items)
            mode = "local" if any(i.get("local") for i in items) else "linked-real"
            print(f"EP{n:03d}  {len(items):>3} stories  {words:>6} words  {mode}")
        return 0

    if args.range:
        numbers = list(range(args.range[0], args.range[1] + 1))
    elif args.episode:
        numbers = [args.episode]
    else:
        ap.print_help()
        return 1

    payload = {n: data.get(n, []) for n in numbers}
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0
    for n in numbers:
        for item in payload[n]:
            print(item.get("url") or item.get("local") or "")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
