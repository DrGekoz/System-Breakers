"""Adaptive per-episode music bed builder.

Reads the episode's `music_plan.json` (written by
adaptive_music_planner during the sound stage - one ACE-Step
track per story, matched to that story's own text) and builds a
bed that follows the story order: each story's chosen track plays
under that story, joined by 5 s crossfades, looped only when the
episode outruns the plan, never a track under 120 s.

Falls back to the legacy cached bed (`music_bed_2h.mp3`) when no
plan exists or it fails validation - the render never bricks on
the music layer.

    python python/adaptive_music_bed.py --episode episodes/episode_025
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from ffmpeg_tools import FFMPEG, FFPROBE  # noqa: E402

ROOT = HERE.parent                    # .../Deleted Reddit Stories
MUSIC = ROOT / "cache" / "music"
MIN_TRACK_S = 120.0
XFADE = 5.0


def duration(path: Path) -> float:
    r = subprocess.run([FFPROBE, "-v", "error",
                        "-show_entries", "format=duration",
                        "-of", "csv=p=0", str(path)],
                       capture_output=True, text=True)
    try:
        return float((r.stdout or "").strip())
    except ValueError:
        return 0.0


def _vol_gain_db(path: Path) -> float:
    r = subprocess.run([FFMPEG, "-hide_banner", "-i", str(path),
                        "-af", "volumedetect", "-f", "null", "NUL"],
                       capture_output=True, text=True)
    m = re.search(r"max_volume:\s*(-?[\d.]+)\s*dB", r.stderr or "")
    if not m:
        return 0.0
    return max(0.0, -float(m.group(1)))


def load_plan(ep: Path) -> dict | None:
    plan_path = ep / "music_plan.json"
    if not plan_path.exists():
        return None
    try:
        data = json.loads(plan_path.read_text(encoding="utf-8"))
    except Exception:
        return None
    picks = data.get("sections") or []
    tracks = [p for p in picks if p.get("path")]
    if not tracks:
        return None
    # Enforce the 120 s minimum: a short track would defeat the
    # whole point (no obvious repetition). Drop it; the remaining
    # order is preserved.
    valid = []
    for p in tracks:
        src = Path(p["path"])
        if not src.exists():
            continue
        if duration(src) < MIN_TRACK_S:
            print(f"[ADAPTIVE] skipping short track "
                  f"{src.name} ({duration(src):.0f}s < {MIN_TRACK_S:.0f}s)")
            continue
        valid.append(p)
    if not valid:
        return None
    return {"picks": valid, "version": data.get("version")}


def build_bed(picks: list[dict], out: Path,
              target_minutes: float = 180.0) -> Path:
    """Sequence the planned tracks with 5 s crossfades.

    The episode bed loops the planned sequence only if the target
    length demands it; a 6-story episode's plan (~13 min of
    distinct tracks) loops once for a 102-minute episode with the
    crossfade hiding the seam.

    Uses -filter_complex_script because the graph grows past the
    Windows command-line limit once a 6-story plan loops.
    """
    seq = [Path(p["path"]) for p in picks]
    seq_s = sum(duration(p) for p in seq) - XFADE * (len(seq) - 1)
    loops = max(1, int((target_minutes * 60) / max(1.0, seq_s)) + 1)
    print(f"[ADAPTIVE] plan sequence {seq_s / 60:.1f} min "
          f"from {len(seq)} track(s), looped {loops}x -> "
          f"{target_minutes:.0f} min bed")

    inputs: list[str] = []
    parts: list[str] = []
    labels: list[str] = []
    idx = 0
    for _ in range(loops):
        for t in seq:
            inputs += ["-i", str(t)]
            g = _vol_gain_db(t)
            parts.append(
                f"[{idx}:a]volume={g:.4f}dB,aresample=48000,"
                f"aformat=sample_fmts=s32:channel_layouts=stereo"
                f"[t{idx}]")
            labels.append(f"t{idx}")
            idx += 1
    prev = f"[{labels[0]}]"
    for i in range(1, len(labels)):
        label = f"[x{i}]"
        parts.append(f"{prev}[{labels[i]}]acrossfade=d={XFADE}:"
                     f"c1=tri:c2=tri{label}")
        prev = label
    total = loops * seq_s - XFADE * (loops * len(seq) - 1)
    total = max(1.0, total)
    fade_start = max(0.0, total - 5)
    parts.append(f"{prev}atrim=duration={total:.3f},asetpts=N/SR/TB,"
                 f"afade=t=in:st=0:d=4,"
                 f"afade=t=out:st={fade_start:.3f}:d=5,"
                 f"alimiter=limit=0.0dB:level=disabled[lim]")
    out.parent.mkdir(parents=True, exist_ok=True)
    graph_file = out.with_suffix(".filter.txt")
    graph_file.write_text(";\n".join(parts), encoding="utf-8")
    cmd = [FFMPEG, "-y", "-v", "error", *inputs,
           "-filter_complex_script", str(graph_file),
           "-map", "[lim]",
           "-c:a", "pcm_s24le", "-ar", "48000", "-ac", "2",
           str(out)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    graph_file.unlink(missing_ok=True)
    if proc.returncode != 0:
        raise RuntimeError(
            f"adaptive bed render failed: {(proc.stderr or '')[-800:]}")
    # Provenance: the renderer only accepts the adaptive bed
    # when this file confirms the original-only ACE-Step source.
    (out.parent / (out.stem + ".provenance.json")).write_text(
        json.dumps({
            "source": "music_plan.json",
            "backend": "ace-step-1.5",
            "original_only": True,
            "min_track_seconds": MIN_TRACK_S,
            "crossfade_seconds": XFADE,
            "tracks": [p.get("track") for p in picks],
            "paths": [str(p["path"]) for p in picks],
            "built": time.strftime("%Y-%m-%d %H:%M:%S"),
        }, indent=2), encoding="utf-8")
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True)
    ap.add_argument("--target-minutes", type=float, default=180.0)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    ep = Path(args.episode)

    plan = load_plan(ep)
    if plan is None:
        print("[ADAPTIVE] no valid music plan - "
              "renderer uses the cached bed")
        return 2
    if args.dry_run:
        for p in plan["picks"]:
            print(f"  {p.get('label')}: {p.get('track')} "
                  f"({p.get('emotion')})")
        return 0
    out = MUSIC / f"adaptive_beds/{ep.name}_adaptive.wav"
    bed = build_bed(plan["picks"], out, args.target_minutes)
    print(f"[ADAPTIVE] wrote {bed} ({duration(bed) / 60:.1f} min)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
