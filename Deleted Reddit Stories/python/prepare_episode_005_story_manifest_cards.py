"""Rebuild Episode 005 story TTS manifest and Reddit card mappings.

This consumes the already-rendered authoritative sentence WAVs. It never
regenerates story narration or changes the source transcripts. Each sentence
is mapped to the exact WAV that was used to create the authoritative story
mix, then grouped into small story-local Reddit cards.
"""
from __future__ import annotations
import hashlib
import json
import subprocess
import sys
from pathlib import Path

PY = Path(__file__).resolve().parent
sys.path.insert(0, str(PY))
from tts_sentence_utils import split_tts_sentences

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE

EP = Path(r"F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/episodes/episode_005")
VOICE = Path(r"F:/aaaaaVIBECODING/System Breakers/voice_refs/split_node_joe_williams.wav")


def duration(path: Path) -> float:
    out = subprocess.check_output([FFPROBE, "-v", "error", "-show_entries", "format=duration",
        "-of", "default=nw=1:nk=1", str(path)
    ], text=True).strip()
    return float(out)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def build_manifest() -> dict:
    parts = []
    for story in (1, 2, 3):
        stem = f"story_{story:02d}"
        transcript = EP / f"{stem}_transcript.txt"
        sent_dir = EP / "tts_sentences" / stem
        chunks = split_tts_sentences(transcript.read_text(encoding="utf-8"))
        wavs = sorted(sent_dir.glob("*.wav"))
        if len(chunks) != len(wavs):
            raise RuntimeError(f"{stem}: transcript chunks={len(chunks)} but WAVs={len(wavs)}")
        for index, (text, wav) in enumerate(zip(chunks, wavs), 1):
            txt_path = wav.with_suffix(".txt")
            if not txt_path.exists() or txt_path.read_text(encoding="utf-8").strip() != text.strip():
                raise RuntimeError(f"{stem}: sentence text mismatch at {index}: {txt_path}")
            parts.append({
                "kind": "story",
                "story": story,
                "sentence_index": index,
                "paragraph_index": (index - 1) // 3 + 1,
                "text": text.strip(),
                "text_path": str(txt_path.resolve()),
                "tts_path": str(wav.resolve()),
                "duration": round(duration(wav), 6),
                "sha256": sha256_text(text.strip()),
            })
    manifest = {
        "episode": 5,
        "source_mode": "linked-real",
        "voice_reference": str(VOICE.resolve()),
        "parts": parts,
        "comments": [],
        "story_audio": {},
    }
    for story in (1, 2, 3):
        path = EP / f"story_{story:02d}_authoritative.wav"
        if not path.exists() or path.stat().st_size < 10000:
            raise RuntimeError(f"missing authoritative story audio: {path}")
        manifest["story_audio"][str(story)] = {
            "path": str(path.resolve()),
            "duration": duration(path),
        }
    (EP / "tts_manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return manifest


def main() -> None:
    manifest = build_manifest()
    print(f"[MANIFEST] {len(manifest['parts'])} story sentence parts")
    subprocess.run([
        sys.executable, str(PY / "generate_reddit_cards.py"), str(EP),
        "--source-mode", "linked-real"
    ], check=True)
    print("[CARDS] regenerated and validated")


if __name__ == "__main__":
    main()
