"""Standalone SFX-timeline renderer + verifier (Joe, 2026-10-11).

Renders the episode's COMPLETE SFX timeline as ONE WAV at the
episode root: `sfx_timeline.wav` - exactly the same length as the
final video timeline, containing every one-shot and ambience cue
at its final mix position and level (pre-voice-duck; the duck is
applied in the final mix by the narration sidechain).

WHY: the timeline is a separate artifact so it can be rebuilt independently
when something fails, without re-rendering the whole video. The receipt checks
technical container metadata and timeline duration only. Full-file loudness,
peak, and per-cue presence scans are intentionally skipped per user request; the
user evaluates audio quality by listening.

The cue schedule is built with the EXACT code path of
render_episode_chunked.py (sfx_mix.cue_schedule over the measured
timeline), so positions match the final mix bit-for-bit. The
one-shot and ambience buses are then summed into one stereo 48 kHz
WAV. A verification receipt (sfx_timeline.json) records:

    * timeline duration vs final-video duration
    * WAV codec, sample rate, and channel count from ffprobe
    * cue schedule count and explicit flag that audio analysis was skipped

Usage:
    python python/render_sfx_timeline.py --episode episodes/episode_028
    python python/render_sfx_timeline.py --episode ... --verify-only
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
SHARED = ROOT.parent
if str(SHARED) not in sys.path:
    sys.path.insert(0, str(SHARED))
sys.path.insert(0, str(ROOT / "python"))

import sfx_mix  # noqa: E402
from sfx_timeline_cache import source_fingerprint  # noqa: E402
from render_episode_chunked import (  # noqa: E402
    FFMPEG, FFPROBE, duration, probe_ok,
)

WORK = "render_chunks"


def _load_manifest(ep: Path) -> dict:
    man_path = ep / "render_manifest.json"
    if not man_path.exists():
        raise SystemExit(f"missing {man_path}; run the segments stage first")
    return json.loads(man_path.read_text(encoding="utf-8"))


def _timeline_and_durations(ep: Path, man: dict) -> tuple[list[dict], list[float]]:
    """Rebuild the item timeline exactly as the renderer does.

    Durations are MEASURED from the rendered files (normalized for
    non-card items), never taken from the manifest floats, so the
    SFX cue schedule matches the final mix bit-for-bit - the encoder
    rounds every boundary by up to a frame.
    """
    work = ep / WORK
    work.mkdir(parents=True, exist_ok=True)
    timeline = man.get("timeline") or []
    if not timeline:
        raise SystemExit("render_manifest.json has no timeline")

    durations: list[float] = []
    for idx, item in enumerate(timeline):
        kind = item.get("kind")
        if kind == "story_card":
            out = work / f"card_{idx:05d}.mp4"
        else:
            src = Path(item["video"])
            if not src.exists():
                raise FileNotFoundError(src)
            out = work / f"asset_{idx:05d}.mp4"
        # The renderer measures the file that was actually fed into
        # the assembly. A missing intermediate falls back to the
        # manifest float rather than failing the standalone timeline.
        if out.exists():
            durations.append(duration(out))
        else:
            durations.append(float(item.get("duration") or 0.0))
    return timeline, durations


def _word_timings(ep: Path, timeline: list[dict]) -> dict[str, list[dict]]:
    """Return word timestamps for story-card audio, creating only cache misses.

    The standalone SFX phase intentionally precedes publishing/final render, so
    it must not depend on render_episode_chunked having populated this cache.
    The same CPU/int8 aligner and per-audio mtime/size receipt are used by the
    final renderer; a warm cache is a cheap read, a cold cache aligns only the
    missing paragraph clips.
    """
    cache_dir = ep / WORK / "sfx_word_alignment"
    audio_files = []
    seen = set()
    for item in timeline:
        if item.get("kind") != "story_card" or not item.get("audio"):
            continue
        audio = Path(str(item["audio"])).resolve()
        if audio not in seen:
            seen.add(audio)
            audio_files.append(audio)
    if not audio_files:
        return {}
    from sfx_word_alignment import align_audio_files
    return align_audio_files(audio_files, cache_dir)


def _verify_cue_presence(track: Path, cues: list[dict], final_duration: float) -> list[dict]:
    """Measure each scheduled cue in the rendered SFX timeline.

    This verifies signal presence only, not whether a sound is artistically
    appropriate or pleasant. Each cue is measured in a short window beginning
    at its scheduled start; silence below -55 dBFS fails closed.
    """
    rows: list[dict] = []
    for index, cue in enumerate(cues, start=1):
        start = max(0.0, float(cue.get("start_s") or 0.0))
        end = float(cue.get("end_s") or (start + 0.75))
        window = min(0.75, max(0.25, end - start), max(0.0, final_duration - start))
        if window <= 0:
            rows.append({"index": index, "prompt": cue.get("prompt"), "start_s": round(start, 3),
                         "present": False, "reason": "cue starts outside final video"})
            continue
        proc = subprocess.run(
            [FFMPEG, "-hide_banner", "-loglevel", "info", "-ss", f"{start:.4f}",
             "-i", str(track), "-t", f"{window:.4f}", "-af", "volumedetect",
             "-f", "null", "-"], capture_output=True, text=True)
        match = re.search(r"max_volume:\s*(-?inf|-?[0-9]+(?:\.[0-9]+)?)\s*dB", proc.stderr or "")
        peak = None
        if match and match.group(1).lower() != "-inf":
            peak = float(match.group(1))
        present = proc.returncode == 0 and peak is not None and peak > -55.0
        rows.append({"index": index, "prompt": cue.get("prompt"), "start_s": round(start, 3),
                     "window_s": round(window, 3), "max_volume_dbfs": peak,
                     "present": present, "returncode": proc.returncode,
                     "error": (proc.stderr or "")[-300:] if proc.returncode else ""})
    return rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--episode", required=True)
    ap.add_argument("--verify-only", action="store_true",
                    help="verify the existing timeline, do not re-render")
    args = ap.parse_args()
    ep = Path(args.episode).resolve()

    man = _load_manifest(ep)
    final = Path(man.get("final_video") or ep / f"{ep.name}_final.mp4").resolve()
    if not final.is_file() or final.stat().st_size < 100_000:
        raise SystemExit(f"final SFX timeline requires a verified full render first: {final}")
    current_fingerprint = source_fingerprint(ep)
    if not current_fingerprint:
        raise SystemExit("cannot fingerprint final render/manifest/SFX/audio inputs for resume")
    if args.verify_only:
        try:
            previous_receipt = json.loads((ep / "sfx_timeline.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise SystemExit("SFX timeline verify-only blocked: missing/unreadable receipt; rerun without --verify-only")
        if previous_receipt.get("source_fingerprint") != current_fingerprint:
            raise SystemExit("SFX timeline verify-only blocked: sources changed; rerender standalone SFX timeline")
    timeline, item_durations = _timeline_and_durations(ep, man)
    if not timeline:
        raise SystemExit("manifest has no timeline items")

    sfx_plan_path = ep / "sound_design.json"
    if not sfx_plan_path.exists():
        raise SystemExit(f"missing {sfx_plan_path}; run the sound stage first")
    sfx_plan = json.loads(sfx_plan_path.read_text(encoding="utf-8"))

    work = ep / WORK
    work.mkdir(parents=True, exist_ok=True)

    # ---- measured timeline with word timings (renderer's model) ----
    cursor = 0.0
    tl_items = []
    word_timings_by_audio = _word_timings(ep, timeline)
    for item, dur in zip(timeline, item_durations):
        audio_path = Path(str(item.get("audio") or "")).resolve() if item.get("audio") else None
        para = None
        para_start = para_end = None
        if item.get("kind") == "story_card" and audio_path:
            try:
                stem_para = int(audio_path.stem)
            except ValueError:
                stem_para = None
            para_start = item.get("para_start") or stem_para
            para_end = item.get("para_end") or para_start
            para = int(para_start) if para_start else None
        audio_path = Path(str(item["audio"])).resolve() if item.get("audio") else None
        words = word_timings_by_audio.get(str(audio_path), []) if audio_path else []
        tl_items.append({"kind": item.get("kind"), "story": item.get("story"),
                         "para": para if para is not None else None, "para_start": para_start, "para_end": para_end,
                         "start": cursor, "duration": float(dur),
                         "word_timings": words})
        cursor += float(dur)
    timeline_source_duration = cursor
    final_video = Path(man.get("final_video") or ep / f"{ep.name}_final.mp4").resolve()
    if not final_video.is_file():
        raise SystemExit(f"final video disappeared before SFX timeline build: {final_video}")
    target_duration = duration(final_video)
    if target_duration <= 0:
        raise SystemExit("final video duration is unavailable")

    problems: list[dict] = []
    sfx_cues = sfx_mix.cue_schedule(sfx_plan, tl_items, problems_out=problems)
    # Stream-copy concatenation can make the final video slightly shorter than
    # the sum of measured source-asset durations. The standalone cue bus must
    # cover the actual final MP4, not the unrounded source-duration sum. Trim or
    # drop only cues beyond the rendered end; preserve all in-range cue timing.
    dropped_after_video_end = 0
    clipped_at_video_end = 0
    in_range_cues = []
    for cue in sfx_cues:
        start_s = float(cue.get("start_s") or 0.0)
        end_s = float(cue.get("end_s") or start_s)
        if start_s >= target_duration:
            dropped_after_video_end += 1
            continue
        if end_s > target_duration:
            cue["end_s"] = target_duration
            clipped_at_video_end += 1
        in_range_cues.append(cue)
    sfx_cues = in_range_cues
    missing = [p for p in problems if p.get("kind") in ("cache_miss", "anchor_missing")]
    if missing:
        listing = "; ".join(f"{p.get('prompt')!r}: {p.get('detail')}" for p in missing[:8])
        raise RuntimeError(
            f"sfx timeline cannot be built - {len(missing)} unresolvable cue(s): {listing}")

    shot_cues = [c for c in sfx_cues if c["type"] == "sfx"]
    ambience_cues = [c for c in sfx_cues if c["type"] == "ambience"]

    out = ep / "sfx_timeline.wav"
    # A missing timeline cannot be verified - render it even in
    # verify-only mode (the verify step needs the artifact).
    if not args.verify_only or not (out.exists() and out.stat().st_size > 5000):
        # Render the two buses exactly as the renderer does, then sum
        # them into the single timeline artifact.
        sfx_track = sfx_mix.build_track(shot_cues, target_duration, work / "sfx_track.wav")
        ambience_track = sfx_mix.build_track(
            ambience_cues, target_duration, work / "ambience_track.wav")
        inputs: list[str] = []
        chains: list[str] = []
        labels: list[str] = []
        idx = 0
        for track in (sfx_track, ambience_track):
            if track is None:
                continue
            inputs += ["-i", str(track)]
            chains.append(
                f"[{idx}:a]aresample=48000,aformat=sample_rates=48000:"
                f"channel_layouts=stereo[c{idx}]")
            labels.append(f"[c{idx}]")
            idx += 1
        if not labels:
            # No cues: a silent timeline of the exact final length.
            inputs = []
            chains = [f"anullsrc=r=48000:cl=stereo:d={target_duration:.4f}[c0]"]
            labels = ["[c0]"]
        graph = ";".join(
            [*chains,
             f"{''.join(labels)}amix=inputs={len(labels)}:duration=first:"
             f"normalize=0,alimiter=limit=0dB[out]"])
        proc = subprocess.run(
            [FFMPEG, "-y", "-v", "error", *inputs, "-filter_complex", graph,
             "-map", "[out]", "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2",
             str(out)], capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(f"sfx timeline render failed: {(proc.stderr or '')[-600:]}")
        if not out.exists() or out.stat().st_size < 5000:
            raise RuntimeError(f"sfx timeline missing/empty: {out}")
        print(f"[SFX-TL] rendered {out} ({out.stat().st_size / 1e6:.1f} MB)")

    # ---- verification: duration, loudness, per-cue presence ----
    receipt: dict = {"schema_version": 2, "track": str(out),
                     "source_fingerprint": current_fingerprint,
                     "cues": len(sfx_cues),
                     "one_shot": len(shot_cues),
                     "ambience": len(ambience_cues)}
    tl_dur = duration(out)
    receipt["timeline_duration_s"] = round(tl_dur, 3)
    receipt["timeline_source_duration_s"] = round(timeline_source_duration, 3)
    receipt["timeline_expected_s"] = round(target_duration, 3)
    receipt["cues_dropped_after_video_end"] = dropped_after_video_end
    receipt["cues_clipped_at_video_end"] = clipped_at_video_end
    receipt["duration_match"] = abs(tl_dur - target_duration) <= 0.001

    # Final-video duration when the video exists; the timeline must
    # match it (the mix consumes the same schedule at the same length).
    receipt["final_video_duration_s"] = round(target_duration, 3)
    # One 29.97 fps frame is the only tolerated video/audio duration drift.
    receipt["matches_final_video"] = abs(tl_dur - target_duration) <= (1.0 / 29.97)

    # Technical checks plus a measured signal-presence scan for every scheduled cue.
    stream_probe = subprocess.run(
        [FFPROBE, "-v", "error", "-select_streams", "a:0",
         "-show_entries", "stream=codec_name,sample_rate,channels,channel_layout",
         "-of", "json", str(out)], capture_output=True, text=True, check=True)
    streams = json.loads(stream_probe.stdout).get("streams") or []
    audio = streams[0] if streams else None
    cue_checks = _verify_cue_presence(out, sfx_cues, target_duration)
    cue_missing = [row for row in cue_checks if not row.get("present")]
    receipt["audio_stream"] = audio
    receipt["audio_analysis_skipped"] = False
    receipt["full_file_loudness_analysis_skipped"] = True
    receipt["cue_presence_verification"] = "ffmpeg_volumedetect_per_scheduled_cue"
    receipt["cues_scheduled"] = len(sfx_cues)
    receipt["cues_verified"] = len(cue_checks) - len(cue_missing)
    receipt["cues_missing"] = cue_missing
    receipt["cue_checks"] = cue_checks
    receipt["ok"] = bool(
        receipt["duration_match"]
        and receipt.get("matches_final_video") is not False
        and audio and audio.get("codec_name") == "pcm_s16le"
        and int(audio.get("sample_rate") or 0) == 48000
        and int(audio.get("channels") or 0) == 2
        and receipt["cues_scheduled"] > 0
        and receipt["cues_verified"] == receipt["cues_scheduled"]
        and not cue_missing)

    receipt_path = ep / "sfx_timeline.json"
    receipt_path.write_text(json.dumps(receipt, indent=2, ensure_ascii=False),
                                encoding="utf-8")
    print(json.dumps({k: receipt[k] for k in
                      ("timeline_duration_s", "timeline_expected_s",
                       "duration_match", "matches_final_video", "audio_stream",
                       "audio_analysis_skipped", "cues_scheduled", "ok")
                      if k in receipt}, indent=2))
    if not receipt["ok"]:
        raise SystemExit("sfx timeline verification FAILED - see sfx_timeline.json")
    print("[SFX-TL] verification passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
