"""Verify a warning/title card RENDER's audio matches the text ON the card.

For each episode in the given range, for the warning card and every
`props_title_NN.json`, this:

  1. extracts the audio from the rendered `title_renders/*_final.mp4`,
  2. transcribes it with faster-whisper (CPU int8), and
  3. compares the transcript to the card's own `text` from the props file.

The props file is the authority: it is exactly what Remotion renders and what
the TTS was generated from, so a transcript that disagrees with it means the
rendered card carries the WRONG (stale/contaminated) audio.

    python tools/drs_verify_title_warning_renders.py 21 23
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from difflib import SequenceMatcher
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "python"))

# ctranslate2 needs the CUDA 12 DLLs bundled in the Hermes venv (torch is CUDA 13).
import glob  # noqa: E402
for _d in glob.glob(r"C:/Users/josep/AppData/Local/hermes/hermes-agent/venv/Lib/site-packages/nvidia/*/bin"):
    os.environ["PATH"] = _d + os.pathsep + os.environ.get("PATH", "")

FFMPEG = "ffmpeg"
TMP = Path(os.environ.get("TEMP", ".")) / "drs_verify"
TMP.mkdir(parents=True, exist_ok=True)


def norm(s: str) -> list[str]:
    return re.findall(r"[a-z0-9']+", str(s).lower())


def extract_audio(mp4: Path, out_wav: Path) -> None:
    subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(mp4),
                    "-vn", "-ac", "1", "-ar", "16000", str(out_wav)],
                   check=True, timeout=180)


def main() -> int:
    lo = int(sys.argv[1]) if len(sys.argv) > 1 else 21
    hi = int(sys.argv[2]) if len(sys.argv) > 2 else 23
    from faster_whisper import WhisperModel
    model = WhisperModel("small.en", device="cpu", compute_type="int8")

    report = {}
    all_ok = True
    for n in range(lo, hi + 1):
        ep = ROOT / "episodes" / f"episode_{n:03d}"
        tr = ep / "title_renders"
        if not tr.exists():
            continue
        cards = [("warning", tr / "props_warning.json", tr / "warning_final.mp4")]
        for pj in sorted(tr.glob("props_title_*.json")):
            stem = pj.stem.replace("props_", "")
            cards.append((stem, pj, tr / f"{stem}_final.mp4"))

        ep_rep = {}
        for name, props_path, mp4 in cards:
            if not props_path.exists() or not mp4.exists():
                ep_rep[name] = {"status": "MISSING", "props": props_path.exists(), "render": mp4.exists()}
                all_ok = False
                continue
            expected = json.loads(props_path.read_text(encoding="utf-8")).get("text", "")
            wav = TMP / f"{ep.name}_{name}.wav"
            try:
                extract_audio(mp4, wav)
                segs, _ = model.transcribe(str(wav), language="en", beam_size=5)
                heard = " ".join(s.text for s in segs)
            except Exception as exc:  # noqa: BLE001
                ep_rep[name] = {"status": "ERROR", "error": repr(exc)[:200]}
                all_ok = False
                continue
            a, b = norm(expected), norm(heard)
            ratio = SequenceMatcher(None, a, b, autojunk=False).ratio()
            ok = ratio >= 0.82
            all_ok = all_ok and ok
            ep_rep[name] = {
                "status": "OK" if ok else "MISMATCH",
                "similarity": round(ratio, 3),
                "props_mtime": int(props_path.stat().st_mtime),
                "render_mtime": int(mp4.stat().st_mtime),
                "props_newer_than_render": props_path.stat().st_mtime > mp4.stat().st_mtime,
                "expected": expected[:160],
                "heard": heard[:160],
            }
            flag = "OK " if ok else "BAD"
            print(f"[{flag}] ep{n:03d} {name:12} sim={ratio:.3f} props_newer={ep_rep[name]['props_newer_than_render']}", flush=True)
            if not ok:
                print(f"       expected: {expected[:120]}", flush=True)
                print(f"       heard   : {heard[:120]}", flush=True)
        report[f"episode_{n:03d}"] = ep_rep

    out = ROOT / "cache" / "title_warning_verification.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps({"all_ok": all_ok, "report": report}, indent=2, ensure_ascii=False),
                   encoding="utf-8")
    print(json.dumps({"ALL_OK": all_ok, "report_path": str(out)}, indent=2))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
