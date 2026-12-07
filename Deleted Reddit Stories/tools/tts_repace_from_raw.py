#!/usr/bin/env python
"""Re-apply the wired pacing pass to already-synthesised RAWS (no GPU needed).

Run after changing the pacing defaults: it rebuilds the delivered clips from the
preserved <clip>.raw.wav through the real tts_client.tighten_speech().
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

PROJ = Path(r"F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories")
sys.path.insert(0, str(PROJ / "python"))
import tts_client  # noqa: E402

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE

WIRED = PROJ / "temp" / "tts_delivery_test" / "wired"


def dur(p: Path) -> float:
    return float(subprocess.check_output(
        [FFPROBE, "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(p)], text=True).strip())


def gaps(p: Path) -> tuple[int, float]:
    r = subprocess.run([FFMPEG, "-v", "info", "-i", str(p), "-af",
                        "silencedetect=noise=-45dB:d=0.12", "-f", "null", "-"],
                       capture_output=True, text=True)
    g = [float(m.group(1)) for m in re.finditer(r"silence_duration: ([0-9.]+)", r.stdout + r.stderr)]
    return len(g), round(sum(g), 2)


rec = {"settings": tts_client.delivery_record()["speed"], "clips": {}}
for raw_name, final_name in (("intro_01", "intro_01"), ("story_01", "story_01")):
    raw = tts_client.raw_path(WIRED / f"{raw_name}.wav")
    final = WIRED / f"{final_name}.wav"
    assert raw.exists(), raw
    tts_client.tighten_speech(raw, final)
    info = {"raw_s": round(dur(raw), 2), "final_s": round(dur(final), 2),
            "gaps_final": gaps(final), "raw": str(raw), "final": str(final)}
    rec["clips"][final_name] = info
    print(f"[{final_name}] raw {info['raw_s']}s -> final {info['final_s']}s "
          f"| gaps(-45dB) {info['gaps_final']} | {final}")

(WIRED / "pacing_rerun.json").write_text(json.dumps(rec, indent=2), encoding="utf-8")
print("report:", WIRED / "pacing_rerun.json")
