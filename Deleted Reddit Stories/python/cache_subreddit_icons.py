"""Download and cache subreddit icons, using the user-approved placeholder on a miss.

Prefer verified subreddit artwork from Arctic Shift. If no authentic icon can be
retrieved, use the explicit user-provided fallback-placeholder.png; never substitute
Reddit's generic avatar or silently leave the header blank.

Arctic Shift is the only automatic source for authentic artwork. `cache/reddit_subreddit_icons/` is the cache every consumer reads; when no authentic icon can be found, the explicitly configured `fallback-placeholder.png` is returned and labeled as a user-provided fallback:
  * `master_episode_pipeline.fetch_subreddit_icon()` delegates HERE.
  * `generate_reddit_cards.py` draws the resolved icon into the story card header and fails loudly if the resolved image is missing.
  * `prepare_episode_story_json.py` records the resolved path in `story_NN.json`.

Why the original download failed silently:
  * `icon_img` is empty for some communities while `community_icon` is set.
  * `community_icon` URLs come back HTML-escaped (`&amp;`), so curl fetches a
    404 and the exception was swallowed by `except Exception: pass`.
  * A few communities (r/dreading, r/horrorstories) return no icon from Arctic
    Shift at all. Those are only reachable by an explicit one-off:
    `--url <sub>=<icon url>` (or, for an ops emergency, `--allow-reddit-about`,
    which is NON-PRODUCTION - it hits reddit.com directly and is Cloudflare-blocked
    more often than not).

Usage:
  python cache_subreddit_icons.py                      # every subreddit the project needs
  python cache_subreddit_icons.py horrorstories creepypasta
  python cache_subreddit_icons.py --force              # re-download everything
  python cache_subreddit_icons.py --check              # audit only, non-zero on gaps
  python cache_subreddit_icons.py --url dreading=https://.../icon.png
"""
from __future__ import annotations

import argparse
import html
import json
import re
import subprocess
import time
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "cache" / "reddit_subreddit_icons"
FALLBACK = CACHE / "fallback-placeholder.png"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) DeletedRedditStories/1.0"


def _safe(sub: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(sub).lower())


def is_icon(path: Path) -> bool:
    """A cache entry only counts if it is a real, readable image."""
    try:
        if not path.exists() or path.stat().st_size < 1000:
            return False
        from PIL import Image
        with Image.open(path) as im:
            im.verify()
        return True
    except Exception:
        return False


def _curl(url: str, timeout: int = 40) -> bytes:
    return subprocess.check_output(
        ["curl", "-sS", "--fail", "-L", "--max-time", str(timeout), "-A", UA, url]
    )


def _icon_bytes(url: str, timeout: int = 40) -> bytes:
    """Download an image; use requests only if native curl hits a proxy/WAF error."""
    try:
        return _curl(url, timeout=timeout)
    except Exception as curl_error:
        try:
            import requests
            response = requests.get(url, headers={"User-Agent": UA}, timeout=timeout)
            response.raise_for_status()
            return response.content
        except Exception as request_error:
            raise RuntimeError(
                f"curl and HTTP-client fetch both failed: {curl_error}; {request_error}") from request_error


def _pick(row: dict) -> str | None:
    cands = _pick_all(row)
    return cands[0] if cands else None


def _pick_all(row: dict) -> list[str]:
    """Every icon URL the row offers, best first.

    `community_icon` is preferred but its SIGNED redditmedia URL rotates: a row
    snapshotted months ago can carry a URL that now 404s. Returning every candidate
    lets `fetch()` fall through to a live one instead of failing the whole subreddit.
    """
    out: list[str] = []
    for key in ("community_icon", "icon_img", "banner_img"):
        val = row.get(key)
        if val:
            url = html.unescape(str(val))
            if url not in out:
                out.append(url)
    return out


def _t5_for(sub: str) -> str | None:
    """The subreddit's t5 id, read from the episode payloads this project archived.

    The archive's subreddit SEARCH index misses some communities entirely (r/DreadNet,
    r/TheThorneRepository, r/GNF_Horror return no rows) while the ids endpoint has them,
    and every archived post payload carries `subreddit_id`.
    """
    for f in sorted((ROOT / "episodes").glob("episode_*/reddit_raw/source_*.json")):
        try:
            payload = json.loads(f.read_text(encoding="utf-8"))
            post = payload[0]["data"]["children"][0]["data"]
        except Exception:
            continue
        if str(post.get("subreddit", "")).lower() == str(sub).lower():
            t5 = post.get("subreddit_id")
            if t5:
                return str(t5)
    return None


