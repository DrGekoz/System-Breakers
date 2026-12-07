"""Stamp every queue item with its Reddit post date (`- posted: <epoch>`).

Used to order a series whose parts carry no part numbers (Joe, 2026-10-09).
Items added by the sweep already carry `posted`; this backfills the rest.
Local sources have no post, so they are left unstamped.

    python python/stamp_queue_dates.py --dry-run
    python python/stamp_queue_dates.py --apply
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent))

import episode_queue  # noqa: E402
import queue_admin as QA  # noqa: E402

_ID = re.compile(r"/comments/([^/]+)")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    args = ap.parse_args()

    data = episode_queue.load()
    ids = sorted({m.group(1) for items in data.values() for i in items
                  for m in [_ID.search(i.get("url") or "")] if m})
    print(f"resolving {len(ids)} post(s)...")
    posts = QA._fetch_posts(ids)
    print(f"archive returned {len(posts)}")

    missing = 0
    for items in data.values():
        for it in items:
            if not it.get("url"):
                continue
            m = _ID.search(it["url"])
            row = posts.get(m.group(1)) if m else None
            if row and row.get("created_utc"):
                it["posted"] = int(row["created_utc"])
            elif not it.get("posted"):
                missing += 1

    stamped = sum(1 for items in data.values() for i in items if i.get("posted"))
    total = sum(len(v) for v in data.values())
    print(f"stamped {stamped}/{total} item(s); {missing} unresolved")
    if not args.apply:
        print("(dry run - nothing written)")
        return 0

    preamble, _blocks = QA.read_queue()
    blocks = [QA.render_block(QA.header(n, _label(n), data[n]), data[n])
              for n in sorted(data)]
    path = QA.write_queue(preamble, blocks, "stamp_dates")
    print(f"wrote {path}")
    return 0


def _label(n: int) -> str:
    """Reuse the episode's existing label when it has one."""
    try:
        return f"kind={episode_queue.episode_type(n)}; date-stamped"
    except Exception:
        return f"kind={episode_queue.episode_type(n)}"


if __name__ == "__main__":
    raise SystemExit(main())
