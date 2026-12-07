"""Re-encode an episode's finished MP4 with the Crayon Lore compression profile.

Why this exists: the final music mix stream-copies the video, so whatever
bitrate each piece was rendered at survives into the upload. The Synctoon
character segments come out of their Remotion effects pass at roughly 11 Mbps
against the profile's ~3.9, and they are a large slice of every episode, so the
finished file is far bigger than it needs to be and the upload crawls.

This runs one clean pass over the assembled MP4 using the profile the skill
mandates:

    hevc_nvenc -preset p7 -rc vbr -cq 28 -b:v 0 -pix_fmt yuv420p
    aac 192k 48kHz stereo  +faststart

The original is moved aside rather than deleted.

    python python/compress_final_crayon_method.py --episode episodes/episode_015
    python python/compress_final_crayon_method.py --episode episodes/episode_015 --dry-run
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]

PROFILE = {
    "video_codec": "hevc_nvenc",
    "preset": "p7",
    "rate_control": "vbr",
    "cq": 28,
    "bitrate": 0,
    "pix_fmt": "yuv420p",
    "audio_codec": "aac",
    "audio_bitrate": "192k",
    "audio_rate": 48000,
    "channels": 2,
    "movflags": "+faststart",
}


def duration(path: Path) -> float:
    out = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration",
                          "-of", "csv=p=0", str(path)], capture_output=True, text=True).stdout.strip()
    return float(out) if out else 0.0


def probe(path: Path) -> dict:
    out = subprocess.run([FFPROBE, "-v", "error", "-show_entries",
                          "format=duration,size,bit_rate",
                          "-show_entries", "stream=codec_type,codec_name,width,height",
                          "-of", "json", str(path)], capture_output=True, text=True).stdout
    return json.loads(out or "{}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--keep-backup", action="store_true", default=True)
    args = ap.parse_args()

    ep = Path(args.episode)
    if not ep.is_absolute():
        ep = (ROOT / ep).resolve()
    final = ep / f"{ep.name}_final.mp4"
    if not final.exists():
        raise SystemExit(f"no finished render at {final}")

    before = probe(final)
    bsize = int(before.get("format", {}).get("size") or final.stat().st_size)
    bdur = float(before.get("format", {}).get("duration") or 0)
    bbr = bsize * 8 / bdur / 1e6 if bdur else 0
    print(json.dumps({"stage": "before", "file": final.name,
                      "MB": round(bsize / 1048576, 1), "seconds": round(bdur, 2),
                      "Mbps": round(bbr, 2)}, indent=2), flush=True)

    if args.dry_run:
        print(json.dumps({"dry_run": True, "profile": PROFILE}, indent=2))
        return 0

    backup = ep / f"{ep.name}_final.pre_compression.mp4"
    work = ep / f"{ep.name}_final.compressing.mp4"
    if work.exists():
        work.unlink()

    cmd = [FFMPEG, "-y", "-v", "error", "-stats", "-i", str(final),
           "-c:v", PROFILE["video_codec"], "-preset", PROFILE["preset"],
           "-rc", PROFILE["rate_control"], "-cq", str(PROFILE["cq"]),
           "-b:v", str(PROFILE["bitrate"]), "-pix_fmt", PROFILE["pix_fmt"],
           "-c:a", PROFILE["audio_codec"], "-b:a", PROFILE["audio_bitrate"],
           "-ar", str(PROFILE["audio_rate"]), "-ac", str(PROFILE["channels"]),
           "-movflags", PROFILE["movflags"], str(work)]
    print("[COMPRESS] " + " ".join(cmd), flush=True)
    rc = subprocess.run(cmd).returncode
    if rc != 0 or not work.exists() or work.stat().st_size < 10000:
        raise SystemExit(f"compression failed (rc={rc})")

    after = probe(work)
    adur = float(after.get("format", {}).get("duration") or 0)
    asize = int(after.get("format", {}).get("size") or work.stat().st_size)
    if abs(adur - bdur) > 1.0:
        raise SystemExit(f"duration changed {bdur:.2f}s -> {adur:.2f}s; refusing to replace")

    # Full decode before it is allowed to become the published artefact.
    dec = subprocess.run([FFMPEG, "-v", "error", "-i", str(work), "-f", "null", "-"]).returncode
    if dec != 0:
        raise SystemExit("compressed file failed a full decode")

    if backup.exists():
        backup.unlink()
    final.rename(backup)
    work.rename(final)
    abr = asize * 8 / adur / 1e6 if adur else 0
    report = {
        "stage": "after", "file": final.name,
        "before_mb": round(bsize / 1048576, 1), "after_mb": round(asize / 1048576, 1),
        "saved_mb": round((bsize - asize) / 1048576, 1),
        "saved_pct": round(100 * (1 - asize / max(1, bsize)), 1),
        "before_mbps": round(bbr, 2), "after_mbps": round(abr, 2),
        "seconds": round(adur, 2), "profile": PROFILE,
        "backup": backup.name, "full_decode": "ok",
    }
    (ep / "compression_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