def _get_json(url: str, tries: int = 4) -> dict:
    """The archive throttles with HTTP 422 'Timeout. Maybe slow down a bit'."""
    for attempt in range(tries):
        try:
            return json.loads(_curl(url))
        except Exception:
            if attempt == tries - 1:
                raise
            time.sleep(2.0 * (attempt + 1))
    return {}


def _arctic_row(sub: str) -> dict | None:
    """The canonical scraper's row for a subreddit: by name search, then by t5 id."""
    rows: list[dict] = []
    names = [str(sub)]
    stripped = re.sub(r"^(r|u)[/_]", "", str(sub))
    if stripped != str(sub):
        names.append(stripped)
    for name in names:
        q = urllib.parse.quote(str(name), safe="")
        try:
            rows = _get_json("https://arctic-shift.photon-reddit.com/api/subreddits/search"
                             f"?subreddit={q}&limit=100").get("data", []) or []
        except Exception:
            rows = []
        if rows:
            break
        time.sleep(0.8)
    if not rows:
        t5 = _t5_for(sub)
        if not t5:
            return None
        try:
            rows = _get_json(f"https://arctic-shift.photon-reddit.com/api/subreddits/ids"
                             f"?ids={t5}").get("data", []) or []
        except Exception:
            rows = []
    if not rows:
        return None
    return next((x for x in rows
                 if str(x.get("display_name", "")).lower() == str(sub).lower()),
                rows[0])


def _from_arctic(sub: str) -> str | None:
    """The canonical source: Arctic Shift subreddit metadata."""
    cands = _arctic_candidates(sub)
    return cands[0] if cands else None


def _arctic_candidates(sub: str) -> list[str]:
    row = _arctic_row(sub)
    return _pick_all(row or {})


def _from_about(sub: str) -> str | None:
    """Legacy reddit.com endpoint. NOT the canonical scraper.

    Kept only for an explicit, ops-only `--allow-reddit-about` run when Arctic Shift has
    nothing for a community and the icon must be recovered by hand. It hits reddit.com
    directly, which is Cloudflare-blocked for scripted clients most of the time, so it
    must never be part of a production path.
    """
    low = sub.lower()
    is_user = low.startswith("u_") or low.startswith("u/")
    name = sub[2:] if low.startswith("u_") else (sub[3:] if low.startswith("u/") else sub)
    kind = "user" if is_user else "r"
    for host in ("https://www.reddit.com", "https://old.reddit.com"):
        url = f"{host}/{kind}/{urllib.parse.quote(name)}/about.json"
        try:
            raw = _curl(url, timeout=30)
            data = json.loads(raw).get("data", {}) or {}
            picked = _pick(data)
            if picked:
                return picked
            sub_icon = ((data.get("subreddit") or {}) or {}).get("community_icon")
            if sub_icon:
                return html.unescape(str(sub_icon))
        except Exception:
            continue
    return None


def resolve_icon_url(sub: str, overrides: dict[str, str] | None = None,
                     allow_about: bool = False) -> tuple[str | None, str]:
    """Resolve one subreddit's icon URL. Arctic Shift only, unless asked otherwise."""
    if overrides:
        for key, val in overrides.items():
            if key.lower() == str(sub).lower():
                return val, "override"
    sources = [("arctic-shift", _from_arctic)]
    if allow_about:
        sources.append(("reddit-about(non-production)", _from_about))
    for name, fn in sources:
        try:
            url = fn(sub)
            if url:
                return url, name
        except Exception:
            continue
    return None, "none"


def _fallback(sub: str, reason: str) -> tuple[Path, str]:
    """Return the explicit user-provided placeholder, never Reddit's default avatar."""
    if not is_icon(FALLBACK):
        raise RuntimeError(
            f"{sub}: no authentic icon available and configured fallback is missing or invalid: {FALLBACK} ({reason})")
    return FALLBACK, f"fallback:user-placeholder({reason})"


