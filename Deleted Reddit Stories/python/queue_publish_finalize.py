"""Finalize a published episode: log, purge, ledger, exports, website push.

This is the step that used to be done by hand after every upload, and the
reason a finished episode could sit in the live queue with a stale
``production_status`` failure while the site's completed list never saw it.

Every stage is idempotent: re-running on an already-finalized episode changes
nothing and still exits 0. The module verifies the end state and exits non-zero
if the episode is not fully reflected, so a silent partial finalize (the old
failure mode) is impossible.

CLI:
    python python/queue_publish_finalize.py --episode 32
    python python/queue_publish_finalize.py --episode 32 --no-push --json
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
PY = ROOT / "python"
TOOLS = ROOT / "tools"
if str(PY) not in sys.path:
    sys.path.insert(0, str(PY))


class FinalizeError(RuntimeError):
    pass


def episode_dir(number: int) -> Path:
    return ROOT / "episodes" / f"episode_{int(number):03d}"


def _run(cmd: list[str], label: str, timeout: int = 900) -> dict:
    """Run one stage; any non-zero exit aborts the finalize."""
    done = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=timeout)
    out = ((done.stdout or "") + (done.stderr or "")).strip()
    if done.returncode != 0:
        raise FinalizeError(f"{label} failed rc={done.returncode}: {out[-700:]}")
    return {"stage": label, "rc": done.returncode, "tail": out[-400:]}


def upload_receipt(number: int) -> dict:
    path = episode_dir(number) / "youtube_upload_result.json"
    if not path.is_file():
        raise FinalizeError(f"no upload receipt at {path}; refusing to finalize an unpublished episode")
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - surfaced with context
        raise FinalizeError(f"upload receipt unreadable ({path}): {exc}") from exc
    if not receipt.get("video_id"):
        raise FinalizeError(f"upload receipt has no video_id ({path})")
    return receipt


def verify(number: int, video_id: str) -> dict:
    """Assert the episode is reflected in the exported queue + completed list."""
    completed_path = ROOT / "web-export" / "completed_episodes.json"
    queue_path = ROOT / "web-export" / "queue.json"
    for path in (completed_path, queue_path):
        if not path.is_file():
            raise FinalizeError(f"missing export {path}")
    completed = json.loads(completed_path.read_text(encoding="utf-8"))
    queue = json.loads(queue_path.read_text(encoding="utf-8"))

    rows = [e for e in completed.get("episodes") or [] if e.get("youtube_id") == video_id]
    if not rows:
        raise FinalizeError(
            f"episode {number} ({video_id}) is absent from completed_episodes.json - "
            "the channel description probably carries no parseable SOURCE STORIES block")
    row = rows[0]
    stories = row.get("stories") or []
    if not stories:
        raise FinalizeError(
            f"episode {number} ({video_id}) is listed with 0 stories; the description's "
            "SOURCE STORIES block did not resolve any author credits")
    if str(row.get("number")) != str(int(number)):
        raise FinalizeError(
            f"episode {number} is listed as number {row.get('number')} in the completed list")
    if not row.get("title"):
        raise FinalizeError(f"episode {number} is listed with an empty title")

    live = queue.get("episodes") or []
    if any(str(e.get("number")) == str(int(number)) for e in live):
        raise FinalizeError(f"episode {number} is still present in the live queue after purge")
    last = queue.get("last_published_episode")
    if last is None or int(last) < int(number):
        raise FinalizeError(
            f"queue last_published_episode={last!r} < {number}; the site would show a stale "
            "last published episode")
    return {"completed_rows": len(completed.get("episodes") or []),
            "stories": len(stories), "live_episodes": len(live), "last_published": last}


def finalize(number: int, push: bool = True, quiet: bool = False) -> dict:
    number = int(number)
    receipt = upload_receipt(number)
    video_id = str(receipt["video_id"])
    steps: list[dict] = []

    # 1. Published log from per-episode receipts (authoritative EP -> video map).
    steps.append(_run([sys.executable, str(PY / "queue_admin.py"), "sync", "--apply"],
                      "published log sync"))

    # 2. Episode state, so last_published and the queue preamble agree.
    import episode_state as ES  # local import: PY on sys.path

    before = ES.state(number)
    if before != ES.PUBLISHED:
        ES.stamp_published(number, "publish-finalize")
    steps.append({"stage": "episode state", "state_before": before, "state_after": ES.state(number)})

    # 3. Drop it from the live queue (idempotent: no-op when already purged).
    steps.append(_run([sys.executable, str(PY / "queue_admin.py"), "purge-published", "--apply"],
                      "purge published from queue"))

    # 4. Rebuild the story ledger from the channel's own descriptions.
    steps.append(_run([sys.executable, str(PY / "published_stories.py"), "--build"],
                      "story ledger build"))

    # 5. Regenerate the site exports (this also refreshes ledger + log itself).
    steps.append(_run([sys.executable, str(PY / "queue_web_export.py"), "--refresh-sources"],
                      "web export"))

    # 6. Prove the exports actually contain the episode before publishing them.
    verification = verify(number, video_id)
    steps.append({"stage": "verify", **verification})

    # 7. Push the site snapshot last, so a failed push leaves a resumable job.
    if push:
        steps.append(_run([sys.executable, str(TOOLS / "queue_repo_sync.py"), "push",
                           f"EP{number:03d} publish finalize"], "repo push"))
        # Read the pushed files back out of GitHub main: a clean worktree is not
        # proof the remote has them.
        steps.append(_run([sys.executable, str(TOOLS / "queue_repo_sync.py"), "verify"],
                          "push verify (GitHub read-back)"))
    else:
        steps.append({"stage": "repo push", "skipped": True})

    result = {"episode": number, "video_id": video_id, "ok": True, "steps": steps}
    (episode_dir(number) / "queue_finalize_result.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if not quiet:
        print(f"[finalize] EP{number:03d} ok: {verification['stories']} stories, "
              f"{verification['live_episodes']} live episodes, last published "
              f"{verification['last_published']}, push={'yes' if push else 'no'}", flush=True)
    return result


def main() -> int:
    ap = argparse.ArgumentParser(description="Finalize a published episode (queue, ledger, site).")
    ap.add_argument("--episode", type=int, required=True)
    ap.add_argument("--no-push", action="store_true", help="skip the GitHub site push")
    ap.add_argument("--json", action="store_true", help="print the result as JSON")
    args = ap.parse_args()
    try:
        result = finalize(args.episode, push=not args.no_push, quiet=args.json)
    except FinalizeError as exc:
        if args.json:
            print(json.dumps({"episode": args.episode, "ok": False, "error": str(exc)}, indent=2))
        else:
            print(f"[finalize] FAILED: {exc}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
