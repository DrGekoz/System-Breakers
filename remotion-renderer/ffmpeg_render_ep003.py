#!/usr/bin/env python3
"""Fast GPU render of ep003 via ffmpeg direct concat (no Chromium).

Uses the pre-rendered 1440p parallax clips + chapter parallax clips + the
Pixabay-mixed audio. hevc_nvenc decode/encode throughout (CUDA), concat with
the chapter cards inserted at their timeline positions.

Usage:
  python ffmpeg_render_ep003.py
"""
import json
import os
import subprocess
import sys
from pathlib import Path

EP = Path(r"F:\aaaaaVIBECODING\System Breakers\Crayon Lore\episodes\ep003")
OUT = EP / "video" / "ep003.mp4"
MIX = EP / "audio" / "mix.wav"
PARALLAX = EP / "parallax"
CHAP = EP / "parallax_chapters"
FPS = 24
W, H = 2560, 1440


def main():
    m = json.loads((EP / "manifest_rebuilt.json").read_text(encoding="utf-8"))
    shots = m["shots"]
    events = m["events"]

    # Build the visual timeline: each shot's clip + its start time
    clip_starts = []
    t = 0.0
    for s in shots:
        clip_starts.append(t)
        t += s["duration"]
    total = t

    # Collect all segments: normal shots (parallax clip) + chapter cards
    # (parallax_chapters clip) at their event times.
    segments = []  # (start, clip_path, dur)
    for i, s in enumerate(shots):
        clip = PARALLAX / f"shot_{i:03d}.mp4"
        if clip.is_file():
            segments.append((clip_starts[i], str(clip), s["duration"]))

    chap_times = {}
    for ev in events:
        if ev["kind"] == "chapter":
            chap_times[ev["chapterNum"]] = ev["start"]

    # Merge chapter cards into the timeline (a chapter card REPLACES the shot
    # at its time — insert at the first shot whose window contains the time)
    merged = sorted(segments, key=lambda x: x[0])
    # Find chapter insertion points: chapter start time falls within a shot
    for cnum, cstart in chap_times.items():
        cclip = CHAP / f"chap_{cnum:02d}.mp4"
        if not cclip.is_file():
            continue
        # find the shot containing cstart
        for idx, (start, clip, dur) in enumerate(segments):
            if start <= cstart < start + dur:
                # replace this shot's clip with the chapter card clip
                cdur = min(dur, 6.0)
                segments[idx] = (start, str(cclip), cdur)
                break

    # Order by start, write concat list (re-encode each to uniform codec via
    # the concat demuxer is risky with different codecs — instead use filter
    # concat with re-encode, or concat demuxer with same codec). All parallax
    # clips are hevc_nvenc 1440p, so concat demuxer works.
    segments.sort(key=lambda x: x[0])
    concat_list = EP / "video" / "concat.txt"
    concat_list.parent.mkdir(parents=True, exist_ok=True)
    with open(concat_list, "w", encoding="utf-8") as f:
        for start, clip, dur in segments:
            f.write(f"file '{clip.replace(chr(39), chr(39)+chr(39)+chr(39))}'\n")

    print(f"[RENDER] {len(segments)} segments, total {total:.1f}s, concat at {concat_list}")
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "concat", "-safe", "0", "-i", str(concat_list),
        "-i", str(MIX),
        "-c:v", "hevc_nvenc", "-preset", "p7", "-rc", "vbr", "-cq", "28", "-b:v", "0",
        "-c:a", "aac", "-b:a", "192k",
        "-map", "0:v:0", "-map", "1:a:0",
        "-shortest",
        str(OUT),
    ]
    print("[RENDER] " + " ".join(cmd[:8]) + " ...")
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=7200)
    if r.returncode != 0:
        print("[RENDER] FAILED:", r.stderr[-1500:])
        return 1
    if OUT.is_file():
        sz = OUT.stat().st_size / 1024 / 1024
        print(f"[RENDER] OK -> {OUT} ({sz:.0f}MB)")
        return 0
    print("[RENDER] no output")
    return 1


if __name__ == "__main__":
    sys.exit(main())
