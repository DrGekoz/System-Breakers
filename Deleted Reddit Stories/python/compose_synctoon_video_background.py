"""Composite a Synctoon segment over a looping video background.

The background is looped and trimmed to the exact Synctoon duration. The
Synctoon layer must have transparency for the moving background to show.
"""
import argparse, json, subprocess
from pathlib import Path

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE

#: Geko renders at 2560x1440 (synctoon CharacterManager OUT_W/OUT_H). Keep in step with
#: render_synctoon_video_background.py - a mismatch silently letterboxes the character.
SEGMENT_W, SEGMENT_H = 2560, 1440

def probe(path):
    return float(subprocess.check_output([FFPROBE, "-v", "error", "-show_entries", "format=duration",
        "-of", "default=nw=1:nk=1", str(path)], text=True).strip())

def run(cmd):
    print("RUN", " ".join(map(str, cmd)))
    subprocess.run(cmd, check=True)

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--synctoon", required=True)
    ap.add_argument("--background", required=True)
    ap.add_argument("--output", required=True)
    ap.add_argument("--audio", help="authoritative WAV; replaces source audio")
    ap.add_argument("--report", default=None)
    args = ap.parse_args()
    synctoon, background, output = map(Path, (args.synctoon, args.background, args.output))
    target = probe(synctoon)
    output.parent.mkdir(parents=True, exist_ok=True)
    # -stream_loop makes the 15-second haunted-room plate repeat; -t and
    # shortest video trim it to the exact Synctoon duration.
    cmd = [FFMPEG, "-y", "-v", "error", "-stream_loop", "-1", "-i", str(background), "-i", str(synctoon)]
    maps = ["-map", "[composite]"]
    filters = (
        f"[0:v]scale={SEGMENT_W}:{SEGMENT_H}:force_original_aspect_ratio=increase,"
        f"crop={SEGMENT_W}:{SEGMENT_H},trim=duration={target:.6f},setpts=PTS-STARTPTS[bg];"
        f"[1:v]scale={SEGMENT_W}:{SEGMENT_H}:force_original_aspect_ratio=decrease,"
        f"pad={SEGMENT_W}:{SEGMENT_H}:(ow-iw)/2:(oh-ih)/2:color=black,"
        f"trim=duration={target:.6f},setpts=PTS-STARTPTS[gek];"
        f"[bg][gek]overlay=0:0:shortest=1,format=yuv420p[composite]"
    )
    cmd += ["-filter_complex", filters] + maps
    if args.audio:
        cmd += ["-i", args.audio, "-map", "2:a:0", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    else:
        cmd += ["-map", "1:a:0?", "-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
    cmd += ["-t", f"{target:.6f}", "-r", "30", "-c:v", "h264_nvenc", "-preset", "p7", "-cq", "28", "-b:v", "0", "-movflags", "+faststart", str(output)]
    run(cmd)
    actual = probe(output)
    report = {"synctoon": str(synctoon), "background": str(background), "output": str(output), "target_seconds": target, "output_seconds": actual, "duration_error_seconds": actual-target, "background_mode": "loop_and_exact_trim", "verified": abs(actual-target) <= 0.05}
    report_path = Path(args.report) if args.report else output.with_suffix(".json")
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    if not report["verified"]:
        raise SystemExit(f"duration mismatch: {report}")
    print(json.dumps(report, indent=2))

if __name__ == "__main__":
    main()
