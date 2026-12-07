#!/usr/bin/env python3
"""Hybrid fast render for ep003: pre-concat parallax clips via ffmpeg NVENC,
then Remotion composites chapter cards + keyword booms + typewriter over the
single timeline video (much lighter than 99 video layers in Chromium).

Step 1: ffmpeg concat of shot_XXX.mp4 + chapter parallax at their times ->
        episodes/ep003/video/timeline.mp4  (hevc_nvenc, CUDA)
Step 2: Remotion render with timeline.mp4 as the ONLY video layer
        (SplitNodeVideo reads manifest shots[].video; the compositor layers
        chapter cards / keywords / waveform on top).
"""
import json
import os
import subprocess
import sys
from pathlib import Path

EP = Path(r"F:\aaaaaVIBECODING\System Breakers\Crayon Lore\episodes\ep003")
PIPE_DIR = Path(r"F:\aaaaaVIBECODING\System Breakers\Crayon Lore")
sys.path.insert(0, str(PIPE_DIR))
sys.path.insert(0, str(PIPE_DIR.parent))

PARALLAX = EP / "parallax"
CHAP = EP / "parallax_chapters"
TIMELINE = EP / "video" / "timeline.mp4"
OUT = EP / "video" / "ep003.mp4"


def build_timeline() -> Path:
    """Concat all shot clips + chapter cards into one timeline mp4."""
    m = json.loads((EP / "manifest_rebuilt.json").read_text(encoding="utf-8"))
    shots = m["shots"]
    events = m["events"]

    clip_starts = []
    t = 0.0
    for s in shots:
        clip_starts.append(t)
        t += s["duration"]
    total = t

    segments = []
    for i, s in enumerate(shots):
        clip = PARALLAX / f"shot_{i:03d}.mp4"
        if clip.is_file() and clip.stat().st_size > 1000:
            segments.append((clip_starts[i], str(clip)))

    chap_times = {}
    for ev in events:
        if ev["kind"] == "chapter":
            chap_times[ev["chapterNum"]] = ev["start"]
    for cnum, cstart in chap_times.items():
        cclip = CHAP / f"chap_{cnum:02d}.mp4"
        if not cclip.is_file():
            continue
        for idx, (start, clip) in enumerate(segments):
            if start <= cstart < start + 6.0:
                segments[idx] = (start, str(cclip))
                break

    segments.sort(key=lambda x: x[0])
    concat_list = EP / "video" / "concat.txt"
    concat_list.parent.mkdir(parents=True, exist_ok=True)
    with open(concat_list, "w", encoding="utf-8") as f:
        for start, clip in segments:
            safe = clip.replace("'", "'\\''")
            f.write(f"file '{safe}'\n")

    print(f"[TIMELINE] {len(segments)} segments -> {TIMELINE}")
    if TIMELINE.is_file() and TIMELINE.stat().st_size > 1000:
        print("[TIMELINE] exists, skip")
        return TIMELINE
    cmd = [
        "ffmpeg", "-y", "-v", "error",
        "-f", "concat", "-safe", "0", "-i", str(concat_list),
        "-c:v", "hevc_nvenc", "-preset", "p7", "-rc", "vbr", "-cq", "26", "-b:v", "0",
        "-an", str(TIMELINE),
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=7200)
    if r.returncode != 0:
        print("[TIMELINE] FAILED:", r.stderr[-1200:])
        raise SystemExit(1)
    print(f"[TIMELINE] OK {TIMELINE.stat().st_size/1024/1024:.0f}MB")
    return TIMELINE


def main():
    timeline = build_timeline()
    # Remotion now renders with the timeline as the single background video.
    import remotion_wire
    m = json.loads((EP / "manifest_rebuilt.json").read_text(encoding="utf-8"))
    shots = []
    for i, s in enumerate(m["shots"]):
        shots.append({
            "image_path": s.get("image", ""),
            "tts_path": s.get("tts_path", ""),
            "narration": s.get("text", ""),
            "duration": s.get("duration", 2.0),
            "gap_after": 0.3,
        })
    events = []
    for ev in m["events"]:
        if ev["kind"] == "chapter":
            events.append({
                "kind": "chapter", "chapter_num": ev["chapterNum"],
                "chapterNum": ev["chapterNum"], "title": ev["title"],
                "start": ev["start"], "end": ev["end"],
                "has_artwork": ev.get("hasArtwork", False),
                "artwork_path": ev.get("artwork", ""),
            })
        elif ev["kind"] == "keyword":
            events.append(ev)

    # Build the manifest via remotion_wire, then inject backgroundVideo so the
    # compositor uses ONE decoded stream instead of 99 video layers.
    manifest = remotion_wire.build_manifest(
        shots, events, str(EP / "audio" / "mix.wav"), 2560, 1440, 24, str(EP))
    manifest["backgroundVideo"] = "background/timeline.mp4"
    # stage the timeline into public/
    public_dir = remotion_wire.REMOTION_DIR / "public"
    public_dir.mkdir(parents=True, exist_ok=True)
    remotion_wire._copy_into_public(public_dir, "background/timeline.mp4", str(timeline))
    manifest["audioMix"] = remotion_wire._copy_into_public(
        public_dir, "audio/mix.wav", str(EP / "audio" / "mix.wav"))
    # stage chapter artwork (parallax chapter videos preferred, static png fallback)
    for ev in manifest.get("events", []):
        if ev.get("kind") != "chapter":
            continue
        cnum = ev.get("chapterNum", 0)
        pv = EP / "parallax_chapters" / f"chap_{cnum:02d}.mp4"
        if pv.is_file() and pv.stat().st_size > 2000:
            rel = f"artwork/chap_{cnum:02d}.mp4"
            ev["artwork"] = remotion_wire._copy_into_public(public_dir, rel, str(pv))
            ev["artworkIsVideo"] = True
        elif ev.get("artwork") and os.path.isfile(ev["artwork"]):
            rel = f"artwork/chap_{cnum:02d}.png"
            ev["artwork"] = remotion_wire._copy_into_public(public_dir, rel, ev["artwork"])
    # recursive SFX copy (keyword boom in Cinematic Hits/)
    sfx_src = remotion_wire.REMOTION_DIR.parent / "cinematic_sounds"
    if sfx_src.is_dir():
        for f in sfx_src.rglob("*"):
            if f.is_file():
                rel = f"cinematic_sounds/{f.relative_to(sfx_src).as_posix()}"
                remotion_wire._copy_into_public(public_dir, rel, str(f))
    (remotion_wire.REMOTION_DIR / "manifest_input.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8")

    ok = remotion_wire._run_remotion(manifest, str(OUT), remotion_wire.REMOTION_DIR)
    print(f"[RENDER] ok={ok} out={OUT}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
