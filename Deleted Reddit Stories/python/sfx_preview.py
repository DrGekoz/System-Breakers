"""Audition the SFX layer against an episode's ALREADY-RENDERED timeline.

Reconstructs the renderer's ordered item list (probing the same
render_chunks/*.mp4 files it produced), resolves the episode's sound plan to
absolute offsets, builds the SFX track, verifies every cue is audible inside
it, and writes preview WAVs: a window of the episode's final audio, dry and
with the SFX track mixed in at the SAME weights the renderer uses
(base 1.0 + sfx 0.5, mirroring the 0.5/0.5/0.5 final-pass weights where the
episode file already carries the scaled narration + music).

Nothing inside the episode directory is modified. Outputs land in
cache/sfx_preview/<episode>/ (track, window WAVs, preview.json).

    python sfx_preview.py --episode episodes/episode_024
    python sfx_preview.py --episode episodes/episode_024 --window-start 1200 --window 30
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from ffmpeg_tools import FFMPEG, FFPROBE  # noqa: E402
import sfx_mix  # noqa: E402
import sound_design_planner as sdp  # noqa: E402

ROOT = HERE.parent
PREVIEW_DIR = ROOT / "cache" / "sfx_preview"


def duration(path: Path) -> float:
    out = subprocess.check_output(
        [FFPROBE, "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)], text=True).strip()
    return float(out)


def max_volume(path: Path, start: float | None = None, dur: float | None = None) -> float | None:
    cmd = [FFMPEG, "-hide_banner", "-nostats"]
    if start is not None:
        cmd += ["-ss", f"{start:.3f}"]
    if dur is not None:
        cmd += ["-t", f"{dur:.3f}"]
    cmd += ["-i", str(path), "-af", "volumedetect", "-f", "null", "NUL"]
    v = subprocess.run(cmd, capture_output=True, text=True)
    m = re.search(r"max_volume:\s*(-?\d+(?:\.\d+)?)\s*dB", v.stderr or "")
    return float(m.group(1)) if m else None


def reconstruct_timeline(ep: Path) -> tuple[list[dict], float]:
    """The renderer's ordered items, probed from the chunks it rendered."""
    manifest = json.loads((ep / "render_manifest.json").read_text(encoding="utf-8"))
    timeline = manifest.get("timeline") or []
    items: list[dict] = []
    cursor = 0.0
    for idx, it in enumerate(timeline):
        kind = it.get("kind")
        if kind == "story_card":
            chunk = ep / "render_chunks" / f"card_{idx:05d}.mp4"
        else:
            chunk = ep / "render_chunks" / f"asset_{idx:05d}.mp4"
        if not chunk.exists():
            raise SystemExit(f"render chunk missing (episode was never rendered?): {chunk}")
        d = duration(chunk)
        para = None
        if kind == "story_card" and it.get("audio"):
            try:
                para = int(Path(str(it["audio"])).stem)
            except ValueError:
                para = None
        items.append({"kind": kind, "story": it.get("story"), "para": para,
                      "audio": str(it.get("audio") or ""),
                      "start": round(cursor, 3), "duration": round(d, 3)})
        cursor += d
    return items, cursor


