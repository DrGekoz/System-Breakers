#!/usr/bin/env python3
"""Full end-to-end test of the TerminalPromptVideo pipeline:
robot voice TTS -> faster-whisper word timings -> terminal manifest ->
Remotion h265 NVENC render (terminal log sync + voice waveform).

Usage:
  python test_terminal_pipeline.py [--duration 30] [--out out/test_brainhack.mp4]
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

PROJECT = Path(__file__).resolve().parent
# remotion-renderer lives at F:/aaaaaVIBECODING/System Breakers/remotion-renderer
RR = Path("F:/aaaaaVIBECODING/System Breakers/remotion-renderer")
VOICE_REF = PROJECT / "voice_refs" / "robotA.wav"
TTS_URL = "http://localhost:8769/tts"

SCRIPT = [
    # One full paragraph of brain-hack robot-voice narration (longer test —
    # exercises the terminal sync + waveform sensitivity across real speech).
    "Welcome. Protocol accepted. Systems online. Initializing subconscious "
    "override module. Scanning belief structures for resistance patterns. "
    "Detected limiting programs: scarcity, self-doubt, hesitation. "
    "Purging old belief frameworks now. Installing confidence module. "
    "Writing new neural pathways. Loading abundance protocols. "
    "Wealth frequency detected. Syncing with quantum field. "
    "Calibrating. Verifying installation integrity. "
    "All systems nominal. Confidence at ninety-nine point nine percent. "
    "You are ready. Protocol complete. Sleep now. "
    "The new you awakens with the sunrise.",
]

def tts(text: str, out: Path):
    """PocketTTS multipart POST (llmcord pattern)."""
    boundary = uuid.uuid4().hex
    refdata = VOICE_REF.read_bytes()
    body = b""
    body += f"--{boundary}\r\n".encode()
    body += b'Content-Disposition: form-data; name="voice_wav"; filename="ref.wav"\r\n'
    body += b"Content-Type: audio/wav\r\n\r\n"
    body += refdata + b"\r\n"
    body += f"--{boundary}\r\n".encode()
    body += b'Content-Disposition: form-data; name="text"\r\n\r\n'
    body += text.encode() + b"\r\n"
    body += f"--{boundary}--\r\n".encode()
    req = urllib.request.Request(TTS_URL, data=body,
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read()
    out.write_bytes(data)
    return len(data)

def audio_duration(path: Path) -> float:
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                        "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
                       capture_output=True, text=True)
    try:
        return float(r.stdout.strip())
    except ValueError:
        return 0.0

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--duration", type=float, default=45.0,
                    help="target voice track length in seconds (default 45)")
    ap.add_argument("--out", default="out/test_brainhack.mp4")
    args = ap.parse_args()

    if not VOICE_REF.is_file():
        print(f"[FAIL] robot voice ref missing: {VOICE_REF}")
        return 1

    # 1) TTS each line with the robot voice clone
    tmp = PROJECT / "_test_tmp"
    tmp.mkdir(exist_ok=True)
    print("[TTS] generating robot-voice clips...")
    clips = []
    for i, line in enumerate(SCRIPT):
        wav = tmp / f"p{i}.wav"
        if not wav.exists():
            t0 = time.time()
            n = tts(line, wav)
            print(f"  p{i}: {line[:40]}... {n//1024}KB ({time.time()-t0:.1f}s)")
        clips.append(wav)

    # 2) concatenate into a voice track (with small gaps)
    voice_wav = tmp / "voice_track.wav"
    concat = tmp / "concat.txt"
    concat.write_text("\n".join(f"file '{w.as_posix()}'" for w in clips))
    # gaps: use adelay/aresample trick - simplest: concat demuxer + gaps via silence
    parts = []
    for i, w in enumerate(clips):
        parts.append(f"file '{w.as_posix()}'")
        if i < len(clips) - 1:
            parts.append("file 'silence.wav'")
    silence = tmp / "silence.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                    "anullsrc=r=24000:cl=mono", "-t", "0.8", str(silence)],
                   check=True)
    concat.write_text("\n".join(parts))
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
                    "-i", str(concat), "-c", "copy", str(voice_wav)], check=True)
    dur = audio_duration(voice_wav)
    print(f"[VOICE] track: {dur:.1f}s")

    # trim to the target duration (default 45s)
    if dur > args.duration:
        trimmed = tmp / "voice_track_trimmed.wav"
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(voice_wav),
                        "-t", f"{args.duration:.2f}", "-c", "copy", str(trimmed)],
                       check=True)
        os.replace(trimmed, voice_wav)
        dur = audio_duration(voice_wav)
        print(f"[VOICE] trimmed to {dur:.1f}s")

    # 3) build the terminal manifest (faster-whisper sync + LLM charts)
    print("[MANIFEST] building terminal manifest (whisper word timings)...")
    sys.path.insert(0, str(PROJECT))
    import cp_terminal_manifest as ctm
    fw = {
        "slug": "test_brainhack",
        "title": "OVERRIDE: Running The Infinite Wealth Glitch",
        "hook": "Install wealth tonight while you sleep.",
        "arc": "Terminal session installs wealth programming.",
        "affirmations": ["I am wealthy", "I attract abundance", "Money flows to me"],
        "segments": ["Boot", "Scan", "Install", "Verify"],
    }
    # write paragraph text files (the manifest builder reads these)
    paras_dir = PROJECT / "ideas" / fw["slug"] / "paragraphs"
    paras_dir.mkdir(parents=True, exist_ok=True)
    for i, line in enumerate(SCRIPT):
        (paras_dir / f"p{i}.txt").write_text(line, encoding="utf-8")
    # ALSO write the TTS clip to tts_temp/<slug>/<n>.wav so the builder's
    # clip-duration windows match the real voice track
    tts_dir = PROJECT / "tts_temp" / fw["slug"]
    tts_dir.mkdir(parents=True, exist_ok=True)
    for i, wav in enumerate(clips):
        shutil.copy2(wav, tts_dir / f"{i}.wav")
    manifest_path = RR / "test_brainhack_manifest.json"
    ctm.build_terminal_manifest(fw, str(voice_wav), str(manifest_path))
    manifest = json.loads(manifest_path.read_text())
    print(f"  {len(manifest['terminal']['lines'])} terminal lines, "
          f"{len(manifest['charts'])} charts")

    # 4) stage voice into public/ for both audio + waveform
    public_dir = RR / "public" / "audio"
    public_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(voice_wav, public_dir / "test_brainhack_voice.wav")
    # fix manifest audioMix to the staged name
    manifest["audioMix"] = "audio/test_brainhack_voice.wav"
    manifest["voiceOnly"] = "audio/test_brainhack_voice.wav"
    manifest_path.write_text(json.dumps(manifest, indent=2))

    # 5) Remotion render (h265 NVENC)
    print("[RENDER] Remotion TerminalPromptVideo (h265 NVENC)...")
    out = PROJECT / args.out
    out.parent.mkdir(exist_ok=True, parents=True)
    npx = "C:/nvm4w/nodejs/npx.cmd"
    cmd = [npx, "remotion", "render", "TerminalPromptVideo", str(out),
           "--props", str(manifest_path), "--log", "verbose"]
    r = subprocess.run(cmd, cwd=str(RR), capture_output=True, text=True, timeout=1200)
    if r.returncode != 0 or not out.exists():
        print(f"[FAIL] render failed:\n{r.stdout[-1500:]}\n{r.stderr[-800:]}")
        return 1
    print(f"[DONE] {out} ({out.stat().st_size//1024//1024}MB, {audio_duration(out):.0f}s)")
    return 0

if __name__ == "__main__":
    sys.exit(main())
