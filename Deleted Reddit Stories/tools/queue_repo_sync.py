#!/usr/bin/env python3
"""Sync the DrGekoz/drs-story-queue GitHub repo.

The repo is the website's live database:
  * queue.json    - the live queue the website fetches (pushed here)
  * submissions.json - web submissions written by the Netlify function (pulled here)

Usage:
  python pull_queue_repo.py    # git pull only (get fresh web submissions)
  python push_queue_repo.py    # commit + push web-export/queue.json
  python sync_queue_repo.py    # pull, ingest web submissions, export, push

Everything goes through the gh CLI (already authenticated as DrGekoz), so no
token handling lives in this script. A bare `git` clone lives in web/repo/.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REPO_URL = "https://github.com/DrGekoz/drs-story-queue.git"
CLONE = ROOT / "web" / "repo"
EXPORT_DIR = ROOT / "web-export"


def sh(args: list[str], cwd: Path | None = None, check: bool = True) -> str:
    r = subprocess.run(args, cwd=str(cwd or ROOT), capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"command failed (rc={r.returncode}): {' '.join(args)}\n"
                           f"{(r.stderr or r.stdout).strip()[-800:]}")
    return (r.stdout or "") + (r.stderr or "")


def ensure_clone() -> None:
    if (CLONE / ".git").exists():
        return
    CLONE.parent.mkdir(parents=True, exist_ok=True)
    sh(["git", "clone", REPO_URL, str(CLONE)])
    # gh auth sets up the credential helper for https remotes.
    sh(["git", "config", "user.name", "DrGekoz"], cwd=CLONE, check=False)
    sh(["git", "config", "user.email", "ads.doctor.melbourne@gmail.com"], cwd=CLONE, check=False)


def pull() -> None:
    ensure_clone()
    out = sh(["git", "pull", "--ff-only"], cwd=CLONE)
    print("[queue-repo] pull: " + " ".join(out.split())[:200])
    # Copy fresh submissions into the export dir (the ingest worker reads it).
    src = CLONE / "submissions.json"
    if src.exists():
        dst = EXPORT_DIR / "submissions.json"
        EXPORT_DIR.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(src.read_bytes())
        print("[queue-repo] submissions.json refreshed")


_VOLATILE_KEYS = {"updated_at", "synced_at", "built_utc", "generated_at", "updated"}


def _stable(obj):
    """Strip volatile timestamps so a no-op finalize produces no commit."""
    if isinstance(obj, dict):
        return {k: _stable(v) for k, v in obj.items() if k not in _VOLATILE_KEYS}
    if isinstance(obj, list):
        return [_stable(v) for v in obj]
    return obj


def _unchanged(dest: Path, new_bytes: bytes) -> bool:
    """True when the exported file matches the repo copy ignoring timestamps."""
    if not dest.is_file():
        return False
    try:
        import json as _json
        return _stable(_json.loads(dest.read_text(encoding="utf-8"))) == \
            _stable(_json.loads(new_bytes.decode("utf-8")))
    except Exception:  # noqa: BLE001 - fall back to a byte comparison
        return dest.read_bytes() == new_bytes


def push(message: str = "queue update (auto)") -> None:
    ensure_clone()
    # Refresh repo copies of the export files. queue.json is
    # the live queue; completed_episodes.json is the
    # published-episode ledger (episode data, story links,
    # authors, YouTube URL/id) the site reads live.
    names = []
    for name in ("queue.json", "submissions.json", "completed_episodes.json"):
        src = EXPORT_DIR / name
        if not src.is_file():
            continue
        payload = src.read_bytes()
        # Rewriting an identical payload (bar timestamps) would still produce a
        # commit, so a re-run of publish-finalize would spam the repo.
        if not _unchanged(CLONE / name, payload):
            (CLONE / name).write_bytes(payload)
            names.append(name)
    if not names:
        print("[queue-repo] push: exports unchanged; nothing to commit", flush=True)
        names = [n for n in ("queue.json", "submissions.json", "completed_episodes.json")
                 if (CLONE / n).is_file()]
    if not names:
        raise RuntimeError("No exported queue files to push")
    status = sh(["git", "status", "--porcelain", "--", *names], cwd=CLONE).strip()
    if status:
        sh(["git", "add", "--", *names], cwd=CLONE)
        sh(["git", "commit", "-m", message, "--", *names], cwd=CLONE)
    # A prior attempt may have committed but failed the push. A clean worktree
    # is not proof the remote has the commit.
    out = sh(["git", "push", "origin", "HEAD:refs/heads/main"], cwd=CLONE)
    print("[queue-repo] push: " + " ".join(out.split())[:200])


def verify_snapshot() -> None:
    sh(["git", "fetch", "--no-tags", "origin", "refs/heads/main"], cwd=CLONE)
    import json
    for name in ("queue.json", "completed_episodes.json"):
        remote = subprocess.run(["git", "show", f"FETCH_HEAD:{name}"], cwd=CLONE,
                                capture_output=True, check=True).stdout
        expected = (EXPORT_DIR / name).read_bytes()
        # Compare semantically with the same volatile-key stripping `push` uses:
        # an export whose only change is `updated_at` is intentionally not
        # committed, so a byte comparison would report a false mismatch.
        if _stable(json.loads(remote)) != _stable(json.loads(expected)):
            raise RuntimeError(f"GitHub main read-back differs from the exported {name}")
    print("[queue-repo] read back queue and completed ledger from GitHub main")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "sync"
    if mode == "pull":
        pull()
    elif mode == "push":
        push(sys.argv[2] if len(sys.argv) > 2 else "queue update (auto)")
    elif mode == "verify":
        verify_snapshot()
    else:
        pull()
        print("[queue-repo] sync complete (run ingest_web_submissions.py next)")
