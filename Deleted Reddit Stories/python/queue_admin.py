#!/usr/bin/env python
"""One admin tool for the Deleted Reddit Stories episode queue.

`cache/Episode Queue.txt` is the ONLY episode queue. Everything else - the published
log, the queue status file, the launchers, the scheduled task, the watchdog - is either
derived from it or must not carry an episode list of its own.

Commands
--------
    python python/queue_admin.py status            # audit every queue representation
    python python/queue_admin.py sync              # dry run: regenerate derived files
    python python/queue_admin.py sync --apply
    python python/queue_admin.py purge-published   # dry run: drop published episodes
    python python/queue_admin.py purge-published --apply
    python python/queue_admin.py add-episode --number 25 --label "..." --source <id>
                                                   # append one episode block

What "published" means here
---------------------------
An episode is published once it has a YouTube upload receipt:

  * `episodes/episode_NNN/youtube_upload_result.json` carries a `video_id`

`episodes/episode_NNN/discord_announcement_result.json` records whether the Discord
announcement also landed (per-channel receipts with `ok: true`), which the published log
reports but does not gate on - the early episodes predate the announce step.

Nothing infers publication from memory, from the queue, or from a plan file.

CRLF: the queue is a CRLF file. `Path.read_text()` applies universal-newline
translation, so the newline test runs on BYTES and the output is encoded to CRLF
explicitly - otherwise the file silently ends up mixed and every later diff is noise.
"""
from __future__ import annotations

import argparse
import datetime
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUEUE = ROOT / "cache" / "Episode Queue.txt"
PUBLISHED_LOG = ROOT / "docs" / "published_episodes.md"
STATUS_FILE = ROOT / "logs" / "queue_status.json"
EPISODES = ROOT / "episodes"
NAR_MIN, OVERHEAD_S, PER_STORY_S = 0.4, 147, 28

sys.path.insert(0, str(Path(__file__).resolve().parent))
import episode_queue  # noqa: E402
import queue_order as QO  # noqa: E402
from queue_order import order_episode_parts  # noqa: E402


# --------------------------------------------------------------------------- confessions re-check


