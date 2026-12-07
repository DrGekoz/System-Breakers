"""HARD episode build-state registry (Joe, 2026-10-11).

CRITICAL RULE: the VERY FIRST thing any agent or lane does when it starts
working on an episode is stamp that episode `building` here. The state
transitions are:

    queued    -> in the Episode Queue.txt, nothing has touched it
    building  -> an agent/lane has started work (prep, gpu, upload, or by
                 hand). Stamped BEFORE the first command runs.
    published -> the episode is on YouTube (upload receipt exists) and its
                 Discord announcement settled. Terminal state.

`queue_admin.py repack` FAILS CLOSED: an episode that is `building` or
`published` is never re-packed. This is what keeps a half-built episode
from being silently rewritten underneath the process that is building it
(the ep26/27/28 Family-in-the-Trees split is what this prevents).

State lives in `cache/episode_build_state.json`:
    {"episodes": {"026": {"state": "published", "since": 1791...}},
     "updated": "..."}

Every reader treats a MISSING entry as `queued` - that is the only safe
default, because a missing file must not hide an in-flight build.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
STATE = ROOT / "cache" / "episode_build_state.json"

BUILDING = "building"
PUBLISHED = "published"
QUEUED = "queued"

_VALID = {QUEUED, BUILDING, PUBLISHED}


def _load() -> dict:
    if not STATE.exists():
        return {"episodes": {}, "updated": ""}
    try:
        data = json.loads(STATE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"episodes": {}, "updated": ""}
    if not isinstance(data, dict) or not isinstance(data.get("episodes"), dict):
        return {"episodes": {}, "updated": ""}
    return data


def _save(data: dict) -> None:
    data["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    tmp = STATE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(STATE)


def _key(number: int) -> str:
    return f"{int(number):03d}"


def state(number: int) -> str:
    """The build state of an episode; `queued` when never stamped."""
    data = _load()
    entry = data["episodes"].get(_key(number))
    if not isinstance(entry, dict):
        return QUEUED
    value = str(entry.get("state", QUEUED))
    return value if value in _VALID else QUEUED


def stamp_building(number: int, who: str = "unknown") -> None:
    """CRITICAL: stamp `building` BEFORE any work on the episode starts."""
    data = _load()
    key = _key(number)
    prior = data["episodes"].get(key, {}).get("state", QUEUED)
    if prior == PUBLISHED:
        raise RuntimeError(
            f"EP{number} is already PUBLISHED - refusing to stamp it building")
    data["episodes"][key] = {"state": BUILDING,
                             "since": int(time.time()), "who": str(who)}
    _save(data)


def stamp_published(number: int, who: str = "queue") -> None:
    """Stamp `published` once the upload receipt AND announcement settled."""
    data = _load()
    key = _key(number)
    entry = data["episodes"].get(key, {})
    entry["state"] = PUBLISHED
    entry["published_utc"] = int(time.time())
    entry["who"] = str(who)
    data["episodes"][key] = entry
    _save(data)


def mark_reset(number: int) -> None:
    """Return an episode to `queued` (only for episodes never built)."""
    data = _load()
    data["episodes"].pop(_key(number), None)
    _save(data)


def all_states() -> dict[int, str]:
    """Every stamped episode -> state (unstamped episodes are absent)."""
    data = _load()
    out: dict[int, str] = {}
    for key, entry in data["episodes"].items():
        if isinstance(entry, dict):
            value = str(entry.get("state", ""))
            if value in _VALID:
                try:
                    out[int(key)] = value
                except ValueError:
                    continue
    return out


def repack_allowed(numbers: list[int]) -> list[int]:
    """Filter a list of episode numbers down to those safe to re-pack.

    Only `queued` episodes may be re-packed. `building` and `published`
    episodes are excluded - a repack that rewrites a building episode is
    exactly the failure mode this registry exists to prevent.
    """
    return [n for n in numbers if state(n) == QUEUED]


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser(description="episode build-state registry")
    ap.add_argument("--stamp-building", type=int, metavar="EP",
                    help="stamp an episode building (FIRST thing on start)")
    ap.add_argument("--stamp-published", type=int, metavar="EP",
                    help="stamp an episode published (upload + announce settled)")
    ap.add_argument("--who", default="unknown", help="agent/lane name for the stamp")
    ap.add_argument("--state", type=int, metavar="EP",
                    help="print the state of one episode")
    ap.add_argument("--set", choices=["building", "published", "queued"],
                    metavar="STATE",
                    help="set an episode's state directly (with --episode)")
    ap.add_argument("--episode", type=int, metavar="EP",
                    help="episode to set with --set")
    ap.add_argument("--list", action="store_true", help="list all stamped episodes")
    args = ap.parse_args()
    if args.set and args.episode:
        if args.set == "building":
            stamp_building(args.episode, args.who)
        elif args.set == "published":
            stamp_published(args.episode, args.who)
        else:
            mark_reset(args.episode)
        print(f"EP{args.episode} -> {args.set} (who={args.who})")
    elif args.stamp_building:
        stamp_building(args.stamp_building, args.who)
        print(f"EP{args.stamp_building} -> building (who={args.who})")
    elif args.stamp_published:
        stamp_published(args.stamp_published, args.who)
        print(f"EP{args.stamp_published} -> published (who={args.who})")
    elif args.state:
        print(state(args.state))
    elif args.list:
        for n in sorted(all_states()):
            print(f"EP{n:03d}  {all_states()[n]}")
    else:
        ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
