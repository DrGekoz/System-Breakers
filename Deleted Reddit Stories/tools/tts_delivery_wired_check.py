#!/usr/bin/env python
"""Smoke-test the currently selected DRS delivery profiles via the real client.

Generates only disposable samples under temp/; it does not edit or rerender an episode:
  intro_01 -> comments register + (chuckle), cfg 3.0
  story_01 -> story register, no leading cue, cfg 3.5
  title_01 -> straight read, no cue
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path

PROJ = Path(r"F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories")
sys.path.insert(0, str(PROJ / "python"))
import tts_client  # noqa: E402
from tts_sentence_utils import normalize_tts_text  # noqa: E402

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE

EP = PROJ / "episodes" / "episode_015"
OUT = PROJ / "temp" / "tts_delivery_test" / "wired"
OUT.mkdir(parents=True, exist_ok=True)

intro = (EP / "intro_transcript_spoken.txt").read_text(encoding="utf-8").strip()
story = (EP / "tts_paragraphs" / "story_01" / "0001.txt").read_text(encoding="utf-8").strip()

CASES = [
    ("intro_01", intro),
    ("story_01", story),
    ("title_01", "The House That Waited"),
]


def gaps(path: Path) -> tuple[int, float]:
    r = subprocess.run([FFMPEG, "-v", "info", "-i", str(path), "-af",
                        "silencedetect=noise=-35dB:d=0.12", "-f", "null", "-"],
                       capture_output=True, text=True)
    g = [float(m.group(1)) for m in re.finditer(r"silence_duration: ([0-9.]+)", r.stdout + r.stderr)]
    return len(g), round(sum(g), 2)


def dur(path: Path) -> float:
    out = subprocess.check_output([FFPROBE, "-v", "error", "-show_entries",
                                   "format=duration", "-of", "default=nw=1:nk=1", str(path)],
                                  text=True).strip()
    return float(out or 0)


report = {"delivery": tts_client.delivery_record(), "clips": {}}
print("register_for: intro=%r story_01=%r title_01=%r warning=%r outro=%r comments_01=%r transitions/t1=%r" % (
    tts_client.register_for("intro"), tts_client.register_for("story_01"),
    tts_client.register_for("title_01"), tts_client.register_for("warning"),
    tts_client.register_for("outro"), tts_client.register_for("comments_01"),
    tts_client.register_for("transition_01")))
print("resolve:", {k: tts_client._resolve_delivery(k) for k in
                   ("excited", "dramatic", "comments", "documentary", "story", None)})

for name, text in CASES:
    spoken, rules = normalize_tts_text(text)
    style = tts_client.register_for(name)
    wav = OUT / f"{name}.wav"
    t0 = time.time()
    tts_client.synthesize(spoken, wav, voice=tts_client.DEFAULT_VOICE,
                          emotion_style=style, emotion=False, timeout=1800)
    gen = time.time() - t0
    raw = tts_client.raw_path(wav)
    info = {
        "segment": name, "delivery": style,
        "resolved": tts_client._resolve_delivery(style),
        "gen_s": round(gen, 1), "wav": str(wav),
        "raw_wav": str(raw) if raw.exists() else None,
        "final_s": round(dur(wav), 2),
        "raw_s": round(dur(raw), 2) if raw.exists() else None,
        "gaps_final": gaps(wav), "gaps_raw": gaps(raw) if raw.exists() else None,
    }
    report["clips"][name] = info
    print(f"[{name}] delivery={style} gen={info['gen_s']}s raw={info['raw_s']}s -> "
          f"final={info['final_s']}s | gaps raw={info['gaps_raw']} final={info['gaps_final']}")
    print(f"        {wav}")

(OUT / "wired_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
print("report:", OUT / "wired_report.json")
