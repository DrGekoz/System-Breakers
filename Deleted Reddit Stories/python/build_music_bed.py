"""Build the long cached music bed used under every episode.

The bed is one long, gapless ambient mix assembled only from the original
ACE-Step 1.5 WAVs listed in `cache/music/original/library.json`. Episodes never
loop a single short track (that was audibly obvious);
`render_episode_chunked._select_music_bed()` accepts the resulting bed only when
its provenance confirms the ACE-Step original-only library.

    python python/build_music_bed.py                 # build cache/music/music_bed_2h.mp3
    python python/build_music_bed.py --target-minutes 120 --list

Tracks are excluded via `cache/music/music_bed_exclude.json` (a list of file
names). Anything excluded here is also refused by the selector, so a banned track
cannot sneak back in through a stale bed.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess, sys
from pathlib import Path

HERE = Path(__file__).resolve()
if str(HERE.parent) not in sys.path:
    sys.path.insert(0, str(HERE.parent))
# Absolute ffmpeg/ffprobe paths - a bare name resolves through PATH, which a
# detached or service launch does not have (that was the ep16 WinError 2).
from ffmpeg_tools import FFMPEG, FFPROBE  # noqa: E402
ROOT = HERE.parents[1]
MUSIC = ROOT / "cache" / "music"
EXCLUDE = MUSIC / "music_bed_exclude.json"
BED_NAME = "music_bed_2h.mp3"
CYCLE_NAME = "music_cycle.wav"
# Joe, 2026-10-08: 5 s crossfades between tracks, and every track in
# the bed must be at least 2 minutes so the loop never feels like a
# short track repeating. A library track shorter than this is rejected
# at pool() time, not silently accepted.
CROSSFADE = 5.0
MIN_TRACK_SECONDS = 120.0


def duration(path: Path) -> float:
    try:
        out = subprocess.run([FFPROBE, "-v", "error", "-show_entries",
                              "format=duration", "-of", "csv=p=0", str(path)],
                             capture_output=True, text=True).stdout.strip()
        return float(out)
    except Exception:
        return 0.0


def excluded_names() -> list[str]:
    if not EXCLUDE.exists():
        return []
    try:
        data = json.loads(EXCLUDE.read_text(encoding="utf-8"))
    except Exception:
        return []
    if isinstance(data, dict):
        data = data.get("exclude") or []
    return [str(x).strip() for x in data if str(x).strip()]


def pool() -> list[Path]:
    """Return only validated original ACE-Step source tracks.

    The old top-level MP3 pool is intentionally ignored. This prevents a
    downloaded or retired file from silently re-entering a new bed.
    """
    library = MUSIC / "original" / "library.json"
    if not library.exists():
        return []
    try:
        data = json.loads(library.read_text(encoding="utf-8"))
    except Exception:
        return []
    if (data.get("backend") != "ace-step-1.5"
            or not data.get("original_text_prompts_only")
            or data.get("legacy_audio_allowed", True)):
        return []
    banned = {n.casefold() for n in excluded_names()}
    out: list[Path] = []
    for item in data.get("tracks") or []:
        try:
            p = Path(item["path"])
            if not p.is_absolute():
                p = MUSIC / "original" / p.name
            p = p.resolve()
            original_root = (MUSIC / "original").resolve()
            if original_root not in p.parents or p.name.casefold() in banned:
                continue
            if p.suffix.casefold() != ".wav" or duration(p) < MIN_TRACK_SECONDS:
                continue
            out.append(p)
        except Exception:
            continue
    return sorted(set(out), key=lambda p: p.name.casefold())


def peak_gain_db(path: Path) -> float:
    """Gain in dB that lifts this track's measured peak to exactly 0 dBFS.

    Returns 0.0 when the track already peaks at 0 dBFS or above, and a small
    negative gain never reduces a track - normalisation only ever raises.
    """
    r = subprocess.run([FFMPEG, "-hide_banner", "-i", str(path), "-af",
                        "volumedetect", "-f", "null", "NUL"],
                       capture_output=True, text=True)
    m = re.search(r"max_volume:\s*(-?[\d.]+)\s*dB", r.stderr or "")
    if not m:
        return 0.0
    return max(0.0, -float(m.group(1)))


def build_cycle(tracks: list[Path], out: Path) -> Path:
    """Join every track with short crossfades so the seams are inaudible.

    Every SOURCE track is peak-normalised to exactly 0 dBFS BEFORE it is
    concatenated (Joe, 2026-10-04). The raw pool tracks sit anywhere between
    -0.1 and -6 dBFS, so a straight concat lets the loudest track dominate the
    bed and the quiet ones disappear. Normalising first makes the crossfades
    equal-weight and gives the bed a known 0 dBFS reference that the final mix
    ducks from with predictable levels.

    This is PEAK normalisation, not loudnorm/R128: loudnorm targets an
    integrated LUFS figure (-16 by default), which is NOT 0 dBFS.
    """
    if len(tracks) == 1:
        subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(tracks[0]),
                        "-af", f"volume={peak_gain_db(tracks[0]):.4f}dB",
                        "-ar", "48000", "-ac", "2",
                        "-c:a", "pcm_s24le", str(out)], check=True)
        return out
    cmd = [FFMPEG, "-y", "-v", "error"]
    for t in tracks:
        cmd += ["-i", str(t)]
    parts = []
    for i, t in enumerate(tracks):
        gain = peak_gain_db(t)
        parts.append(
            f"[{i}:a]volume={gain:.4f}dB,aresample=48000,"
            f"aformat=sample_fmts=s32:channel_layouts=stereo[t{i}]"
        )
    prev = "[t0]"
    for i in range(1, len(tracks)):
        label = f"[a{i}]"
        parts.append(f"{prev}[t{i}]acrossfade=d={CROSSFADE}:c1=tri:c2=tri{label}")
        prev = label
    cmd += ["-filter_complex", ";".join(parts), "-map", prev,
            "-c:a", "pcm_s24le", "-ar", "48000", "-ac", "2", str(out)]
    subprocess.run(cmd, check=True)
    return out


def build_bed(cycle: Path, target_s: float, out: Path) -> Path:
    """Repeat the cycle with crossfades until it covers target_s, then trim.

    The bed is written as a high-bitrate MP3 because `_select_music_bed()`
    globs `*.mp3`. It is encoded at 320k so the per-track 0 dBFS normalisation
    survives the encode - a 192k re-encode of an already-normalised bed quietly
    shifts true peak, which would make the -18/-21 ducking inconsistent between
    episodes.
    """
    cyc = duration(cycle)
    if cyc <= 0:
        raise SystemExit("cycle has no duration")
    loops = max(1, int(target_s / max(1.0, cyc - CROSSFADE)) + 1)
    cmd = [FFMPEG, "-y", "-v", "error"]
    for _ in range(loops):
        cmd += ["-i", str(cycle)]
    parts = []
    prev = "[0:a]"
    for i in range(1, loops):
        label = f"[b{i}]"
        parts.append(f"{prev}[{i}:a]acrossfade=d={CROSSFADE}:c1=tri:c2=tri{label}")
        prev = label
    fade_start = max(0.0, target_s - 5)
    # Re-assert 0 dBFS peak AFTER the loop crossfades: overlapping triangles can
    # sum to +3 dB at a seam. This is the level the final mix ducks from.
    parts.append(f"{prev}atrim=duration={target_s:.3f},asetpts=N/SR/TB,"
                 f"afade=t=in:st=0:d=4,afade=t=out:st={fade_start:.3f}:d=5,"
                 f"alimiter=limit=0.0dB:level=disabled[lim]")
    cmd += ["-filter_complex", ";".join(parts), "-map", "[lim]",
            "-c:a", "libmp3lame", "-b:a", "320k", "-ar", "48000", "-ac", "2", str(out)]
    subprocess.run(cmd, check=True)
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target-minutes", type=float, default=120.0)
    ap.add_argument("--list", action="store_true", help="show the pool and exclusions, build nothing")
    ap.add_argument("--keep-old", action="store_true", help="do not delete the previous bed/sequence")
    args = ap.parse_args()

    tracks = pool()
    banned = excluded_names()
    print(json.dumps({"pool_size": len(tracks), "excluded": banned,
                      "pool": [p.name for p in tracks]}, indent=2))
    if args.list:
        return 0
    if len(tracks) < 3:
        raise SystemExit("not enough tracks in the pool to build a bed")

    stale_cycle = MUSIC / "music_cycle.mp3"
    if stale_cycle.exists():
        stale_cycle.unlink()      # old mp3 cycle; the build is lossless WAV now
    cyc = build_cycle(tracks, MUSIC / CYCLE_NAME)
    print(f"[BED] cycle {duration(cyc)/60:.1f} min from {len(tracks)} tracks")
    bed = build_bed(cyc, args.target_minutes * 60, MUSIC / BED_NAME)
    got = duration(bed)
    print(f"[BED] {bed.name} {got/60:.1f} min "
          f"({bed.stat().st_size/1048576:.1f} MB)")

    if not args.keep_old:
        # Leave exactly ONE file matching "music_bed" so _select_music_bed() is
        # unambiguous. The old bed and the old sequence are archived, not lost.
        archive = MUSIC / "archive"
        archive.mkdir(exist_ok=True)
        for stale in list(MUSIC.glob("*music_bed*.mp3")) + [MUSIC / "episode_004_music_sequence.mp3"]:
            if stale.name in (BED_NAME, CYCLE_NAME) or not stale.exists():
                continue
            target = archive / stale.name
            if target.exists():
                target.unlink()
            stale.rename(target)
            print(f"[BED] archived {stale.name}")

    # Record provenance so a future rebuild can explain every exclusion.
    (MUSIC / "music_bed_sources.json").write_text(json.dumps({
        "backend": "ace-step-1.5",
        "original_only": True,
        "source_library": "cache/music/original/library.json",
        "bed": BED_NAME,
        "built_minutes": round(got / 60, 2),
        "crossfade_seconds": CROSSFADE,
        "tracks": [p.name for p in tracks],
        "excluded": banned,
    }, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
