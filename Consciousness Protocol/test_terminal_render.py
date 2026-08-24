#!/usr/bin/env python3
"""Test harness: 5-sentence brain-hack terminal video end-to-end.

Creates a tiny fake episode (ep900), generates TTS for 5 sentences,
builds the terminal manifest with whisper word timings, and renders
a short TerminalPromptVideo via Remotion so Joe can verify the terminal
text prints sentence-by-sentence (word-by-word sync) + auto-scrolls.

Usage:
  python test_terminal_render.py
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(PROJECT_DIR))

import consciousness_protocol as cp
import cp_terminal_manifest as ctm

TEST_EP = 900
TEST_SENTENCES = [
    "Welcome to the protocol.",
    "Your mind is now online.",
    "Every word is being installed.",
    "Feel the neural pathways align.",
    "The upgrade is complete.",
]


def main() -> int:
    ep_dir = cp._episode_dir(TEST_EP)
    paras_dir = ep_dir / "paragraphs"
    tts_dir = ep_dir / "tts"
    audio_dir = cp._ep_audio_dir(TEST_EP)
    video_dir = cp._ep_video_dir(TEST_EP)

    # clean previous test artifacts
    if ep_dir.exists():
        shutil.rmtree(ep_dir)

    # 1) write 5 paragraph files (one sentence each so the split is obvious)
    paras_dir.mkdir(parents=True)
    for i, sent in enumerate(TEST_SENTENCES, start=1):
        (paras_dir / f"p{i:04d}.txt").write_text(sent, encoding="utf-8")

    # 2) framework file so _load_idea works
    fw_path = cp._ep_fw_path(TEST_EP)
    fw = {
        "slug": "test-terminal",
        "title": "Test Terminal Render",
        "series": "brain-hack",
        "episode_num": TEST_EP,
        "segments": [],
        "affirmations": [],
        "arc": "install confidence",
    }
    fw_path.write_text(json.dumps(fw, indent=2), encoding="utf-8")

    # 3) TTS: 5 sentences via PocketTTS :8769
    ref = str(cp._series_ref(fw))
    if not os.path.isfile(ref):
        print(f"[FAIL] series voice ref missing: {ref}")
        return 1
    print(f"[tts] voice ref: {Path(ref).name}")
    tts_dir.mkdir(parents=True, exist_ok=True)
    for i, sent in enumerate(TEST_SENTENCES):
        out = tts_dir / f"p{i:04d}_00.wav"
        print(f"[tts] p{i:04d}_00: {sent!r}")
        if not cp._tts_multipart(sent, ref, str(out)):
            print(f"  [FAIL] tts for sentence {i}")
            return 1
        cp._normalize_voice(str(out))
        d = cp._get_audio_duration(out)
        print(f"  [OK] {out.name} dur={d:.2f}s size={out.stat().st_size}")

    # 4) build the voice track (concatenate with gaps) -> audio/voice.wav
    audio_dir.mkdir(parents=True, exist_ok=True)
    voice_wav = audio_dir / "voice.wav"
    total = cp._build_voice_track(fw["slug"], voice_wav, fw)
    print(f"[voice] track -> {voice_wav.name} ({total:.1f}s)")

    # 5) build the terminal manifest
    manifest_path = video_dir / "terminal_manifest.json"
    video_dir.mkdir(parents=True, exist_ok=True)
    ctm.build_terminal_manifest(fw, str(voice_wav), str(manifest_path),
                                theme="green", episode_override=TEST_EP)

    # 6) stage audio for Remotion (transcode to m4a like the real pipeline)
    rr_dir = None
    for _p in [PROJECT_DIR, *PROJECT_DIR.parents]:
        _cand = _p / "remotion-renderer"
        if _cand.is_dir() and (_cand / "package.json").is_file():
            rr_dir = _cand
            break
    if rr_dir is None:
        print("[FAIL] remotion-renderer not found")
        return 1
    public_dir = rr_dir / "public"
    public_dir.mkdir(parents=True, exist_ok=True)
    voice_rel = f"audio/test-terminal_voice.m4a"
    voice_dst = public_dir / voice_rel
    voice_dst.parent.mkdir(parents=True, exist_ok=True)
    r = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(voice_wav),
         "-vn", "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
         str(voice_dst)],
        capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        print(f"[FAIL] aac transcode: {r.stderr[-200:]}")
        return 1
    print(f"[audio] staged -> public/{voice_rel}")

    # 7) render TerminalPromptVideo (short test)
    final = video_dir / f"ep{TEST_EP:03d}.mp4"
    npx = os.environ.get("NPX_BIN", "C:/nvm4w/nodejs/npx.cmd")
    cmd = [npx, "remotion", "render", "TerminalPromptVideo", str(final),
           "--props", str(manifest_path)]
    print(f"[render] remotion -> {final.name}")
    r = subprocess.run(cmd, cwd=str(rr_dir), capture_output=True, text=True,
                       timeout=1800)
    if r.returncode != 0 or not final.exists() or final.stat().st_size < 5000:
        print(f"[FAIL] remotion render rc={r.returncode}")
        print(r.stdout[-800:])
        print(r.stderr[-500:])
        return 1
    print(f"[OK] rendered -> {final} ({final.stat().st_size // 1024}KB, "
          f"{cp._get_audio_duration(final):.1f}s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
