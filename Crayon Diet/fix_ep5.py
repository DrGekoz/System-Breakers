#!/usr/bin/env python3
"""Manual fix for Ep 5 long-form render.

The pipeline's final concat (concat demuxer + hevc_nvenc re-encode + aac)
died mid-encode with NaN samples ([aac] Qavg: 65461, Conversion failed!)
and its fallback deleted all rendered batch videos.

Fix: re-render the batches with the SAME _render_video_clip pipeline code,
then stitch with stream-copy concat + audio mux (no re-encode of the
122-file concat, no AAC NaN path).

Output overwrites the 0.6MB fallback in rendered_video/ with the same name
the pipeline uses, so the user can upload it directly.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

PROJECT = Path(r"F:\aaaaaVIBECODING\AI Video Studio\Debate Show")
sys.path.insert(0, str(PROJECT))

import crayon_diet as cd  # noqa: E402  (safe: __main__ guard at bottom)

STATE = PROJECT / ".resume_state.json"
BATCH_DIR = PROJECT / "ep5_fix_batches"
OUT_PATH = PROJECT / "rendered_video" / "ep5_chatgpt_developer_says_activity_by_auton_20260730_203030.mp4"
AUDIO_PATH = PROJECT / "rendered_audio" / "ep5_chatgpt_developer_says_activity_by_auton_20260730_203030.mp3"

BATCH_SIZE = 5


def main():
    state = json.loads(STATE.read_text(encoding="utf-8"))
    segs = sorted(state["segments"], key=lambda s: s["seq"])
    tts_files = [s["out_file"] for s in segs]
    bot_keys = [s["bot_key"] for s in segs]
    n = len(tts_files)
    print(f"[FIX] {n} segments, audio={AUDIO_PATH.name} ({AUDIO_PATH.stat().st_size/1024/1024:.0f}MB)")
    assert n == 607, f"expected 607 segments, got {n}"
    for f in tts_files:
        assert os.path.isfile(f), f"missing TTS: {f}"

    durations = [max(cd._get_audio_duration(f), 0.5) for f in tts_files]
    total_dur = sum(durations)
    print(f"[FIX] sum TTS = {total_dur:.1f}s ({total_dur/3600:.2f}h)")

    BATCH_DIR.mkdir(exist_ok=True)
    audio_path = str(AUDIO_PATH)

    # -- Render intro clip (3s silent duck pope), same as pipeline --
    intro_seg = BATCH_DIR / "intro_silent.wav"
    if not intro_seg.is_file() or intro_seg.stat().st_size == 0:
        from pydub import AudioSegment
        AudioSegment.silent(duration=3000).export(str(intro_seg), format="wav")
    intro_vid = BATCH_DIR / "intro.mp4"
    if not intro_vid.is_file() or intro_vid.stat().st_size < 1000:
        print("[FIX] rendering intro clip...")
        ok = cd._render_video_clip([str(intro_seg)], [cd.REFEREE_KEY],
                                   str(intro_vid), resolution="1920x1080",
                                   premixed_audio=str(intro_seg))
        if not ok:
            print("[FIX] intro render FAILED - continuing without it")
            intro_vid = None

    # -- Render batches (same grouping as pipeline) --
    batch_files = []
    batch_durs = []
    t0 = time.time()
    for bstart in range(0, n, BATCH_SIZE):
        bend = min(bstart + BATCH_SIZE, n)
        bfiles = tts_files[bstart:bend]
        bkeys = bot_keys[bstart:bend]
        bdur = sum(durations[bstart:bend])
        bout = BATCH_DIR / f"batch{bstart:03d}.mp4"
        if bout.is_file() and bout.stat().st_size > 1000:
            # verify existing batch isn't truncated
            actual = cd._get_audio_duration(str(bout))
            if abs(actual - bdur) < 3.0:
                print(f"[FIX] batch {bstart:03d}: reuse ({actual:.0f}s/{bdur:.0f}s)")
                batch_files.append(bout)
                batch_durs.append(bdur)
                continue
            else:
                print(f"[FIX] batch {bstart:03d}: stale ({actual:.0f}s != {bdur:.0f}s), re-render")
                bout.unlink()
        print(f"[FIX] rendering batch {bstart:03d}-{bend-1} ({len(bfiles)} segs, {bdur/60:.1f}min)...")
        ok = cd._render_video_clip(bfiles, bkeys, str(bout),
                                   resolution="1920x1080",
                                   premixed_audio=audio_path)
        actual = cd._get_audio_duration(str(bout)) if (ok and bout.is_file()) else 0.0
        if not ok or abs(actual - bdur) > 3.0:
            # Retry without premixed_audio: the batch concat's second input
            # (full 4.77h mix) can get picked as the audio track, ballooning
            # the batch to hours. Without it, pydub mixes the slice wavs.
            print(f"[FIX] batch {bstart:03d} bad ({actual:.0f}s != {bdur:.0f}s), "
                  f"retrying without premixed audio")
            try:
                bout.unlink()
            except OSError:
                pass
            ok = cd._render_video_clip(bfiles, bkeys, str(bout),
                                       resolution="1920x1080",
                                       premixed_audio=None)
            actual = cd._get_audio_duration(str(bout)) if (ok and bout.is_file()) else 0.0
        if not ok or abs(actual - bdur) > 3.0:
            print(f"[FIX] batch {bstart:03d} FAILED ({actual:.0f}s != {bdur:.0f}s)")
            sys.exit(1)
        batch_files.append(bout)
        batch_durs.append(bdur)
        print(f"[FIX] batch {bstart:03d} done ({actual:.0f}s, {bout.stat().st_size/1024/1024:.1f}MB)  "
              f"elapsed {time.time()-t0:.0f}s")

    # -- Concat: stream copy, video only (drop per-batch audio) --
    all_parts = ([] if intro_vid is None else [intro_vid]) + batch_files
    clist = BATCH_DIR / "concat.txt"
    with open(clist, "w", encoding="utf-8") as f:
        for p in all_parts:
            f.write(f"file '{p.resolve()}'\n")
    video_only = BATCH_DIR / "video_only.mp4"
    cmd = ["ffmpeg", "-y", "-fflags", "+genpts", "-f", "concat", "-safe", "0",
           "-i", str(clist),
           "-c:v", "copy", "-an",
           str(video_only)]
    print("[FIX] concat (stream copy, video only)...")
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    if r.returncode != 0 or not video_only.is_file() or video_only.stat().st_size < 1000:
        print("[FIX] copy-concat FAILED:", r.stderr[-500:])
        sys.exit(1)
    vdur = cd._get_audio_duration(str(video_only))
    print(f"[FIX] video concat OK: {vdur:.1f}s ({vdur/3600:.2f}h), "
          f"{video_only.stat().st_size/1024/1024:.0f}MB")

    # -- Mux mixed audio (AAC transcode only; video stream-copied) --
    cmd = ["ffmpeg", "-y",
           "-i", str(video_only),
           "-i", audio_path,
           "-map", "0:v", "-map", "1:a",
           "-c:v", "copy",
           "-c:a", "aac", "-b:a", "192k",
           "-shortest",
           "-movflags", "+faststart",
           str(OUT_PATH)]
    print("[FIX] muxing mixed audio (video copy, audio->AAC 192k)...")
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    if r.returncode != 0 or not OUT_PATH.is_file() or OUT_PATH.stat().st_size < 1000:
        print("[FIX] mux FAILED:", r.stderr[-500:])
        sys.exit(1)

    final = cd._get_audio_duration(str(OUT_PATH))
    size = OUT_PATH.stat().st_size / 1024 / 1024
    print(f"\n[FIX] DONE: {OUT_PATH}")
    print(f"[FIX] duration {final:.1f}s ({final/3600:.2f}h) | {size:.0f}MB")
    print(f"[FIX] video only {vdur:.1f}s vs audio {cd._get_audio_duration(audio_path):.1f}s")


if __name__ == "__main__":
    main()