def fetch(sub: str, force: bool = False, overrides: dict[str, str] | None = None,
          allow_about: bool = False) -> tuple[Path, str]:
    """Prefer authentic cached/downloaded art; use the configured placeholder on a miss."""
    out = CACHE / f"{_safe(sub)}.png"
    had_cached = is_icon(out)
    if had_cached and not force:
        return out, "cached"
    if out.exists() and not had_cached:
        out.unlink()

    cands: list[tuple[str, str]] = []
    override_url = None
    if overrides:
        override_url = next((val for key, val in overrides.items()
                             if key.lower() == str(sub).lower()), None)
    if override_url:
        # An explicit operator override is specifically for canonical-source
        # outages; do not make it wait on the failed scraper first.
        cands.append((override_url, "override"))
    else:
        try:
            for url in _arctic_candidates(sub):
                cands.append((url, "arctic-shift"))
                if "?" in url:
                    cands.append((url.split("?", 1)[0], "arctic-shift(unsigned)"))
        except Exception as exc:
            last: Exception | None = exc
        else:
            last = None
    if allow_about and not override_url:
        try:
            url = _from_about(sub)
            if url:
                cands.append((url, "reddit-about(non-production)"))
        except Exception as exc:
            last = exc

    if not cands:
        if had_cached:
            return out, "cached-stale(no-refresh-source)"
        return _fallback(sub, "no-icon-url")

    last = None
    for url, source in cands:
        tmp = out.with_suffix(".tmp.png")
        normalized = out.with_suffix(".normalized.tmp.png")
        try:
            tmp.write_bytes(_icon_bytes(url))
            from PIL import Image
            with Image.open(tmp) as im:
                im.convert("RGBA").save(normalized, "PNG")
            if not is_icon(normalized):
                raise RuntimeError(f"downloaded candidate is not a valid image: {url}")
            normalized.replace(out)
        except Exception as exc:
            last = exc
            tmp.unlink(missing_ok=True)
            normalized.unlink(missing_ok=True)
            continue
        finally:
            tmp.unlink(missing_ok=True)
            normalized.unlink(missing_ok=True)
        if is_icon(out):
            meta = {
                "subreddit": str(sub),
                "source": source,
                "source_url": url,
                "retrieved_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            }
            out.with_suffix(".source.json").write_text(
                json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            return out, f"downloaded:{source}"
        last = RuntimeError(f"normalized candidate is not a valid image: {url}")

    if had_cached and is_icon(out):
        return out, f"cached-stale(refresh-failed:{last})"
    reason = "download-failed" if last else "no-valid-icon"
    return _fallback(sub, reason)


def ensure(sub: str) -> Path:
    """Return a valid cached icon or the explicitly configured placeholder."""
    path, _how = fetch(sub)
    return path


def project_subreddits() -> list[str]:
    """Every subreddit the project needs: produced episodes, the QUEUE, and the extras.

    The queue matters: an icon has to be cached from the scraper BEFORE a new episode
    renders its first card, and a queued episode has no story_*.json yet.
    """
    subs: set[str] = set()
    for sj in sorted((ROOT / "episodes").glob("episode_*/story_*.json")):
        if "_comments" in sj.name:
            continue
        try:
            d = json.loads(sj.read_text(encoding="utf-8"))
        except Exception:
            continue
        sub = d.get("subreddit")
        if sub:
            subs.add(str(sub))
    # the queue: /r/<sub>/comments/... in every queued source URL
    queue = ROOT / "cache" / "Episode Queue.txt"
    if queue.exists():
        for m in re.finditer(r"/r/([A-Za-z0-9_]+)/comments/",
                             queue.read_text(encoding="utf-8")):
            subs.add(m.group(1))
    extra = ROOT / "docs" / "EXTRA_SUBREDDITS.txt"
    if extra.exists():
        for line in extra.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                subs.add(line)
    return sorted(subs)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("subreddits", nargs="*")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--check", action="store_true", help="audit only; exit 1 if any icon is missing")
    ap.add_argument("--url", action="append", default=[], metavar="SUB=URL",
                    help="explicit icon URL for a subreddit the scraper has nothing for")
    ap.add_argument("--allow-reddit-about", action="store_true",
                    help="NON-PRODUCTION: also try reddit.com/about.json. Not used by the pipeline.")
    args = ap.parse_args()

    overrides: dict[str, str] = {}
    for spec in args.url:
        if "=" not in spec:
            print(f"[FAIL] --url wants SUB=URL, got {spec!r}")
            return 2
        key, val = spec.split("=", 1)
        overrides[key.strip()] = val.strip()

    CACHE.mkdir(parents=True, exist_ok=True)
    subs = args.subreddits or project_subreddits()
    if not subs:
        print("no subreddits to process")
        return 0

    failures: list[str] = []
    for sub in subs:
        if args.check:
            cached = CACHE / f"{_safe(sub)}.png"
            if is_icon(cached):
                print(f"OK      {sub} ({cached.name})")
            elif is_icon(FALLBACK):
                print(f"FALLBACK {sub} ({FALLBACK.name})")
            else:
                print(f"MISS    {sub} (no cached icon or valid fallback)")
                failures.append(sub)
            continue
        try:
            path, how = fetch(sub, force=args.force, overrides=overrides,
                              allow_about=args.allow_reddit_about)
            print(f"{sub:34} {how:22} {path}")
        except Exception as exc:
            print(f"{sub:34} FAILED                 {exc}")
            failures.append(sub)

    print(f"\n{len(subs) - len(failures)}/{len(subs)} icons present in {CACHE}")
    if failures:
        print("MISSING: " + ", ".join(failures))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