def _arctic_post_ids(post_ids: list[str]) -> set[str]:
    """Return the subset of Reddit post IDs that still exist on
    Arctic Shift. A deleted r/confessions post returns an empty
    ``data`` list, a live one returns exactly one record. Batched
    so a repack never fires one HTTP call per confession."""
    if not post_ids:
        return set()
    import urllib.request  # noqa: PLC0415
    live: set[str] = set()
    removed_ids: set[str] = set()
    for offset in range(0, len(post_ids), 20):
        ids = post_ids[offset:offset + 20]
        q = ",".join(ids)
        url = "https://arctic-shift.photon-reddit.com/api/posts/ids?ids=" + q
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=45) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
        if not isinstance(payload, dict):
            raise RuntimeError("unexpected Arctic Shift response shape")
        rows = payload.get("data")
        if not isinstance(rows, list):
            raise RuntimeError("Arctic Shift response omitted data list")
        returned = {str(r.get("id", "")).lower(): r for r in rows if isinstance(r, dict)}
        missing = set(ids) - set(returned)
        # Verify each missing ID directly before treating it as unavailable/deleted.
        for pid in missing:
            direct_url = "https://arctic-shift.photon-reddit.com/api/posts/ids?ids=" + pid
            direct = urllib.request.Request(direct_url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(direct, timeout=30) as resp:
                check = json.loads(resp.read().decode("utf-8", "replace"))
            direct_rows = check.get("data", []) if isinstance(check, dict) else []
            rec = next((x for x in direct_rows if str(x.get("id", "")).lower() == pid), None)
            if rec:
                meta=rec.get("_meta") or {}
                if meta.get("removal_type") in {"deleted", "removed"} or meta.get("was_deleted_later") is True:
                    removed_ids.add(pid)
                else:
                    live.add(pid)
            else:
                raise RuntimeError(f"Arctic Shift cannot verify missing Reddit ID {pid}; refusing removal")
        for pid, rec in returned.items():
            meta = rec.get("_meta") or {}
            if meta.get("removal_type") in {"deleted", "removed"} or meta.get("was_deleted_later") is True:
                removed_ids.add(pid)
            else:
                live.add(pid)
    return live, removed_ids


def recheck_confessions(items: list[dict]) -> tuple[list[dict], list[dict]]:
    """Re-validate every queued r/confessions post against Arctic
    Shift (Joe, 2026-10-15): a post deleted after it was scraped
    must be removed from the queue before repacking. Returns
    ``(kept, removed)``. Only items whose URL points at
    r/confessions are re-checked; anything else is kept verbatim."""
    if not items:
        return list(items), []
    checked: list[tuple[dict, str]] = []
    for it in items:
        m = re.search(r"/comments/([a-z0-9]+)", str(it.get("url") or ""), re.I)
        if not m:
            continue
        # Confession episodes may include sibling first-person confession subs.
        # Validate every Reddit post URL, not only r/confessions.
        sub = re.search(r"reddit\.com/r/([^/]+)/", str(it.get("url") or ""), re.I)
        if not sub:
            continue
        checked.append((it, m.group(1).lower()))
    if not checked:
        return list(items), []
    ids = [sid for _, sid in checked]
    live, explicitly_removed = _arctic_post_ids(ids)
    kept: list[dict] = []
    removed: list[dict] = []
    unverified: list[dict] = []
    for it, sid in checked:
        if sid in explicitly_removed:
            removed.append(it)
        elif sid in live:
            kept.append(it)
        else:
            unverified.append(it)
    if unverified:
        raise RuntimeError(f"{len(unverified)} confession source(s) could not be verified; refusing repack")
    return kept, removed


def _rescan_confessions(max_per_run: int = 30) -> list[dict]:
    """Rescan r/confessions for fresh, valid, non-deleted posts to
    replace any that were just removed. Reuses the confession
    discovery module's own gates (min words, disturbing-content
    keyword hits, minor-safety filter, de-dup) so replacements are
    exactly the kind of post the queue already accepts."""
    try:
        import discover_confessions as DC  # noqa: PLC0415
    except Exception as exc:  # noqa: BLE001
        print(f"[repack] confessions rescan unavailable ({exc}); "
            f"no replacement posts")
        return []
    try:
        DC.main(["--apply", "--max-per-run", str(max_per_run)])
    except SystemExit:
        pass
    except Exception as exc:  # noqa: BLE001
        print(f"[repack] confessions rescan failed ({exc}); "
            f"no replacement posts")
        return []
    # The discovery run writes its accepted posts into the
    # confessions episode-queue cache; load them back as items.
    q_path = ROOT / "cache" / "confessions_episode_queue.json"
    try:
        qdata = json.loads(q_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    new_items: list[dict] = []
    for ep in qdata.get("episodes", []):
        if ep.get("status") == "exported":
            continue
        for story in ep.get("stories", []):
            new_items.append({
                "author": str(story.get("author") or ""),
                "title": str(story.get("title") or ""),
                "url": str(story.get("url") or ""),
                "words": int(story.get("word_count") or 0),
                "local": True,
                "posted": story.get("created_utc"),
                "video_type": "confessions_scraped",
                "source": "confessions_scraped",
            })
    return new_items


# --------------------------------------------------------------------------- receipts


def receipts() -> dict[int, dict]:
    """Per-episode publication receipts, read from disk. No inference."""
    out: dict[int, dict] = {}
    if not EPISODES.exists():
        return out
    for d in sorted(EPISODES.glob("episode_*")):
        m = re.fullmatch(r"episode_(\d+)", d.name)
        if not m:
            continue
        ep = int(m.group(1))
        up, an = d / "youtube_upload_result.json", d / "discord_announcement_result.json"
        if not up.exists():
            continue
        try:
            upload = json.loads(up.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        video_id = (upload or {}).get("video_id") or ""
        if not video_id:
            continue
        announce: dict = {}
        if an.exists():
            try:
                announce = json.loads(an.read_text(encoding="utf-8")) or {}
            except (OSError, ValueError):
                announce = {}
        channels = announce.get("receipts") or []
        title = (upload or {}).get("title") or ""
        if not title:
            meta = d / "description_meta.json"
            if meta.exists():
                try:
                    title = (json.loads(meta.read_text(encoding="utf-8")) or {}).get("title", "")
                except (OSError, ValueError):
                    title = ""
        out[ep] = {
            "episode": ep,
            "folder": d.name,
            "video_id": video_id,
            "title": title,
            "privacy": (upload or {}).get("privacy"),
            "thumbnail": bool((upload or {}).get("thumbnail_set")),
            "announced": bool(channels) and all(c.get("ok") for c in channels),
            "channels": [c.get("channel_id") for c in channels],
        }
    return out


def is_published(ep: int, recs: dict[int, dict]) -> bool:
    """A YouTube upload receipt is what makes an episode published.

    An episode LEAVES the queue on upload; it carries both receipts before it ever
    gets there, so `announced` stays a recorded fact for the log rather than a gate.
    """
    r = recs.get(ep)
    return bool(r and r["video_id"])


# ---------------------------------------------------------------------- queue file IO


BACKLOG_MARKER = "## BACKLOG"


def _split_backlog(text: str) -> tuple[str, str]:
    """Split the queue text into (main, backlog).

    Everything from the first `## BACKLOG` line to EOF is the deferred backlog.
    Backlog blocks never match `^## EP<n>` so `episode_queue.load()` and every
    `kind=` reader ignore them automatically: those stories are NOT in the main
    queue until a Confessions partner lets them be packed (Joe, 2026-10-09).
    """
    idx = text.find("\n" + BACKLOG_MARKER)
    if idx == -1:
        return text, ""
    return text[:idx], text[idx + 1:]


def render_backlog(deferred: dict) -> str:
    """Render the deferred Stories/Confessions batches as the queue's backlog section."""
    def _as_groups(v):
        v = list(v or [])
        if not v:
            return []
        return [v] if isinstance(v[0], dict) else [list(g) for g in v]

    groups = _as_groups(deferred.get("reddit_stories_submitted"))
    conf = _as_groups(deferred.get("confessions_scraped"))
    if not groups and not conf:
        return ""
    out = [BACKLOG_MARKER,
           "Submitted stories that ARE accepted but are NOT in the main queue yet: each",
           "needs a Confessions episode as its alternation partner. `repack` re-reads this",
           "section every run and promotes entries into the numbered queue as soon as a",
           "partner exists. GENERATED by `python python/queue_admin.py repack` - do not",
           "hand-edit.", ""]
    if groups:
        out.append(f"### BACKLOG stories - {len(groups)} episode batch(es) awaiting a Confessions partner")
        out.append("")
        for n, g in enumerate(groups, 1):
            words = sum(i["words"] for i in g)
            out.append(f"#### BACKLOG S{n} - {len(g)} stories | narration {mmss(words * NAR_MIN)} | est. total {mmss(words * NAR_MIN + OVERHEAD_S + PER_STORY_S * len(g))}")
            out.append(render_block("#### BACKLOG S%d" % n, g).split("\n", 1)[1].rstrip("\n"))
            out.append("")
    if conf:
        out.append(f"### BACKLOG confessions - {len(conf)} episode batch(es) awaiting a Stories partner")
        out.append("")
        for n, g in enumerate(conf, 1):
            words = sum(i["words"] for i in g)
            out.append(f"#### BACKLOG C{n} - {len(g)} stories | narration {mmss(words * NAR_MIN)} | est. total {mmss(words * NAR_MIN + OVERHEAD_S + PER_STORY_S * len(g))}")
            out.append(render_block("#### BACKLOG C%d" % n, g).split("\n", 1)[1].rstrip("\n"))
            out.append("")
    return "\n".join(out).rstrip("\n") + "\n"


def read_backlog() -> str:
    text = QUEUE.read_text(encoding="utf-8").replace("\r\n", "\n")
    return _split_backlog(text)[1]


def load_backlog_items() -> dict:
    """Backlog items as {kind: [item, ...]} so a repack can re-compete them."""
    text = read_backlog()
    if not text:
        return {"reddit_stories_submitted": [], "confessions_scraped": []}
    out = {"reddit_stories_submitted": [], "confessions_scraped": []}
    blocks = re.split(r"(?m)^#### BACKLOG ([SC])(\d+)\b.*$", text)
    for i in range(1, len(blocks), 3):
        tag, _n, body = blocks[i], blocks[i + 1], blocks[i + 2]
        kind = ("reddit_stories_submitted" if tag == "S" else "confessions_scraped")
        items, cur = [], None
        for line in body.split("\n"):
            m = re.match(r"^\d+\.\s+\*\*(.+?)\*\*\s+-\s+(.*)$", line)
            if m:
                cur = {"author": m.group(1), "title": m.group(2), "words": 0}
                items.append(cur)
                continue
            u = re.match(r"^\s*-\s+(https?://\S+)\s*$", line)
            if u and cur is not None:
                cur["url"] = u.group(1)
            w = re.match(r"^\s*-\s+([\d,]+)\s+words?\s*->", line)
            if w and cur is not None:
                cur["words"] = int(w.group(1).replace(",", ""))
            th = re.match(r"^\s*-\s+theme:\s*([a-z_]+)\s*$", line)
            if th and cur is not None:
                cur["video_type"] = th.group(1)
        out[kind].extend(items)
    return out


def read_queue() -> tuple[str, dict[int, dict]]:
    """Return (preamble, {ep: {'header': line, 'items': [...], 'raw': block}}).

    The block for each episode is kept verbatim so a rebuild can be checked against
    the original text instead of trusting the re-serialiser.
    """
    raw = QUEUE.read_bytes()
    text = raw.decode("utf-8")
    if b"\r\n" in raw:
        text = text.replace("\r\n", "\n")
    text, _backlog = _split_backlog(text)
    preamble = re.split(r"(?m)^##\s+EP(\d+)\b.*$", text)[0]
    episodes: dict[int, dict] = {}
    matches = list(re.finditer(r"(?m)^##\s+EP(\d+)\b.*$", text))
    for idx, m in enumerate(matches):
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
        ep = int(m.group(1))
        episodes[ep] = {"header": m.group(0), "body": text[m.end():end]}
    return preamble, episodes


def render_block(header: str, items: list[dict]) -> str:
    """Serialise one episode block in the queue's canonical shape."""
    lines = [header, ""]
    for idx, it in enumerate(items):
        lines.append(f"{idx + 1}. **{it['author']}** - {it['title']}")
        if it.get("url"):
            lines.append(f"   - {it['url']}")
        if it.get("local"):
            lines.append(f"   - local source: {it['local']}")
        lines.append(f"   - {it['words']:,} words -> {mmss(it['words'] * NAR_MIN)}")
        if it.get("video_type"):
            lines.append(f"   - theme: {it['video_type']}")
        if it.get("posted"):
            # Post timestamp. Only used to ORDER a series whose parts carry no
            # number (Joe, 2026-10-09) - never shown to a viewer.
            lines.append(f"   - posted: {int(it['posted'])}")
        lines.append("")
    return "\n".join(lines)


def _audit_serialized_queue(data: bytes) -> None:
    """Gemma 4-check every numbered item before a non-repack queue write."""
    import tempfile
    import story_content_gate as SCG
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(prefix="drs-story-gate-", suffix=".txt",
                                         dir=str(QUEUE.parent), delete=False) as temp:
            temp.write(data)
            temp_path = Path(temp.name)
        items = [item for group in episode_queue.load(temp_path).values()
                 for item in group if item.get("url")]
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)
    bodies: dict = {}
    body_path = ROOT / "cache" / "story_bodies.json"
    if body_path.exists():
        bodies.update(json.loads(body_path.read_text(encoding="utf-8")))
    for path in (ROOT / "cache" / "reddit_bodies_all.json",
                 ROOT / "cache" / "queue_bodies_full.json"):
        if path.exists():
            for key, value in json.loads(path.read_text(encoding="utf-8")).items():
                bodies.setdefault(key.lower(), value)
    ids = {m.group(1).lower() for item in items
           if (m := re.search(r"/comments/([a-z0-9]+)", str(item.get("url") or ""), re.I))}
    missing = [pid for pid in ids if not bodies.get(pid)]
    if missing:
        fetched = _fetch_posts(sorted(missing))
        for pid, post in fetched.items():
            text = str(post.get("selftext") or post.get("body") or "").strip()
            if text:
                bodies[pid.lower()] = text
        if body_path.exists() or bodies:
            tmp = body_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(bodies, ensure_ascii=False), encoding="utf-8")
            tmp.replace(body_path)
    survivors, report = SCG.audit_items(
        items, bodies, ROOT / "cache" / "story_content_audit.json")
    if len(survivors) != len(items) or report["rejected"] or report["duplicates"]:
        raise RuntimeError(
            "Gemma 4 story gate rejected or deduplicated serialized queue; "
            "use `queue_admin.py repack` to curate it before writing")


def write_queue(preamble: str, blocks: list[str], backup_tag: str,
                backlog: str | None = None, *, content_gate_passed: bool = False) -> Path:
    if backlog is None:
        backlog = read_backlog()
    tail = ("\n" + backlog.rstrip("\n") + "\n") if backlog.strip() else "\n"
    body = "\n".join([preamble.rstrip("\n")] + blocks).rstrip("\n") + "\n" + tail
    data = body.replace("\n", "\r\n").encode("utf-8")
    crlf, lf = data.count(b"\r\n"), data.count(b"\n")
    if crlf != lf:
        raise SystemExit(f"[FAIL] rebuilt queue is MIXED: {crlf} CRLF / {lf} LF")
    if not content_gate_passed:
        _audit_serialized_queue(data)
    stamp = datetime.date.today().strftime("%Y%m%d")
    backup = QUEUE.with_name(f"{QUEUE.name}.bak_{backup_tag}_{stamp}")
    backup.write_bytes(QUEUE.read_bytes())
    QUEUE.write_bytes(data)
    return backup


def mmss(seconds: float) -> str:
    s = int(round(seconds))
    return f"{s // 60}m {s % 60:02d}s"


def header(ep: int, label: str, items: list[dict]) -> str:
    if not re.search(r"\bkind=[a-z_]+\b", label, re.I):
        label = f"kind=reddit_stories_submitted; {label}"
    words = sum(i["words"] for i in items)
    narration = words * NAR_MIN
    est = narration + OVERHEAD_S + PER_STORY_S * len(items)
    return (f"## EP{ep} - {len(items)} stories | narration {mmss(narration)} | "
            f"est. total {mmss(est)}  [{label}]")


# ------------------------------------------------------------------------- commands


def cmd_status(args) -> int:
    recs = receipts()
    pub = sorted(e for e in recs if is_published(e, recs))
    preamble, blocks = read_queue()
    queued = sorted(blocks)
    data = episode_queue.load()

    print("QUEUE      ", QUEUE.relative_to(ROOT))
    print("  episodes ", ", ".join(f"EP{e}" for e in queued) or "(none queued)")
    print("  preamble says:", _next_line(preamble))

    print("\nPUBLISHED (has a YouTube upload receipt)")
    for e in pub:
        r = recs[e]
        flag = "" if r["announced"] else "   <- no Discord announce receipt"
        print(f"  EP{e:03d}  {r['video_id']}  announced={r['announced']}  "
              f"thumb={r['thumbnail']}  {(r['title'] or '')[:58]}{flag}")
    unannounced = [e for e in pub if not recs[e]["announced"]]
    if unannounced:
        print("  (unannounced episodes predate the announce step or lost their receipt)")

    print("\nDRIFT")
    drift = False
    overlap = sorted(set(queued) & set(pub))
    if overlap:
        drift = True
        print(f"  [X] queued AND published: {', '.join('EP%d' % e for e in overlap)}")
    # BUILD-STATE display (Joe, 2026-10-11): show every stamped
    # episode's registry state so a mid-build episode is visible
    # in the audit instead of only in the per-episode folder.
    import episode_state as ES
    stamped = ES.all_states()
    if stamped:
        print("\nBUILD STATE (episode_state registry)")
        for e in sorted(stamped):
            print(f"  EP{e:03d}  {stamped[e]}")
    if STATUS_FILE.exists():
        try:
            st = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            st = {}
        stale = sorted(int(k) for k in (st.get("episodes") or {})
                       if int(k) not in data)
        if stale:
            drift = True
            print(f"  [X] {STATUS_FILE.name} tracks episodes not in the queue: "
                  f"{', '.join('EP%d' % e for e in stale)}")
        else:
            print(f"  [OK] {STATUS_FILE.name} matches the queue")
    for f in sorted(QUEUE.parent.glob(QUEUE.name + ".new")):
        drift = True
        print(f"  [X] stale duplicate queue file: {f.name} (delete it)")
    for f in _hardcoded_ranges():
        drift = True
        print(f"  [X] hardcoded episode range/list: {f}")
    if not drift:
        print("  [OK] no drift found")

    if args.json:
        print(json.dumps({"queued": queued, "published": pub,
                          "receipts": {str(k): v for k, v in recs.items()}},
                         indent=1))
    return 0


def _next_line(preamble: str) -> str:
    m = re.search(r"(?m)^Last published episode:.*?next episode is (EP\d+).*$", preamble)
    return m.group(0).strip() if m else "(no 'Last published' line)"


def _hardcoded_ranges() -> list[str]:
    """Launchers/tasks that carry their own episode list or range."""
    hits = []
    pats = re.compile(r"--episodes\s+\S+|--from\s+\d+|--to\s+\d+")
    for p in list(ROOT.glob("*.bat")) + list((ROOT / "tools").glob("*.bat")) \
            + list((ROOT / "tools").glob("*.xml")):
        try:
            txt = p.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if pats.search(txt):
            hits.append(str(p.relative_to(ROOT)))
    return hits


def cmd_sync(args) -> int:
    recs = receipts()
    pub = [recs[e] for e in sorted(recs) if is_published(e, recs)]
    lines = ["# Published Deleted Reddit Stories episodes", "",
             "Generated from per-episode receipts by `python/queue_admin.py sync` - do not",
             "hand-edit. An episode appears here once it has a YouTube upload receipt, at",
             "which point it leaves `cache/Episode Queue.txt`. The Announced column records",
             "the Discord receipts (the early episodes predate the announce step).", "",
             "| Episode | YouTube video ID | Title | Announced |", "|---|---|---|---|"]
    for r in pub:
        lines.append(f"| EP{r['episode']:03d} | [{r['video_id']}](https://youtu.be/"
                     f"{r['video_id']}) | {r['title'] or '(title not recorded)'} | "
                     f"{'yes' if r['announced'] else 'NO'} |")
    later = [r for r in pub if not r["announced"]]
    lines += ["", f"Last updated {datetime.date.today().isoformat()}. "
                  f"{len(pub)} episodes published. Next episode: "
                  f"EP{max([r['episode'] for r in pub], default=0) + 1}."]
    if later:
        lines.append("")
        lines.append("Announce receipt missing or failed for: "
                     + ", ".join(f"EP{r['episode']:03d}" for r in later))
    text = "\n".join(lines) + "\n"

    print(f"published log -> {PUBLISHED_LOG.relative_to(ROOT)} "
          f"({len(pub)} episodes)")
    for r in pub:
        print(f"  EP{r['episode']:03d}  {r['video_id']}  announced={r['announced']}")

    data = episode_queue.load()
    status: dict = {"episodes": {}, "indices": {}, "events": [], "failures": []}
    if STATUS_FILE.exists():
        try:
            status = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    kept = {k: v for k, v in (status.get("episodes") or {}).items() if int(k) in data}
    dropped = sorted(int(k) for k in (status.get("episodes") or {}) if int(k) not in data)
    status["episodes"] = kept

    def _failure_ep(text: str) -> int | None:
        m = re.match(r"ep0*(\d+)", text.strip(), re.I)
        return int(m.group(1)) if m else None

    status["failures"] = [f for f in (status.get("failures") or [])
                          if _failure_ep(f) in data]
    status["events"] = [e for e in (status.get("events") or [])
                        if "ep" not in e.lower()
                        or _failure_ep(e.split("]")[-1].strip()) in data]
    status["updated"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"queue status -> {STATUS_FILE.relative_to(ROOT)}: "
          f"kept {len(kept)} episode records, dropped {dropped or 'none'}")

    if not args.apply:
        print("\nDRY RUN ONLY - pass --apply to write")
        return 0
    PUBLISHED_LOG.parent.mkdir(parents=True, exist_ok=True)
    PUBLISHED_LOG.write_text(text, encoding="utf-8")
    STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATUS_FILE.write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8")
    print("\nAPPLIED")
    return 0


def _update_preamble(preamble: str, last_pub: int, next_ep: int) -> str:
    """Keep the preamble's published/next line in step with the receipts."""
    line = (f"Last published episode: EP{last_pub}. The next episode is EP{next_ep}.")
    if re.search(r"(?m)^Last published episode:.*$", preamble):
        return re.sub(r"(?m)^Last published episode:.*$", line, preamble)
    return preamble.rstrip("\n") + "\n\n" + line + "\n"


def cmd_purge_published(args) -> int:
    recs = receipts()
    pub = {e for e in recs if is_published(e, recs)}
    preamble, blocks = read_queue()
    data = episode_queue.load()
    target = getattr(args, "episode", None)
    if target is not None and target not in pub:
        print(f"[FAIL] EP{target:03d} does not have a YouTube receipt; refusing removal")
        return 2

    keep, drop = [], []
    for ep in sorted(blocks):
        (drop if ep in pub and (target is None or ep == target) else keep).append(ep)

    print(f"queue holds {len(blocks)} episodes: "
          f"{', '.join('EP%d' % e for e in sorted(blocks)) or '(none)'}")
    print(f"published (drop): {', '.join('EP%d' % e for e in drop) or 'none'}")
    print(f"unproduced (keep): {', '.join('EP%d' % e for e in keep) or 'none'}")

    # regression guard: the serialiser must reproduce every ORIGINAL block exactly,
    # so a rebuild can never silently reformat or drop story lines.
    for ep in sorted(blocks):
        items = data.get(ep) or []
        original = (blocks[ep]["header"] + blocks[ep]["body"]).rstrip("\n")
        rebuilt = render_block(blocks[ep]["header"], items).rstrip("\n")
        if original != rebuilt:
            print(f"[FAIL] EP{ep} does not round-trip through the serialiser")
            print("--- original ---\n" + original[:800])
            print("--- rebuilt ---\n" + rebuilt[:800])
            print("ABORTED - nothing written")
            return 1
    print("[OK] every existing block round-trips byte-for-byte through the serialiser")

    blocks_out = [render_block(blocks[ep]["header"], data.get(ep) or []) for ep in keep]
    if not keep:
        blocks_out = []
    last_pub = max(pub) if pub else 0
    preamble_out = _update_preamble(preamble, last_pub, last_pub + 1)
    print(f"preamble: 'Last published episode: EP{last_pub}. The next episode is "
          f"EP{last_pub + 1}.'")
    if not args.apply:
        print("\nDRY RUN ONLY - pass --apply to write")
        return 0

    # This command only removes already-published blocks. The round-trip checks
    # above prove every retained block is byte-equivalent to its parsed source;
    # don't invoke Gemma again over the entire remaining queue just to delete.
    backup = write_queue(preamble_out, blocks_out, "pre_purge_published",
                         content_gate_passed=True)
    after = episode_queue.load()
    if sorted(after) != sorted(keep):
        print(f"[FAIL] post-write parse mismatch: {sorted(after)} != {sorted(keep)}")
        return 1
    raw = QUEUE.read_bytes()
    newlines = "preserved" if raw.count(b"\r\n") == raw.count(b"\n") else "MIXED"
    print(f"\nAPPLIED. backup -> {backup.name}")
    print(f"queue now parses as {len(after)} episodes: "
          f"{', '.join('EP%d' % e for e in sorted(after)) or '(empty)'}, "
          f"CRLF {newlines}")
    return 0


def _fetch_posts(ids: list[str]) -> dict[str, dict]:
    """Fetch post metadata from the Arctic Shift archive (reddit.com blocks scripts).

    Written to a file and parsed from the file: post bodies carry raw control characters
    that break an in-process pipe into json.loads.

    Retried and CHUNKED, because this call sits on the path that adds newly
    discovered stories to the queue and the archive is not always up: on
    2026-10-09 a single transient HTTP error (curl exit 22) made `repack --source`
    exit non-zero, and the 5pm sweep then reported "0 just-queued" while its new
    stories silently went nowhere. Only a total failure raises now.
    """
    import os
    import subprocess
    import tempfile
    import time

    ids = [str(i) for i in ids if i]
    if not ids:
        return {}
    out: dict[str, dict] = {}
    tmp = Path(tempfile.gettempdir()) / "drs_queue_admin_fetch.json"
    errors: list[str] = []
    CHUNK = 50
    for start in range(0, len(ids), CHUNK):
        chunk = ids[start:start + CHUNK]
        url = ("https://arctic-shift.photon-reddit.com/api/posts/ids?ids=" + ",".join(chunk))
        ok = False
        for attempt in range(4):
            try:
                subprocess.run(["curl", "-sS", "--fail", "-L", "-A", "Mozilla/5.0",
                                "--max-time", "90", url, "-o", str(tmp)], check=True)
                data = json.loads(tmp.read_text(encoding="utf-8"))
                rows = data["data"] if isinstance(data, dict) and "data" in data else data
                for r in rows or []:
                    if r.get("id"):
                        out[r["id"]] = r
                ok = True
                break
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{exc}")
                if attempt < 3:
                    time.sleep(2 ** attempt)
        if not ok:
            print(f"[WARN] archive fetch failed for {len(chunk)} id(s) after 4 attempts; "
                  f"last error: {errors[-1] if errors else 'unknown'}")
    try:
        os.unlink(tmp)
    except OSError:
        pass
    if not out and errors:
        raise RuntimeError(
            f"Arctic Shift returned nothing for {len(ids)} id(s); last error: {errors[-1]}")
    return out


def _post_url(r: dict, pid: str) -> str:
    """Canonical source URL for an archived post.

    A user-profile self-post (domain `self.<name>`, permalink under
    `/user/<name>/...`) is NOT a subreddit post - its Arctic Shift
    `subreddit` field is the pseudo-subreddit `u_<name>`, so the plain
    `r/{subreddit}` rendering would build a dead link the scraper cannot
    resolve. Prefer the record's own permalink when it carries a /user/
    path; fall back to the subreddit form for ordinary posts.
    """
    permalink = (r.get("permalink") or "").lstrip("/")
    if permalink.startswith("user/") and "/comments/" in permalink:
        return f"https://www.reddit.com/{permalink.rstrip('/')}/"
    return f"https://www.reddit.com/r/{r.get('subreddit')}/comments/{pid}/"


def _post_words(r: dict) -> int:
    """Word count on the cleaned body, matching the queue arithmetic."""
    body = r.get("selftext") or ""
    return len(re.sub(r"https?://\S+", " ", body).split())


def _pid_from_url(url: str) -> str:
    m = re.search(r"/comments/([A-Za-z0-9]+)", url or "")
    return m.group(1) if m else ""


def _episode_label(header_line: str) -> str:
    """The [label] tail of an episode header, preserving nested brackets."""
    m = re.search(r"\s{2}\[(.*)\]\s*$", header_line)
    return m.group(1) if m else "manual"


def cmd_add_source(args) -> int:
    """Append source(s) to an episode that is already in the queue.

    Re-reads every existing source from the archive so the episode is re-sorted into
    posting order and the header's word/narration totals are recomputed, rather than
    leaving a stale header behind.
    """
    preamble, blocks = read_queue()
    data = episode_queue.load()
    if args.episode not in blocks:
        print(f"[FAIL] EP{args.episode} is not in the queue; use add-episode instead")
        return 1
    existing = data.get(args.episode) or []
    have = [_pid_from_url(i["url"]) for i in existing if i.get("url")]
    if any(not p for p in have):
        print("[FAIL] the episode has a local-source item; add-source only handles URLs")
        return 1
    new = [p for p in args.source if p not in have]
    if not new:
        print(f"[FAIL] every requested source is already in EP{args.episode}")
        return 1

    label = args.label or _episode_label(blocks[args.episode]["header"])
    posts = _fetch_posts(have + new)
    missing = [p for p in have + new if p not in posts]
    if missing:
        print(f"[FAIL] archive has no post for: {missing}")
        return 1

    published = _published_ids()
    clashes = [p for p in new if p in published]
    if clashes:
        print(f"[FAIL] already published in an episode: {clashes}")
        return 1

    items = []
    for pid in sorted(have + new, key=lambda p: posts[p].get("created_utc") or 0):
        r = posts[pid]
        items.append({
            "author": r.get("author", ""),
            "title": (r.get("title") or "").strip(),
            "url": _post_url(r, pid),
            "words": _post_words(r),
        })

    before = sum(i["words"] for i in existing)
    after = sum(i["words"] for i in items)
    hdr = header(args.episode, label, items)
    print(f"EP{args.episode}: {len(existing)} -> {len(items)} stories, "
          f"{before:,} -> {after:,} words")
    print(hdr)
    for idx, it in enumerate(items):
        mark = "  (new)" if any(p in _pid_from_url(it["url"]) for p in new) else ""
        print(f"  {idx + 1}. {it['author']} - {it['title']}")
        print(f"     {it['url']}\n     {it['words']:,} words -> "
              f"{mmss(it['words'] * NAR_MIN)}{mark}")

    order = sorted(blocks)
    out = [(render_block(hdr, items) if ep == args.episode
            else render_block(blocks[ep]["header"], data.get(ep) or [])) for ep in order]
    if not args.apply:
        print("\nDRY RUN ONLY - pass --apply to write")
        return 0
    backup = write_queue(preamble, out, f"pre_add_source_ep{args.episode}")
    after_parsed = episode_queue.load()
    got = [i["url"] for i in after_parsed.get(args.episode, [])]
    if got != [i["url"] for i in items]:
        print("[FAIL] post-write parse mismatch")
        return 1
    print(f"\nAPPLIED. backup -> {backup.name}")
    print(f"EP{args.episode} now {len(items)} stories, "
          f"narration {mmss(after * NAR_MIN)}, "
          f"est. total {mmss(after * NAR_MIN + OVERHEAD_S + PER_STORY_S * len(items))}")
    return 0


def cmd_remove_source(args) -> int:
    """Remove source(s) from an episode already in the queue.

    Re-reads every remaining source from the archive so the episode
    re-sorts into posting order and the header's word/narration totals
    are recomputed, rather than leaving a stale header behind. If no
    sources remain, the episode block is dropped from the queue.
    """
    preamble, blocks = read_queue()
    data = episode_queue.load()
    if args.episode not in blocks:
        print(f"[FAIL] EP{args.episode} is not in the queue")
        return 1
    existing = data.get(args.episode) or []
    have = [_pid_from_url(i["url"]) for i in existing if i.get("url")]
    if any(not p for p in have):
        print("[FAIL] the episode has a local-source item; remove-source only handles URLs")
        return 1
    missing = [p for p in args.source if p not in have]
    if missing:
        print(f"[FAIL] these sources are not in EP{args.episode}: {missing}")
        return 1
    keep = [p for p in have if p not in args.source]

    label = args.label or _episode_label(blocks[args.episode]["header"])
    if not keep:
        print(f"EP{args.episode}: removing all stories -> dropping the episode block")
        order = sorted(e for e in blocks if e != args.episode)
        out = [render_block(blocks[ep]["header"], data.get(ep) or []) for ep in order]
        if not args.apply:
            print("\nDRY RUN ONLY - pass --apply to write")
            return 0
        backup = write_queue(preamble, out, f"pre_remove_source_ep{args.episode}")
        after = episode_queue.load()
        if args.episode in after:
            print("[FAIL] post-write parse mismatch (episode still present)")
            return 1
        print(f"\nAPPLIED. backup -> {backup.name}")
        print(f"queue now holds: {', '.join('EP%d' % e for e in sorted(after))}")
        return 0

    posts = _fetch_posts(keep)
    missing = [p for p in keep if p not in posts]
    if missing:
        print(f"[FAIL] archive has no post for: {missing}")
        return 1

    items = []
    for pid in sorted(keep, key=lambda p: posts[p].get("created_utc") or 0):
        r = posts[pid]
        items.append({
            "author": r.get("author", ""),
            "title": (r.get("title") or "").strip(),
            "url": _post_url(r, pid),
            "words": _post_words(r),
        })

    before = sum(i["words"] for i in existing)
    after_w = sum(i["words"] for i in items)
    hdr = header(args.episode, label, items)
    print(f"EP{args.episode}: {len(existing)} -> {len(items)} stories, "
          f"{before:,} -> {after_w:,} words")
    print(hdr)
    for idx, it in enumerate(items):
        print(f"  {idx + 1}. {it['author']} - {it['title']}")
        print(f"     {it['url']}\n     {it['words']:,} words -> "
              f"{mmss(it['words'] * NAR_MIN)}")

    order = sorted(blocks)
    out = [(render_block(hdr, items) if ep == args.episode
            else render_block(blocks[ep]["header"], data.get(ep) or [])) for ep in order]
    if not args.apply:
        print("\nDRY RUN ONLY - pass --apply to write")
        return 0
    backup = write_queue(preamble, out, f"pre_remove_source_ep{args.episode}")
    after_parsed = episode_queue.load()
    got = [i["url"] for i in after_parsed.get(args.episode, [])]
    if got != [i["url"] for i in items]:
        print("[FAIL] post-write parse mismatch")
        return 1
    print(f"\nAPPLIED. backup -> {backup.name}")
    print(f"EP{args.episode} now {len(items)} stories, "
          f"narration {mmss(after_w * NAR_MIN)}, "
          f"est. total {mmss(after_w * NAR_MIN + OVERHEAD_S + PER_STORY_S * len(items))}")
    return 0


def _published_ids() -> set[str]:
    """Post ids already narrated.

    Two sources, because neither is complete on its own:

      * local `episodes/episode_*/story_*.json` (from its own story json) - only
        exists for episodes produced under the current folder convention;
      * every post id named in a PUBLISHED YouTube video's description, via
        `published_stories` - the canonical queue is PURGED of published
        episodes, so it can never answer "has this already been made?".
    """
    published: set[str] = set()
    for d in sorted((ROOT / "episodes").glob("episode_*")):
        for f in sorted(d.glob("story_*.json")):
            try:
                blob = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            pid = blob.get("source_post_id") or blob.get("post_id")
            if pid:
                published.add(str(pid))
    try:
        import published_stories
        published |= published_stories.completed_ids()
    except Exception:  # noqa: BLE001 - a missing/stale ledger must not break admin
        pass
    return published


def cmd_add_episode(args) -> int:
    preamble, blocks = read_queue()
    data = episode_queue.load()
    if args.number in blocks:
        print(f"[FAIL] EP{args.number} is already in the queue")
        return 1
    posts = _fetch_posts(args.source)
    missing = [i for i in args.source if i not in posts]
    if missing:
        print(f"[FAIL] archive has no post for: {missing}")
        return 1
    items = []
    for pid in args.source:
        r = posts[pid]
        items.append({
            "author": r.get("author", ""),
            "title": r.get("title", "").strip(),
            "url": _post_url(r, pid),
            "words": _post_words(r),
            "posted": int(r.get("created_utc") or 0),
        })
    # A cron can discover parts newest-first (Part 5 before Part 1). Normalize
    # explicit series parts before writing the authoritative episode queue.
    items = order_episode_parts(items)
    # a source that has never been published, checked against every episode's own story json
    clashes = [i for i in args.source if i in _published_ids()]
    if clashes:
        print(f"[FAIL] already published in an episode: {clashes}")
        return 1

    hdr = header(args.number, args.label, items)
    print(hdr)
    for idx, it in enumerate(items):
        print(f"  {idx + 1}. {it['author']} - {it['title']}")
        print(f"     {it['url']}")
        print(f"     {it['words']:,} words -> {mmss(it['words'] * NAR_MIN)}")

    order = sorted(list(blocks) + [args.number])
    out = [(render_block(blocks[ep]["header"], data.get(ep) or [])
            if ep != args.number else render_block(hdr, items)) for ep in order]
    if not args.apply:
        print("\nDRY RUN ONLY - pass --apply to write")
        return 0
    # Audit only the NEW items (the existing queue was already vetted); the
    # full-queue _audit_serialized_queue pass re-runs Gemma 4 on every story
    # and is only meant for the bulk `repack` write path, not single-episode
    # appends (Joe, 2026-10-13: add-episode on 212-item queue hung for hours).
    import story_content_gate as SCG
    bodies: dict = {}
    for bp in (ROOT / "cache" / "story_bodies.json",
               ROOT / "cache" / "reddit_bodies_all.json",
               ROOT / "cache" / "queue_bodies_full.json"):
        if bp.exists():
            try:
                for k, v in json.loads(bp.read_text(encoding="utf-8")).items():
                    bodies.setdefault(k.lower(), v)
            except (OSError, ValueError):
                pass
    for it in items:
        m = re.search(r"/comments/([a-z0-9]+)", str(it.get("url") or ""), re.I)
        if m and not bodies.get(m.group(1).lower()):
            fetched = _fetch_posts([m.group(1).lower()])
            for pid, post in fetched.items():
                text = str(post.get("selftext") or post.get("body") or "").strip()
                if text:
                    bodies[pid] = text
    new_audit = [it for it in items if it.get("url")]
    survivors, report = SCG.audit_items(
        new_audit, bodies, ROOT / "cache" / "story_content_audit.json")
    if len(survivors) != len(new_audit) or report["rejected"] or report["duplicates"]:
        print("[FAIL] story gate rejected the new items:")
        for row in report["rejected"]:
            print(f"  [REJECT] {row.get('title')} - {row.get('reason')}")
        for row in report["duplicates"]:
            print(f"  [DUPLICATE] drop {row.get('removed')} keep {row.get('kept')}")
        return 1
    backup = write_queue(preamble, out, f"pre_add_ep{args.number}",
                         content_gate_passed=True)
    after = episode_queue.load()
    if [i["url"] for i in after.get(args.number, [])] != [i["url"] for i in items]:
        print("[FAIL] post-write parse mismatch")
        return 1
    print(f"\nAPPLIED. backup -> {backup.name}")
    print(f"queue now holds: {', '.join('EP%d' % e for e in sorted(after))}")
    return 0


def _repack_label(kind: str, items: list[dict], minutes: int, date: str) -> str:
    authors: list[str] = []
    for it in items:
        a = str(it.get("author") or "").strip()
        if a and a not in authors:
            authors.append(a)
    who = ", ".join(authors[:3])
    if len(authors) > 3:
        who += f" +{len(authors) - 3} more"
    theme = ""
    try:
        import video_types as VT
        if kind != "confessions_scraped":
            theme = f"{VT.type_of(kind)['label']}; "
    except Exception:  # noqa: BLE001
        theme = ""
    if any(QO.is_standalone_full_series(it) for it in items):
        return f"kind={kind}; {theme}{who} [author-indexed Full Series; no duration cap]"
    return f"kind={kind}; {theme}{who} [{date} re-packed to ~{minutes}m]"


def _pool_series_adjacent(pool: list[dict]) -> list[dict]:
    """Re-order a story pool so every part of a multipart series is contiguous.

    Parts are placed at the position of the series' first occurrence, in
    (part number, post date) order, exactly like order_episode_parts but
    over the whole pool instead of one episode. Non-series items keep
    their relative order. This lets episode_packer.as_blocks - which only
    collapses CONTIGUOUS runs sharing a series key - find every series as
    one atomic block, even when parts were scattered through the pool.
    """
    return order_episode_parts(pool)


def alternation_ok(kinds: list) -> bool:
    """True when `kinds` alternates, allowing one trailing run of a single kind.

    Strict Stories/Confessions alternation is required for the paired region. When
    one pool runs dry the remaining kind is queued as a tail run so eligible
    Stories are never withheld from the queue purely for lack of a partner
    (Joe, 2026-10-09: "we want those 145 stories back").
    """
    i = 1
    while i < len(kinds) and kinds[i] != kinds[i - 1]:
        i += 1
    if i >= len(kinds):
        return True
    return all(k == kinds[i] for k in kinds[i:])


def proof_eligible_authors(proof_data: dict, now: float | None = None) -> set[str]:
    """Authors eligible for a Reddit Stories episode.

    Two independent proofs qualify an author:

    1. Owner-post comment link: a complete owner-post scan found a comment by the
       author on a post authored by Joe's account that links to a Reddit Story the
       same account authored. The linked Story need not be the queued item.
    2. Owner subreddit submission: the author posted a story to Joe's own
       subreddit (r/SplitNode_Horror). A submission there is direct consent, so it
       is self-proving and needs no comment link. The same exemption covers that
       author's other profile-scanned stories.
    """
    now = now if now is not None else datetime.datetime.now().timestamp()
    if not isinstance(proof_data, dict) or proof_data.get("proof_scan_complete") is not True:
        return set()
    if int(proof_data.get("built_unix", 0)) < now - 86400:
        return set()
    exempt = {str(a).strip().casefold() for a in proof_data.get("exempt_authors", []) if str(a).strip()}
    exempt |= {str(a).strip().casefold() for a in proof_data.get("owner_override_authors", []) if str(a).strip()}
    owner_ids = {str(x) for x in proof_data.get("owner_post_ids", [])}
    if not owner_ids:
        return exempt
    reddit_re = re.compile(r"https?://(?:www\.)?(?:reddit\.com|redd\.it)/", re.I)
    linked = {str(x.get("author") or "").strip().casefold()
              for x in proof_data.get("entries", [])
              if x.get("author") and str(x.get("thread_id") or "") in owner_ids
              and str(x.get("linked_story_author") or "").strip().casefold()
                  == str(x.get("author") or "").strip().casefold()
              and x.get("linked_story_author_verified") is True
              and x.get("comment_url") and reddit_re.search(str(x.get("reddit_link") or ""))}
    return linked | exempt
def do_repack(*, stories_minutes: int = 60, confessions_minutes: int = 120,
              start_episode: int | None = None, add_story_items: list[dict] | None = None,
              add_confession_items: list[dict] | None = None, apply: bool = False,
              quiet: bool = False, force_alternating: bool = False) -> dict:
    """Validate new source items, then delegate all queue placement to the safe planner.

    `episode_preserving_repack.safe_repack` is the only active layout writer:
    it preserves existing episode story sequences, permits only improving end-appends
    below target, removes only explicitly tombstoned confession items, and moves whole
    unstarted episode blocks into the three-class round-robin. Building/published blocks
    remain pinned. It refuses to write when inventory cannot form a complete cadence.
    """
    import episode_packer as PK
    import episode_queue as EQ

    recs = receipts()
    data = EQ.load()
    preamble, blocks = read_queue()
    today = datetime.date.today().strftime("%Y-%m-%d")
    say = (lambda *a: None) if quiet else print

    started = {int(m.group(1)) for d in EPISODES.glob("episode_*")
               if (m := re.fullmatch(r"episode_(\d+)", d.name))}
    # BUILD-STATE PIN (Joe, 2026-10-11, HARD RULE): an episode whose
    # registry state is `building` or `published` is NEVER re-packed -
    # the registry (python/episode_state.py) is stamped `building` by
    # the very first thing that works on an episode, so a repack can
    # never rewrite an episode that a lane or agent is mid-way through
    # building. Only `queued` (or unstamped, which reads as queued)
    # episodes are eligible. Fail closed: if the registry disagrees
    # with the folder heuristic, the registry wins.
    import episode_state as ES
    build_states = ES.all_states()
    protected = sorted(n for n, s in build_states.items()
                       if s in (ES.BUILDING, ES.PUBLISHED))
    unproduced = [e for e in sorted(blocks) if not is_published(e, recs)]
    pinned = [e for e in unproduced
              if e in started or e in protected]
    free = [e for e in unproduced if e not in pinned]

    if start_episode is not None:
        start = int(start_episode)
    elif pinned:
        start = max(pinned) + 1
    else:
        start = max((e for e in recs if is_published(e, recs)), default=0) + 1

    pools: dict[str, list[dict]] = {"reddit_stories_submitted": [],
                                    "confessions_scraped": []}
    for e in free:
        kind = EQ.episode_type(e)
        key = ("confessions_scraped" if kind.startswith("confessions")
               else "reddit_stories_submitted")
        pools[key].extend(data.get(e) or [])
    # Include deferred, valid leftovers from previous parity runs before packing.
    hold_path = ROOT / "cache" / "alternation_hold.json"
    if hold_path.exists():
        try:
            held = json.loads(hold_path.read_text(encoding="utf-8"))
            pools["reddit_stories_submitted"].extend(held.get("reddit_stories_submitted", []))
            pools["confessions_scraped"].extend(held.get("confessions_scraped", []))
        except (OSError, ValueError) as exc:
            raise RuntimeError(f"alternation holding file is unreadable: {exc}")
    try:
        _bl = load_backlog_items()
        pools["reddit_stories_submitted"].extend(_bl["reddit_stories_submitted"])
        pools["confessions_scraped"].extend(_bl["confessions_scraped"])
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"queue backlog section is unreadable: {exc}")
    proof_pending_path = ROOT / "cache" / "proof_pending_story_items.json"
    if proof_pending_path.exists():
        try:
            pending_store=json.loads(proof_pending_path.read_text(encoding="utf-8"))
            pools["reddit_stories_submitted"].extend(pending_store.get("items",[]))
        except (OSError,ValueError) as exc:
            raise RuntimeError(f"proof-pending story file is unreadable: {exc}")
    if add_story_items:
        pools["reddit_stories_submitted"].extend(add_story_items)
    if add_confession_items:
        pools["confessions_scraped"].extend(add_confession_items)

    # EVERY repack re-checks r/confessions for posts that
    # were deleted after they were scraped (Joe, 2026-10-15).
    # Deleted posts are removed from the pool, then r/confessions
    # is rescanned for fresh valid non-deleted replacements so
    # the confession episodes keep their intended length.
    try:
        kept_conf, removed_conf = recheck_confessions(pools["confessions_scraped"])
    except Exception as exc:  # noqa: BLE001
        print(f"[repack] confessions re-check failed ({exc}); refusing to repack")
        raise RuntimeError("confession source verification failed; queue left unchanged") from exc
    if removed_conf:
        print(f"[repack] removed {len(removed_conf)} deleted "
            f"r/confessions post(s) from the queue")
        pools["confessions_scraped"] = kept_conf
        # Rescan for valid replacements only when something
        # was actually removed, so a clean queue does not
        # trigger an extra scrape on every repack.
        try:
            fresh = _rescan_confessions(max_per_run=max(len(removed_conf) + 5, 30))
        except Exception as exc:  # noqa: BLE001
            print(f"[repack] confessions rescan failed ({exc}); "
                f"no replacement posts")
            fresh = []
        if fresh:
            print(f"[repack] rescanned r/confessions: "
                f"{len(fresh)} fresh valid post(s) queued")
            pools["confessions_scraped"].extend(fresh)

    for key in list(pools):
        unique, seen_ids = [], set()
        for it in pools[key]:
            m = re.search(r"/comments/([a-z0-9]+)", str(it.get("url") or ""), re.I)
            sid = m.group(1).lower() if m else str(it.get("title") or "").casefold()
            if sid and sid not in seen_ids:
                seen_ids.add(sid); unique.append(it)
        pools[key] = unique

    # DROP anything already published. The canonical queue is purged of published
    # episodes, so without this check a story that has already been narrated -
    # including one named only in an old video's description - would be queued and
    # made a second time. Joe's rule, 2026-10-09.
    dropped: list[dict] = []
    try:
        import published_stories as PS
        for key in list(pools):
            keep: list[dict] = []
            for it in pools[key]:
                (dropped if PS.is_completed(it) else keep).append(it)
            pools[key] = keep
    except Exception as exc:  # noqa: BLE001
        print(f"[repack] WARNING: completed-stories ledger unavailable ({exc}); "
            f"not dropping already-published stories")

    # A profile-scanned Story is eligible only when its author has ever commented
    # on one of Joe's own posts with a Reddit link proven to be their own Story.
    # The linked Story may differ from the currently queued item.
    unproven: list[dict] = []
    proof_path = ROOT / "cache" / "submission_proof_ledger.json"
    proof_data = None
    if proof_path.exists():
        try:
            proof_data = json.loads(proof_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            proof_data = None
    proof_fresh = bool(proof_data and proof_data.get("proof_scan_complete") is True
                       and int(proof_data.get("built_unix",0)) >= datetime.datetime.now().timestamp()-86400
                       and proof_data.get("owner_post_ids"))
    eligible_authors = proof_eligible_authors(proof_data or {}) if proof_fresh else set()
    uncertain_authors={str(a).strip().casefold() for a in (proof_data or {}).get("uncertain_authors",[])} if proof_fresh else set()
    # Owner override authors (explicit owner-permission decisions) bypass the
    # 24h freshness gate — an owner statement that a given author has permission
    # to use their Story is authoritative regardless of when the bulk proof scan
    # last ran. Without this, a stale proof ledger (e.g. 49h) causes do_repack
    # to hard-crash (RuntimeError at the old check), blocking all queue edits.
    override_authors={str(a).strip().casefold() for a in
                      (proof_data or {}).get("owner_override_authors",[])}
    proof_pending=[]; proven=[]
    for it in pools["reddit_stories_submitted"]:
        # CreepyPasta Fandom Wiki stories are Creative-Commons wiki text,
        # not Reddit submissions, so the Reddit author-link proof gate does
        # not apply to them (Joe, 2026-10-15). They are already vetted by
        # the fandom scraper's own PotM/Spotlight + 45min + de-dup gates.
        if it.get("source") == "creepypasta_fandom_wiki":
            proven.append(it)
            continue
        author=str(it.get("author") or "").strip().casefold()
        if proof_fresh and author in eligible_authors: proven.append(it)
        elif proof_fresh and author in uncertain_authors: proof_pending.append(it)
        elif author in override_authors: proven.append(it)
        elif not proof_fresh:
            # Proof ledger is stale (>24h): never remove previously-vetted stories.
            # The ledger was complete at last scan; a stale ledger must not cause
            # mass removal of already-accepted stories. They stay as-is.
            proven.append(it)
        else: unproven.append(it)
    if apply and not proof_fresh and not override_authors:
        raise RuntimeError("fresh complete author-link proof ledger missing; refusing to repack/remove Stories")
    pools["reddit_stories_submitted"] = proven
    if proof_pending:
        print(f"[repack] DEFERRED {len(proof_pending)} Story item(s): owner-post link exists but linked-story authorship is unresolved")
    if unproven:
        print(f"[repack] REMOVED {len(unproven)} Story item(s): author has no verified owner-post link to own Story")

    # A valid submitter is not automatically a story: Gemma 4 must confirm the
    # post is a narrative, then check plausible same-author items for whole-story
    # duplicates/containment before any episode packing. Missing bodies or an
    # unavailable/malformed Gemma 4 answer abort the repack (including --apply).
    import story_content_gate as SCG
    bodies: dict = {}
    _bp = ROOT / "cache" / "story_bodies.json"
    if _bp.exists():
        bodies = json.loads(_bp.read_text(encoding="utf-8"))
    audit_items = (pools["reddit_stories_submitted"]
                   + pools["confessions_scraped"])
    missing_body_ids = []
    for item in audit_items:
        match = re.search(r"/comments/([a-z0-9]+)", str(item.get("url") or ""), re.I)
        pid = match.group(1).lower() if match else ""
        cached_body = bodies.get(pid) or item.get("body") or item.get("selftext")
        if pid and not cached_body:
            missing_body_ids.append(pid)
    if missing_body_ids:
        fetched = _fetch_posts(sorted(set(missing_body_ids)))
        for pid, post in fetched.items():
            body = str(post.get("selftext") or post.get("body") or "").strip()
            if body:
                bodies[pid.lower()] = body
        if bodies:
            _body_tmp = _bp.with_suffix(".json.tmp")
            _body_tmp.write_text(json.dumps(bodies, ensure_ascii=False), encoding="utf-8")
            _body_tmp.replace(_bp)
    accepted_items, content_audit = SCG.audit_items(
        audit_items, bodies, ROOT / "cache" / "story_content_audit.json")
    accepted_urls = {str(i.get("url") or "") for i in accepted_items}
    for key in list(pools):
        rejected_count = 0
        kept: list[dict] = []
        for i in pools[key]:
            # CreepyPasta Fandom Wiki stories are pre-vetted by the wiki's
            # own PotM / Spotlight editorial gate (Joe, 2026-10-15), so they
            # bypass the Reddit LLM story gate - they always have a real
            # body (the cleaned wiki story text) and a canonical wiki URL.
            if i.get("source") == "creepypasta_fandom_wiki":
                kept.append(i)
                continue
            if str(i.get("url") or "") in accepted_urls:
                kept.append(i)
            else:
                rejected_count += 1
        pools[key] = kept
        if rejected_count:
            print(f"[repack] STORY GATE removed {rejected_count} invalid/duplicate item(s) from {key}")
    say(f"[repack] Gemma 4 story audit: {content_audit['accepted']}/{content_audit['audited']} accepted; "
        f"{len(content_audit['rejected'])} non-stories, {len(content_audit['duplicates'])} duplicates")
    for row in content_audit["rejected"]:
        print(f"  [REJECT] {row.get('title')} - {row.get('reason')}")
    for row in content_audit["duplicates"]:
        print(f"  [DUPLICATE] drop {row.get('removed')} keep {row.get('kept')} ({row.get('relation')})")

    # SAFE REPACK: never flatten/repack existing episode stories. Reorder only
    # whole blocks, preserve in-episode sequence, and allow validated end-appends
    # to under-target episodes only when they improve the target-length estimate.
    import sys as _sys
    import episode_preserving_repack as _safe_repack
    return _safe_repack.safe_repack(
        qa=_sys.modules[__name__], preamble=preamble, blocks_by_number=blocks,
        data=data, free=free, pinned=pinned, pools=pools,
        removed_conf=removed_conf, stories_minutes=stories_minutes,
        confessions_minutes=confessions_minutes, start=start, today=today,
        content_audit=content_audit, dropped=dropped,
        proof_pending=proof_pending, unproven=unproven, bodies=bodies,
        apply=apply, quiet=quiet)

    minutes = {"reddit_stories_submitted": int(stories_minutes),
               "confessions_scraped": int(confessions_minutes)}
    plan: list[tuple[str, list[dict]]] = []
    prior_kind = EQ.episode_type(min(free)) if free else None
    def _kind_of(e: int) -> str:
        return EQ.episode_theme(e) or EQ.episode_type(e)

    _all_eps = sorted(EQ.episodes_available())
    _last_kind = _kind_of(_all_eps[-1]) if _all_eps else ""
    first_kind = prior_kind if prior_kind else (_last_kind or "reddit_stories_submitted")
    # The rotation resumes at the kind AFTER the last queued episode.
    _rot_order = ["confessions_scraped", "creepypasta", "released_files",
                  "journal_entry", "internet_log", "urban_legend",
                  "creepypasta_fandom_wiki"]
    if _last_kind in _rot_order:
        first_kind = _rot_order[(_rot_order.index(_last_kind) + 1) % len(_rot_order)]
    elif _last_kind:
        first_kind = _last_kind

    # Every STORY THEME is its own episode type and takes a normal slot in the
    # alternation (Joe, 2026-10-09): creepypasta, released_files, journal_entry,
    # internet_log, urban_legend. Confessions anchor the other half of the
    # sequence. Story slots ROTATE themes so the channel never plays the same
    # theme twice running while other themes still have inventory.
    import video_types as VT
    for it in pools["reddit_stories_submitted"]:
        if not it.get("video_type"):
            m = re.search(r"/comments/([a-z0-9]+)", str(it.get("url") or ""), re.I)
            pid = m.group(1).lower() if m else ""
            it["video_type"] = VT.classify(it, bodies.get(pid, "") or it.get("body") or "")

    story_pool: dict[str, list[dict]] = {}
    # SERIES-INTEGRITY PASS (Joe, 2026-10-11): a multipart story is an
    # atomic unit - every part that exists goes into ONE episode, in part
    # order, whatever the episode length ends up being. The old code
    # bucketed by each item's own `video_type` first, so "The Family In
    # The Trees" parts 1-4 (released_files) and its part 5 finale
    # (journal_entry, posted to a different subreddit) landed in different
    # theme pools and the packer never saw them together. Fix: detect
    # series across the whole pool, stamp EVERY part with the theme of the
    # series' first part, and re-order the pool so all parts sit adjacent
    # - then theme bucketing keeps them in the same bucket and
    # episode_packer.as_blocks collapses them into one indivisible block.
    pool = list(pools["reddit_stories_submitted"])
    for series in QO.series_groups(pool):
        first_theme = series[0].get("video_type") or ""
        if not first_theme:
            continue
        for part in series[1:]:
            part["video_type"] = first_theme
    pool = _pool_series_adjacent(pool)
    # ROUND-ROBIN SIMPLIFICATION (Joe, 2026-10-15): the
    # rotation factors in exactly THREE kinds - Submitted
    # Stories, Confessions, and Fandom Wiki. Every
    # submitted_stories sub-type (creepypasta, released_files,
    # journal_entry, internet_log, urban_legend, misc_submitted)
    # is considered to be "Submitted Stories" for the
    # round-robin, so they all share ONE bucket and take ONE
    # slot in the rotation instead of each sub-type getting its
    # own slot. The per-item `video_type` is preserved on the
    # item (the episode still renders its theme's intro), but
    # the round-robin buckets by the collapsed kind.
    def _rr_kind(it: dict) -> str:
        vt = it.get("video_type") or ""
        if vt == "creepypasta_fandom_wiki":
            return "creepypasta_fandom_wiki"
        if vt == "submitted_stories":
            return "submitted_stories"
        # any other sub-type whose parent is submitted_stories
        # collapses into the Submitted Stories bucket
        if vt in VT.VIDEO_TYPES and VT.VIDEO_TYPES[vt].get("parent") == "submitted_stories":
            return "submitted_stories"
        return vt
    for it in pool:
        it["_rr_kind"] = _rr_kind(it)
    for it in pool:
        story_pool.setdefault(it["_rr_kind"], []).append(it)
    story_batches = {t: PK.pack(g, float(minutes["reddit_stories_submitted"]) * 60.0)
                     for t, g in story_pool.items()}
    conf_batches = PK.pack(pools["confessions_scraped"],
                           float(minutes["confessions_scraped"]) * 60.0)

    _order = [t for t in ("submitted_stories",) + tuple(VT.children("submitted_stories"))
              if t in story_batches and story_batches[t] and t != "creepypasta_fandom_wiki"]
    _order += [t for t in story_batches if t not in _order and story_batches[t]]
    # ROUND-ROBIN ORDERING POLICY (Joe, 2026-10-15): the confessions /
    # fandom-wiki alternation is the FALLBACK for when there are not enough
    # Reddit story submissions. When real Reddit story submissions ARE
    # available (from the Reddit scraper cron or the Netlify website's story
    # submissions), the repack re-orders to the normal round-robin and leaves
    # the alternating confessions / fandom-wiki episodes LAST in the queue.
    # So whenever any non-fandom story theme has inventory, sink the
    # fandom-wiki theme to the tail of the rotation - every other story
    # theme is drained first, then the fandom-wiki stories. Only when NO
    # other story theme has inventory do confessions and fandom-wiki
    # alternate as the primary content.
    _has_other_stories = any(
        t in story_batches and story_batches[t]
        for t in story_batches
        if t != "creepypasta_fandom_wiki"
    )
    if _has_other_stories and "creepypasta_fandom_wiki" in _order:
        _order = [t for t in _order if t != "creepypasta_fandom_wiki"]
        _order.append("creepypasta_fandom_wiki")
    last_type = prior_kind if prior_kind in story_batches else None

    def _next_story_batch():
        nonlocal last_type
        cands = [t for t in _order if story_batches.get(t)]
        if not cands:
            return None
        pick = next((t for t in cands if t != last_type), cands[0])
        last_type = pick
        return (pick, story_batches[pick].pop(0))

    # ROUND-ROBIN (Joe, 2026-10-09): confessions AND every story theme take turns.
    # Each kind is its own episode type, so the rotation cycles through whichever
    # kinds still have inventory. Confessions now appear once per cycle instead of
    # every second episode, which drains the restored backlog far faster while
    # still guaranteeing no two adjacent episodes share a kind.
    batches = {"confessions_scraped": conf_batches}
    batches.update(story_batches)
    rotation = [k for k in (["confessions_scraped"] + _order) if batches.get(k)]
    # NOTE: `start` (the first episode NUMBER) is computed above - never reuse the
    # name here, or episode numbering resets.
    rot_i = 0
    if first_kind in rotation:
        rot_i = rotation.index(first_kind)
    i = rot_i
    guard = 0
    while rotation:
        guard += 1
        if guard > 20000:
            raise RuntimeError("round-robin failed to terminate")
        k = rotation[i % len(rotation)]
        bucket = batches.get(k) or []
        if not bucket:
            rotation.remove(k)
            if not rotation:
                break
            i = i % len(rotation)
            continue
        plan.append((k, bucket.pop(0)))
        i = (i + 1) % len(rotation)
        if not any(batches.get(x) for x in rotation):
            break
    deferred = {
        "reddit_stories_submitted": [x for t in story_batches for g in story_batches[t] for x in g],
        "confessions_scraped": [x for g in conf_batches for x in g],
    }
    leftovers = sum(len(v) for v in story_batches.values()) + len(conf_batches)
    if leftovers:
        print(f"[repack] HOLD: {leftovers} complete episode batch(es) wait for the opposite-kind partner; saved outside the active queue")

    say(f"[repack] pinned (in production, untouched): {pinned or 'none'}")
    say(f"[repack] free episodes re-packed: {free or 'none'}"
        + (f"  (+{len(add_story_items or [])} new story source(s))" if add_story_items else "")
        + (f"  (+{len(add_confession_items or [])} new confession(s))" if add_confession_items else ""))
    say(f"[repack] targets: stories {minutes['reddit_stories_submitted']}m, "
        f"confessions {minutes['confessions_scraped']}m")
    say(f"[repack] {sum(len(g) for _, g in plan)} stories -> {len(plan)} episodes, "
        f"numbered from EP{start}\n")
    if dropped:
        print(f"[repack] DROPPED {len(dropped)} already-published story/stories:")
        for it in dropped[:12]:
            print(f"          - {it.get('author')} - {str(it.get('title'))[:64]}")
        if len(dropped) > 12:
            print(f"          ... and {len(dropped) - 12} more")
        print("")

    out_blocks: list[str] = [
        render_block(blocks[e]["header"], data.get(e) or []).rstrip("\n") for e in pinned]

    numbered: list[tuple[int, str, list[dict]]] = []
    n = start
    for key, group in plan:
        numbered.append((n, key, group))
        narr = sum(int(i.get("words") or 0) for i in group) * NAR_MIN
        est = PK.est_seconds(group)
        _target = minutes["confessions_scraped"] if key == "confessions_scraped" \
            else minutes["reddit_stories_submitted"]
        flag = ("  <- over target (one oversized story)"
                if est > _target * 60.0 * 1.15 else "")
        try:
            import video_types as _VT
            _lbl = "confessions" if key == "confessions_scraped" else _VT.type_of(key)["label"]
        except Exception:  # noqa: BLE001
            _lbl = key
        print(f"  EP{n}  {len(group):>2} stories  narration {mmss(narr):>9}  "
            f"est. total {mmss(est):>9}{flag}")
        print(f"         [{_lbl}] {', '.join(sorted({str(i.get('author') or '') for i in group}))[:80]}")
        n += 1

    # Strict alternation is enforced for production writes. A controlled migration
    # may retain a backlog of one unmatched tail only when explicitly requested.
    def _norm(kind: str) -> str:
        return "confessions_scraped" if str(kind).startswith("confessions") else "reddit_stories_submitted"

    def _kind_id(e: int) -> str:
        # Compare the THEME, not the canonical type: creepypasta and released_files
        # are different kinds and may sit next to each other in the rotation.
        return EQ.episode_theme(e) or _norm(EQ.episode_type(e))

    proposed_kinds = ([_kind_id(e) for e in pinned]
                      + [k for _, k, _ in numbered])
    if not alternation_ok(proposed_kinds):
        raise RuntimeError(f"alternation gate failed before write (only a single trailing run is allowed): {proposed_kinds}")

    for ep, key, group in numbered:
        _tm = minutes["confessions_scraped"] if key == "confessions_scraped" \
            else minutes["reddit_stories_submitted"]
        hdr = header(ep, _repack_label(key, group, _tm, today), group)
        out_blocks.append(render_block(hdr, group).rstrip("\n"))

    result = {"episodes": {ep: {"kind": k, "items": g} for ep, k, g in numbered},
              "pinned": pinned, "plan": numbered, "backup": None,
              "content_audit": content_audit,
              "dropped": [{"author": i.get("author"), "title": i.get("title"),
                           "url": i.get("url")} for i in dropped]}
    if not apply:
        print("\nDRY RUN ONLY - pass --apply to write")
        return result
    backup = write_queue(preamble, out_blocks, "repack", backlog=render_backlog(deferred),
                         content_gate_passed=True)
    result["backup"] = backup.name
    hold_tmp = hold_path.with_suffix(".json.tmp")
    hold_tmp.write_text(json.dumps(deferred, indent=2, ensure_ascii=False), encoding="utf-8")
    hold_tmp.replace(hold_path)
    pending_tmp=proof_pending_path.with_suffix(".json.tmp")
    pending_tmp.write_text(json.dumps({"built_unix":int(datetime.datetime.now().timestamp()),"items":proof_pending},indent=2,ensure_ascii=False),encoding="utf-8")
    pending_tmp.replace(proof_pending_path)
    if unproven and apply:
        audit_path = ROOT / "cache" / "unproven_removed.json"
        prior = json.loads(audit_path.read_text(encoding="utf-8")) if audit_path.exists() else {"entries": []}
        known = {str(x.get("post_id")) for x in prior.get("entries", [])}
        for it in unproven:
            mm = re.search(r"/comments/([a-z0-9]+)", str(it.get("url") or ""), re.I)
            pid = mm.group(1).lower() if mm else ""
            if pid and pid not in known:
                prior.setdefault("entries", []).append({"post_id":pid,"author":it.get("author"),"title":it.get("title"),"url":it.get("url"),"reason":"No verified comment on a Joe-authored post linking to this author's own Reddit Story","status":"removed_no_author_history","removed_utc":int(datetime.datetime.now().timestamp())})
                known.add(pid)
        tmp=audit_path.with_suffix(".json.tmp"); tmp.write_text(json.dumps(prior,indent=2,ensure_ascii=False),encoding="utf-8"); tmp.replace(audit_path)
    say(f"\n[OK] re-packed {len(plan) + len(pinned)} episodes; backup {backup.name}")
    return result


def _gh_sync(push_reason: str | None = None) -> None:
    """Best-practice data flow for the live queue website.

    The DrGekoz/drs-story-queue GitHub repo is the single source
    of truth between the Netlify site and the local pipeline:

      submissions IN:  the Netlify `submit-story` function writes
        each web submission to submissions.json in that repo (the
        site NEVER writes to the local machine).
      queue OUT:       the local pipeline writes queue.json to the
        same repo; the site reads it through the `queue` Netlify
        function.

    So before ANY repack we pull the repo (grabbing the newest
    web submissions), and after any repack that --apply'd we
    push the refreshed queue.json + submissions.json back.
    No webhook is needed: the PC polls the repo on every cron
    run and on every repack. The site polls the `queue`
    function every 2 minutes.
    """
    import subprocess
    sync = ROOT / "tools" / "queue_repo_sync.py"
    if not sync.exists():
        return
    try:
        # pull: fetch newest submissions.json (web form submissions)
        subprocess.run([sys.executable, str(sync), "pull"],
                       cwd=str(ROOT), capture_output=True, text=True,
                       timeout=300, check=False)
        if push_reason:
            subprocess.run([sys.executable, str(sync), "push", push_reason],
                           cwd=str(ROOT), capture_output=True, text=True,
                           timeout=300, check=False)
    except Exception as exc:
        print(f"[GH-SYNC] repo sync skipped: {exc}")


def cmd_repack(args) -> int:
    """CLI wrapper around do_repack: adds any --source ids first, then re-packs.

    Data-flow contract (2026-10-15): pull web submissions from the
    queue repo BEFORE packing, and push the re-packed queue back
    AFTER an --apply repack, so the live website always reflects
    both the newest submissions and the new queue state.
    """
    # ---- pull web submissions from the GH repo first ----
    _gh_sync()
    # Fold verified web submissions into this repack the same way
    # the master cron does (ingest_web_submissions --apply runs the
    # verification + canonical repack itself, so on the cron path we
    # do NOT double-run it here; a standalone manual repack uses the
    # ingest worker's output via the shared submissions.json).
    add_stories: list[dict] = []
    if args.source:
        posts = _fetch_posts(args.source)
        missing = [i for i in args.source if i not in posts]
        if missing:
            # The archive genuinely does not have these (yet). Warn and carry on
            # with the rest rather than failing the whole re-pack - the sweep runs
            # daily and will pick an unindexed post up on a later pass.
            print(f"[WARN] archive has no post for {len(missing)} id(s), skipped: {missing}")
        clashes = [i for i in args.source if i in _published_ids()]
        if clashes:
            # Already published. do_repack drops these anyway, so warn rather than
            # failing the batch - one stale id must not cost us every other story.
            print(f"[WARN] already published, will be dropped: {clashes}")
            args.source = [i for i in args.source if i not in clashes]
            posts = {k: v for k, v in posts.items() if k not in clashes}
        existing = episode_queue.load()
        have = {str(i.get("url") or "")
                for items in existing.values() for i in items}
        for pid in args.source:
            r = posts[pid]
            url = _post_url(r, pid)
            if url in have:
                continue
            add_stories.extend(order_episode_parts([{
                "author": r.get("author", ""), "title": r.get("title", "").strip(),
                "url": url, "words": _post_words(r),
                "posted": int(r.get("created_utc") or 0)}]))
            have.add(url)
    add_conf: list[dict] = []
    if getattr(args, "confessions_source", None):
        posts = _fetch_posts(args.confessions_source)
        missing = [i for i in args.confessions_source if i not in posts]
        if missing:
            print(f"[WARN] archive has no post for {len(missing)} id(s), skipped: {missing}")
        for pid in args.confessions_source:
            r = posts.get(pid)
            if not r:
                continue
            add_conf.append({"author": r.get("author", ""),
                             "title": (r.get("title", "") or "").strip(),
                             "url": _post_url(r, pid), "words": _post_words(r)})
    do_repack(stories_minutes=args.stories_minutes,
              confessions_minutes=args.confessions_minutes,
              start_episode=args.start_episode,
              add_story_items=add_stories or None,
              add_confession_items=add_conf or None,
              apply=args.apply)
    # ---- push the re-packed queue to the GH repo ----
    if args.apply:
        _gh_sync(push_reason="queue repacked - queue.json updated")
        # also refresh the web export (queue.json content) so the
        # push carries the newest queue shape
        try:
            import subprocess as _sp
            export = ROOT / "python" / "queue_web_export.py"
            _sp.run([sys.executable, str(export)], cwd=str(ROOT),
                    capture_output=True, text=True, timeout=180, check=False)
            _gh_sync(push_reason="queue repacked - queue.json updated")
        except Exception as exc:
            print(f"[GH-SYNC] export refresh skipped: {exc}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("status", help="audit every queue representation")
    p.add_argument("--json", action="store_true")
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser("sync", help="regenerate derived files (published log, status)")
    p.add_argument("--apply", action="store_true")
    p.set_defaults(fn=cmd_sync)

    p = sub.add_parser("purge-published", help="drop published episodes from the queue")
    p.add_argument("--episode", type=int, help="restrict removal to this episode")
    p.add_argument("--apply", action="store_true")
    p.set_defaults(fn=cmd_purge_published)

    p = sub.add_parser("add-episode", help="append one episode block")
    p.add_argument("--number", type=int, required=True)
    p.add_argument("--label", required=True)
    p.add_argument("--source", action="append", required=True,
                   help="Reddit post id (repeatable, in reading order)")
    p.add_argument("--apply", action="store_true")
    p.set_defaults(fn=cmd_add_episode)

    p = sub.add_parser("add-source", help="add source(s) to an episode already queued")
    p.add_argument("--episode", type=int, required=True)
    p.add_argument("--source", action="append", required=True,
                   help="Reddit post id (repeatable)")
    p.add_argument("--label", help="override the episode's [label] tail")
    p.add_argument("--apply", action="store_true")
    p.set_defaults(fn=cmd_add_source)

    p = sub.add_parser("remove-source", help="remove source(s) from a queued episode")
    p.add_argument("--episode", type=int, required=True)
    p.add_argument("--source", action="append", required=True,
                   help="Reddit post id (repeatable)")
    p.add_argument("--label", help="override the episode's [label] tail")
    p.add_argument("--apply", action="store_true")
    p.set_defaults(fn=cmd_remove_source)

    p = sub.add_parser("repack", help="re-pack unproduced episodes to ~60m (~120m confessions)")
    p.add_argument("--stories-minutes", type=int, default=60)
    p.add_argument("--confessions-minutes", type=int, default=120)
    p.add_argument("--start-episode", type=int, default=None,
                   help="first episode number to write (default: after the last published/pinned)")
    p.add_argument("--source", action="append", default=[],
                   help="Reddit post id to ADD then re-pack (repeatable)")
    p.add_argument("--confessions-source", action="append", default=[],
                   help="Reddit post id to add to the CONFESSIONS pool then re-pack (repeatable)")
    p.add_argument("--apply", action="store_true")
    p.set_defaults(fn=cmd_repack)

    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
