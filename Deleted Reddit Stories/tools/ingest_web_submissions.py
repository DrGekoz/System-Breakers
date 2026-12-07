#!/usr/bin/env python3
"""Pull pending WEB submissions (submitted through the Netlify site) into the
canonical DRS queue.

Flow:
  1. Read web-export/submissions.json (written by the Netlify function into
     the DrGekoz/drs-story-queue repo, pulled here by pull_queue_repo.py).
  2. For every pending submission, verify each Reddit post id against Arctic
     Shift: the post must exist, be a real story post (300+ words), and the
     author of every part must match the submitting username. Multipart
     submissions are verified atomically - if ANY part fails, the whole
     submission stays pending/rejected, nothing is queued (Joe's atomic rule).
  3. Verified parts are passed to `queue_admin.py repack --apply --source <id>`
     in part order, so every existing queue rule applies: series atomicity,
     theme classification, alternation/round-robin, dedupe, published-ledger
     purge, proof requirements.
  4. Update the submission record: status queued + episode number (read back
     from the queue), or rejected with the reason.
  5. Re-export queue.json for the website.

Idempotent: only `pending` submissions are processed; queued/rejected records
are never re-processed unless --retry-rejected is given.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = ROOT / "python"
EXPORT_DIR = ROOT / "web-export"
sys.path.insert(0, str(PY))

API = "https://arctic-shift.photon-reddit.com/api"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36")
MIN_WORDS = 300
MAX_PARTS = 50

import urllib.parse  # noqa: E402
import urllib.request  # noqa: E402


def log(msg: str) -> None:
    print(f"[web-ingest] {msg}", flush=True)


def http_json(url: str, retries: int = 3, delay: float = 3.0):
    for i in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=60) as r:
                return json.loads(r.read().decode("utf-8"))
        except Exception as e:
            if i == retries - 1:
                log(f"  http fail {url[:70]}: {str(e)[:90]}")
                return None
            time.sleep(delay * (i + 1))
    return None


def fetch_posts(ids: list[str]) -> dict[str, dict]:
    posts = {}
    for i in range(0, len(ids), 100):
        chunk = ids[i:i + 100]
        d = http_json(f"{API}/posts/ids?ids={','.join(chunk)}")
        data = (d.get("data", d) if isinstance(d, dict) else d) or []
        for p in data:
            posts[str(p.get("id", "")).lower()] = p
        time.sleep(1.5)
    return posts


def word_count(text: str) -> int:
    return len(re.sub(r"https?://\S+", " ", str(text or "")).split())


def episode_for_post(pid: str) -> int | None:
    """Which queued episode contains this post id (read from the canonical queue)."""
    import episode_queue as EQ
    q = EQ.load()
    for ep, items in sorted(q.items()):
        for it in items:
            m = re.search(r"/comments/([^/?#]+)", str(it.get("url") or ""), re.I)
            if m and m.group(1).lower() == pid:
                return int(ep)
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--apply", action="store_true",
                    help="actually repack + update records (default: dry-run)")
    ap.add_argument("--retry-rejected", action="store_true",
                    help="re-process previously rejected submissions too")
    args = ap.parse_args()

    sub_file = EXPORT_DIR / "submissions.json"
    if not sub_file.exists():
        log("no submissions file yet (nothing submitted through the website)")
        return 0
    store = json.loads(sub_file.read_text(encoding="utf-8"))
    subs = store.get("submissions", [])
    if not subs:
        log("no web submissions on record")
        return 0

    pending = [s for s in subs
               if s.get("status") == "pending"
               or (args.retry_rejected and s.get("status") == "rejected")]
    if not pending:
        log("no pending submissions")
        return 0

    all_ids = [l["id"] for s in pending for l in s.get("links", []) if l.get("id")]
    posts = fetch_posts(all_ids)

    changed = False
    for sub in pending:
        sid = sub.get("submission_id")
        links = sub.get("links", [])
        user = str(sub.get("username") or "").strip().casefold()
        issues = []
        verified = []
        # ATOMIC: every part must verify before anything is queued.
        for l in links:
            pid = str(l.get("id") or "").lower()
            post = posts.get(pid)
            if not post:
                issues.append(f"part {l.get('part')}: Reddit post not found (may not be indexed yet)")
                continue
            author = str(post.get("author") or "").strip().casefold()
            if author != user:
                issues.append(
                    f"part {l.get('part')}: post author u/{post.get('author')} does not match submitting user u/{sub.get('username')}")
                continue
            words = word_count(post.get("selftext") or "")
            if words < MIN_WORDS:
                issues.append(f"part {l.get('part')}: only ~{words} words (stories need 300+)")
                continue
            verified.append((pid, post))

        if issues:
            sub["status"] = "rejected"
            sub["reason"] = "; ".join(issues)[:400]
            log(f"{sid}: REJECTED - {sub['reason'][:160]}")
            changed = True
            continue

        if not verified:
            sub["status"] = "rejected"
            sub["reason"] = "no verifiable parts"
            changed = True
            continue

        if not args.apply:
            log(f"{sid}: dry-run OK ({len(verified)} part(s) by u/{sub.get('username')}) - would repack")
            continue

        # Feed the canonical repacker in part order.
        # (cmd_repack pulls the newest web submissions from the
        # queue repo first and pushes the refreshed queue back
        # after the --apply repack, so the live site stays
        # current without a redeploy.)
        cmd = [sys.executable, str(PY / "queue_admin.py"), "repack", "--apply"]
        for pid, _post in verified:
            cmd += ["--source", pid]
        log(f"{sid}: repacking with {len(verified)} part(s) in order")
        r = subprocess.run(cmd, capture_output=True, text=True, cwd=str(ROOT))
        out = (r.stdout or "") + (r.stderr or "")
        if r.returncode != 0:
            log(f"{sid}: repack FAILED rc={r.returncode}: {out.strip()[-300:]}")
            sub["status"] = "rejected"
            sub["reason"] = "queue repack failed; will be retried on the next pass"
            # flip back to pending so the next run retries the repack
            sub["status"] = "pending"
            changed = True
            continue

        # Read back the episode each part landed in (series parts share one).
        eps = {episode_for_post(pid) for pid, _ in verified}
        eps.discard(None)
        sub["status"] = "queued"
        sub["episode_number"] = max(eps) if eps else None
        sub["queued_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        log(f"{sid}: QUEUED in episode {sub['episode_number']}")
        changed = True

    if changed:
        tmp = sub_file.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(store, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(sub_file)

    # Always refresh the website export after ingestion, then
    # push BOTH queue.json (the live queue) and submissions.json
    # (statuses: queued + episode numbers) to the GH repo so the
    # site reflects the repack.
    if args.apply:
        subprocess.run([sys.executable, str(PY / "queue_web_export.py")],
                       cwd=str(ROOT), capture_output=True, text=True)
        subprocess.run([sys.executable, str(ROOT / "tools" / "queue_repo_sync.py"),
                        "push", "web submissions ingested + queue repacked"],
                       cwd=str(ROOT), capture_output=True, text=True)
        log("queue.json + submissions.json pushed to the queue repo")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
