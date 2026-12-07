"""CPU/int8 ASR gate for complete Reddit comment-section TTS."""
from __future__ import annotations
import argparse
import difflib
import hashlib
import json
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "python") not in sys.path:
    sys.path.insert(0, str(ROOT / "python"))
from ffmpeg_tools import FFPROBE

TOKEN_RE = re.compile(r"[a-z0-9]+(?:'[a-z0-9]+)?", re.I)

def tokens(text: str) -> list[str]:
    return TOKEN_RE.findall(str(text).casefold())

def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def best_coverage(expected: list[str], heard: list[str]) -> float:
    if not expected:
        return 0.0
    best = 0.0
    for start in range(len(heard)):
        for extra in range(-3, 5):
            width = max(1, len(expected) + extra)
            end = start + width
            if end > len(heard):
                continue
            best = max(best, difflib.SequenceMatcher(None, expected, heard[start:end], autojunk=False).ratio())
    return best

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True, type=Path)
    ap.add_argument("--model", default="small")
    ap.add_argument("--story", type=int, help="verify only this story before the next story may start")
    args = ap.parse_args()
    ep = args.episode.resolve()
    manifest_path = ep / "render_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.is_file() else {}
    timeline = manifest.get("timeline") or []
    stories = []
    for transcript in sorted(ep.glob("story_*_comments_transcript.txt")):
        source = transcript.read_text(encoding="utf-8").strip()
        if not source:
            continue
        m = re.fullmatch(r"story_(\d+)_comments_transcript\.txt", transcript.name)
        if not m:
            continue
        number = int(m.group(1))
        if args.story is not None and number != args.story:
            continue
        seg_name = f"story_{number:02d}_comments"
        # This gate runs immediately after TTS, before Synctoon has produced its
        # final 0 dB segment mix. Verify the authoritative TTS WAV at that point;
        # the render-manifest path may point to a not-yet-created Synctoon mix.
        authoritative_audio = ep / f"{seg_name}_authoritative.wav"
        item = next((x for x in timeline if x.get("kind") == "comments" and int(x.get("story", -1)) == number), None)
        if authoritative_audio.is_file() and authoritative_audio.stat().st_size >= 4096:
            audio = authoritative_audio
        else:
            audio = Path(str(item.get("audio"))) if item and item.get("audio") else ep / "synctoon" / seg_name / f"{seg_name}_audio_0db.wav"
            if not audio.is_absolute():
                audio = ep / audio
        row = {"story": number, "transcript": str(transcript), "transcript_sha256": digest(transcript), "audio": str(audio), "comments": []}
        if not audio.is_file() or audio.stat().st_size < 4096:
            row["error"] = "missing or undersized comment audio"
            stories.append(row)
            continue
        probe = __import__("subprocess").run([FFPROBE, "-v", "error", "-show_entries", "format=duration,size", "-of", "json", str(audio)], capture_output=True, text=True, timeout=30)
        if probe.returncode:
            row["error"] = f"ffprobe failed: {probe.stderr[-500:]}"
            stories.append(row)
            continue
        fmt = json.loads(probe.stdout).get("format", {})
        row.update({"audio_sha256": digest(audio), "audio_bytes": audio.stat().st_size, "duration_seconds": float(fmt.get("duration", 0)), "ffprobe_ok": True})
        amap_path = ep / "comments_raw" / f"story_{number:02d}" / "comments_audio_map.json"
        amap = json.loads(amap_path.read_text(encoding="utf-8")) if amap_path.is_file() else []
        expected = [tokens(x.get("text", "")) for x in amap if x.get("kind") == "comment"]
        expected = [x for x in expected if x]
        row["expected_comment_count"] = len(expected)
        row["expected_word_count"] = sum(map(len, expected))
        stories.append(row)
    failures = [x for x in stories if x.get("error")]
    if not stories:
        failures.append({"error": "no non-empty comment transcript/audio pairs found"})
    if not failures:
        try:
            from faster_whisper import WhisperModel
            model = WhisperModel(args.model, device="cpu", compute_type="int8")
            for row in stories:
                segs, info = model.transcribe(row["audio"], language="en", vad_filter=False)
                heard_text = " ".join(s.text for s in segs).strip()
                heard = tokens(heard_text)
                amap_path = ep / "comments_raw" / f"story_{row['story']:02d}" / "comments_audio_map.json"
                amap = json.loads(amap_path.read_text(encoding="utf-8")) if amap_path.is_file() else []
                checks = []
                for item in (x for x in amap if x.get("kind") == "comment"):
                    expected_tokens = tokens(item.get("text", ""))
                    coverage = best_coverage(expected_tokens, heard) if expected_tokens else 0.0
                    passed = bool(expected_tokens) and coverage >= 0.62
                    checks.append({"comment_id": item.get("comment_id"), "expected_text": item.get("text", ""), "expected_words": len(expected_tokens), "asr_word_coverage": round(coverage, 3), "passed": passed})
                row.update({"asr_model": args.model, "asr_device": "cpu", "asr_compute_type": "int8", "asr_duration_seconds": float(info.duration), "asr_text": heard_text, "asr_word_count": len(heard), "comments": checks, "ok": bool(checks) and all(x["passed"] for x in checks)})
                if not row["ok"]:
                    failures.append({"story": row["story"], "error": "ASR did not cover every selected comment", "checks": checks})
        except Exception as exc:
            failures.append({"error": f"ASR verification failed: {type(exc).__name__}: {exc}"})
    receipt = {"schema_version": 1, "episode": ep.name, "created_at": time.time(), "method": "faster-whisper CPU int8; comment-by-comment transcript coverage", "ok": not failures, "stories": stories, "failures": failures}
    out_name = f"comments_tts_story_{args.story:02d}_verification.json" if args.story is not None else "comments_tts_verification.json"
    out = ep / out_name
    out.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(receipt, ensure_ascii=False, indent=2), flush=True)
    return 0 if not failures else 2

if __name__ == "__main__":
    raise SystemExit(main())
