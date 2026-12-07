"""Decide whether a warning/title card RENDER carries the correct audio, and
whether its render_chunks entry is stale.

Two independent checks, no LM/vision needed:

A. RENDER vs AUTHORITATIVE WAV - the `*_authoritative.wav` beside the episode is
   the exact TTS the card must contain (generated from the card's own text).
   Both the render's audio and the authoritative wav are transcribed with
   faster-whisper and compared to each other; a contamination (a card carrying
   a DIFFERENT episode's/story's audio) makes the two transcripts diverge, while
   an unusual proper noun (PISADEIRA, Toloache) mis-hears identically on both
   sides and therefore cancels out.

B. CHUNK STALENESS - for every `warning`/`story_title` timeline index, the
   normalized chunk is `render_chunks/asset_<idx:05d>.mp4`. If that chunk is
   OLDER than the fixed `title_renders/*_final.mp4` it was built from, it is
   STALE and must be regenerated.

    python tools/drs_render_audio_audit.py 21 23
"""
from __future__ import annotations

import glob
import json
import os
import re
import subprocess
import sys
from difflib import SequenceMatcher
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
for _d in glob.glob(r"C:/Users/josep/AppData/Local/hermes/hermes-agent/venv/Lib/site-packages/nvidia/*/bin"):
    os.environ["PATH"] = _d + os.pathsep + os.environ.get("PATH", "")

from faster_whisper import WhisperModel  # noqa: E402

FFMPEG = "ffmpeg"
TMP = Path(os.environ.get("TEMP", ".")) / "drs_audit"
TMP.mkdir(parents=True, exist_ok=True)
TITLE_KINDS = {"warning", "story_title"}


def norm(s: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", str(s).lower())


def to_wav(src: Path, out: Path, ss: float | None = None, t: float | None = None) -> bool:
    cmd = [FFMPEG, "-y", "-v", "error"]
    if ss is not None:
        cmd += ["-ss", f"{ss}"]
    cmd += ["-i", str(src)]
    if t is not None:
        cmd += ["-t", f"{t}"]
    cmd += ["-vn", "-ac", "1", "-ar", "16000", str(out)]
    try:
        subprocess.run(cmd, check=True, timeout=240)
        return out.exists() and out.stat().st_size > 1000
    except Exception:
        return False


def transcribe(model, wav: Path) -> str:
    segs, _ = model.transcribe(str(wav), language="en", beam_size=5)
    return " ".join(s.text for s in segs).strip()


def sim(a: str, b: str) -> float:
    return SequenceMatcher(None, norm(a), norm(b), autojunk=False).ratio()


def main() -> int:
    lo = int(sys.argv[1]) if len(sys.argv) > 1 else 21
    hi = int(sys.argv[2]) if len(sys.argv) > 2 else 23
    model = WhisperModel("small.en", device="cpu", compute_type="int8")

    out_report = {}
    for n in range(lo, hi + 1):
        ep = ROOT / "episodes" / f"episode_{n:03d}"
        man_path = ep / "render_manifest.json"
        tr = ep / "title_renders"
        if not man_path.exists() or not tr.exists():
            print(f"ep{n:03d}: missing manifest/title_renders"); continue
        tl = json.loads(man_path.read_text(encoding="utf-8")).get("timeline", [])
        rows = []
        for idx, item in enumerate(tl):
            kind = item.get("kind")
            if kind not in TITLE_KINDS:
                continue
            src = Path(item.get("video") or "")
            chunk = ep / "render_chunks" / f"asset_{idx:05d}.mp4"
            # authoritative wav for this card
            if kind == "warning":
                auth = ep / "warning_authoritative.wav"
            else:
                m = re.search(r"title_(\d+)", src.name)
                auth = ep / f"title_{m.group(1)}_authoritative.wav" if m else None
            row = {"idx": idx, "kind": kind, "src": src.name,
                   "src_mtime": int(src.stat().st_mtime) if src.exists() else None,
                   "chunk": chunk.name, "chunk_exists": chunk.exists(),
                   "chunk_mtime": int(chunk.stat().st_mtime) if chunk.exists() else None}
            row["chunk_stale"] = (not chunk.exists()) or (
                src.exists() and chunk.exists() and chunk.stat().st_mtime < src.stat().st_mtime)

            # A. render audio vs authoritative wav
            if auth and auth.exists() and src.exists():
                rw, aw = TMP / f"e{n}_{idx}_render.wav", TMP / f"e{n}_{idx}_auth.wav"
                if to_wav(src, rw) and to_wav(auth, aw):
                    tr_txt, au_txt = transcribe(model, rw), transcribe(model, aw)
                    row["render_vs_authoritative_sim"] = round(sim(tr_txt, au_txt), 3)
                    row["render_heard"] = tr_txt[:120]
                    row["auth_heard"] = au_txt[:120]
                    row["audio_ok"] = row["render_vs_authoritative_sim"] >= 0.80
            rows.append(row)
            aok = row.get("audio_ok")
            print(f"  ep{n:03d} idx={idx:3d} {kind:12} {src.name:22} "
                  f"audio_ok={aok} chunk_stale={row['chunk_stale']} "
                  f"sim={row.get('render_vs_authoritative_sim')}", flush=True)
        out_report[f"episode_{n:03d}"] = rows

    out = ROOT / "cache" / "title_warning_audio_audit.json"
    out.write_text(json.dumps(out_report, indent=2, ensure_ascii=False), encoding="utf-8")
    print("\nreport:", out)
    stale = [r for rows in out_report.values() for r in rows if r["chunk_stale"]]
    bad = [r for rows in out_report.values() for r in rows if r.get("audio_ok") is False]
    print(f"STALE CHUNKS: {len(stale)} | BAD AUDIO: {len(bad)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