def main() -> int:
    ap = argparse.ArgumentParser(description="Preview the SFX layer on an episode")
    ap.add_argument("--episode", required=True)
    ap.add_argument("--window-start", type=float, default=None,
                    help="preview window start seconds (default: first one-shot cue -6s)")
    ap.add_argument("--window", type=float, default=28.0, help="preview window seconds")
    args = ap.parse_args()
    ep = Path(args.episode).resolve()
    final = ep / f"{ep.name}_final.mp4"
    if not final.exists():
        raise SystemExit(f"final render not found: {final}")
    plan = sdp.load_plan(ep)
    if not plan:
        raise SystemExit(f"no sound design plan for {ep.name}")
    items, total = reconstruct_timeline(ep)
    print(f"[preview] reconstructed {len(items)} timeline items, {total:.1f}s")
    wanted = {(int(story), int(cue.get("para") or 0))
              for story, record in (plan.get("stories") or {}).items()
              for cue in (record.get("sfx") or [])
              if cue.get("anchor_mode") != "paragraph_start"}
    audio_by_para = {(int(item["story"]), int(item["para"])): Path(item["audio"])
                     for item in items if item.get("kind") == "story_card"
                     and item.get("story") and item.get("para") and item.get("audio")}
    paths = [audio_by_para[key] for key in sorted(wanted) if key in audio_by_para]
    if len(paths) != len(wanted):
        raise RuntimeError("SFX preview is missing one or more paragraph audio clips for word alignment")
    aligned = {}
    if paths:
        import sfx_word_alignment
        aligned = sfx_word_alignment.align_audio_files(
            paths, PREVIEW_DIR / ep.name / "word_alignment",
            model_name=os.environ.get("DRS_SFX_ALIGN_MODEL", "small.en"))
    for item in items:
        audio = Path(item["audio"]).resolve() if item.get("audio") else None
        item["word_timings"] = aligned.get(str(audio), []) if audio else []

    cues = sfx_mix.cue_schedule(plan, items)
    if not cues:
        raise SystemExit("[preview] the plan resolves to zero cues (cache empty?)")
    outdir = PREVIEW_DIR / ep.name
    outdir.mkdir(parents=True, exist_ok=True)
    track = sfx_mix.build_track(cues, total, outdir / "sfx_track.wav")
    if not track:
        raise SystemExit("[preview] track build returned nothing")
    evidence = sfx_mix.verify_track(track, cues)
    (outdir / "sfx_evidence.json").write_text(json.dumps(evidence, indent=2),
                                              encoding="utf-8")
    print(f"[preview] track: {len(cues)} cues, verified "
          f"{len(evidence['checked'])}/{len(evidence['checked']) + len(evidence['missing'])}")
    for rec in evidence.get("missing", []):
        print(f"[preview] WARN not audible: {rec}")

    # Window: default around the first ONE-SHOT cue; widen to 28s.
    anchor = next((c for c in cues if c["type"] == "sfx"), cues[0])
    start = args.window_start if args.window_start is not None else max(0.0, anchor["start_s"] - 6.0)
    dur = min(args.window, max(4.0, total - start))
    dry = outdir / "window_dry.wav"
    wet = outdir / "window_wet.wav"
    subprocess.run([FFMPEG, "-y", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{dur:.3f}",
                    "-i", str(final), "-vn", "-c:a", "pcm_s16le", str(dry)], check=True)
    # Same relative weights as the renderer's final pass: the episode audio is
    # taken as-is (it already carries narration+music at final levels) and the
    # SFX track joins at the same 0.5 weight it gets in the real mix.
    subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(dry),
                    "-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", str(track),
                    "-filter_complex",
                    "[0:a]aformat=sample_rates=48000:channel_layouts=stereo[base];"
                    "[1:a]aformat=sample_rates=48000:channel_layouts=stereo[sf];"
                    "[base][sf]amix=inputs=2:duration=first:weights=1 0.5:normalize=0,"
                    "alimiter=limit=0dB[out]",
                    "-map", "[out]", "-c:a", "pcm_s16le", str(wet)], check=True)

    in_window = [c for c in cues if start <= c["start_s"] <= start + dur]
    report = {
        "episode": ep.name, "total_s": round(total, 2), "cues": len(cues),
        "window": {"start_s": round(start, 2), "duration_s": round(dur, 2),
                   "anchor": anchor.get("prompt"), "cues_inside": len(in_window)},
        "levels": {
            "dry_peak_dbfs": max_volume(dry),
            "wet_peak_dbfs": max_volume(wet),
            "track_window_peak_dbfs": max_volume(track, start, dur),
        },
        "cues_in_window": [{"type": c["type"], "start_s": c["start_s"],
                            "prompt": c.get("prompt")} for c in in_window],
        "dry_wav": str(dry), "wet_wav": str(wet), "track_wav": str(track),
    }
    (outdir / "preview.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
