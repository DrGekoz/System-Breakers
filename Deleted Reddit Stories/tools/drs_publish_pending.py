"""Publish every rendered-but-unpublished Deleted Reddit Stories episode.

BLOCKED until YouTube auth is restored (2026-10-02: the refresh tokens for both
~/.youtube-upload-credentials.json and ~/.youtube-upload-credentials-cp.json
return invalid_grant - the grant itself was revoked, so no unattended path
exists).

Once Joe re-auths with one command, this uploads every finished episode that
has no youtube_upload_result.json, in numeric order, and announces each to both
Discord channels. It is safe to re-run: an episode that already has a result
file is skipped, so a partial run never double-publishes.

    python "F:/aaaaaVIBECODING/System Breakers/youtube_reauth.py" --channel split-node

    python tools/drs_publish_pending.py
    python tools/drs_publish_pending.py --from 20
"""
from __future__ import annotations

import argparse, json, subprocess, sys, time
from pathlib import Path

ROOT = Path(r"F:\aaaaaVIBECODING\System Breakers\Deleted Reddit Stories")
# Add python/ once at import: both ffmpeg_tools and upload_episode_canonical
# live there, and this script lives in tools/.
if str(ROOT / "python") not in sys.path:
    sys.path.insert(0, str(ROOT / "python"))
from ffmpeg_tools import FFPROBE  # noqa: E402

PY = Path(r"C:\Users\josep\AppData\Local\Programs\Python\Python311\python.exe")
if not PY.exists():
    PY = Path(sys.executable)


def auth_ok() -> bool:
    """True only when the credentials can actually mint an access token."""
    try:
        import upload_episode_canonical as up
        from google.auth.transport.requests import Request
        c = up._creds()
        c.refresh(Request())
        return bool(c.token)
    except Exception as exc:
        print(f"[AUTH] not usable: {type(exc).__name__}: {str(exc)[:140]}", file=sys.stderr)
        return False


def rendered(ep: Path) -> bool:
    mp4 = ep / f"{ep.name}_final.mp4"
    if not mp4.exists() or mp4.stat().st_size < 100_000_000:
        return False
    # A valid container: duration must probe.
    r = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration",
                        "-of", "default=nw=1:nk=1", str(mp4)],
                       capture_output=True, text=True)
    try:
        return float(r.stdout.strip()) > 60
    except ValueError:
        return False


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="start", type=int, default=18)
    ap.add_argument("--to", dest="end", type=int, default=33)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    pending = []
    for n in range(args.start, args.end + 1):
        ep = ROOT / "episodes" / f"episode_{n:03d}"
        if not ep.is_dir():
            continue
        if (ep / "youtube_upload_result.json").exists():
            continue          # already published
        if rendered(ep):
            pending.append((n, ep))

    print(f"rendered but not published: {[n for n, _ in pending] or 'none'}")
    if not pending:
        return 0
    if args.dry_run:
        return 0
    if not auth_ok():
        print("\nBLOCKED: YouTube credentials are revoked.", file=sys.stderr)
        print("Re-auth with:", file=sys.stderr)
        print('  python "F:/aaaaaVIBECODING/System Breakers/youtube_reauth.py" '
              "--channel split-node\n", file=sys.stderr)
        return 3

    published = []
    for n, ep in pending:
        print(f"\n===== publishing episode_{n:03d} =====", flush=True)
        # captions first if missing - the uploader only attaches what exists
        if not (ep / "captions.srt").exists():
            subprocess.run([str(PY), str(ROOT / "python" / "build_captions.py"),
                            "--episode", str(ep)], cwd=str(ROOT), check=False)
        for script in ("description_builder.py", "upload_episode_canonical.py",
                       "announce_discord.py"):
            print(f"--- {script}", flush=True)
            r = subprocess.run([str(PY), str(ROOT / "python" / script),
                                "--episode", str(ep)], cwd=str(ROOT))
            if r.returncode != 0:
                print(f"[FAIL] {script} exit {r.returncode} on ep{n}", file=sys.stderr)
                break
            time.sleep(5)   # never run two large uploads back to back
        if (ep / "youtube_upload_result.json").exists():
            res = json.loads((ep / "youtube_upload_result.json").read_text(encoding="utf-8"))
            published.append((n, res.get("url")))
            print(f"[OK] ep{n}: {res.get('url')} captions={bool(res.get('caption_id'))}")
    print(f"\npublished: {published}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())