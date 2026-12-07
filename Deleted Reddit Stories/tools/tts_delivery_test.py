#!/usr/bin/env python
"""Delivery/timing smoke test for Deleted Reddit Stories narration (Higgs Audio v3 TTS).

Joe's brief (Sep 2026):
  * intro / comments / transitions / outro -> "excited" and animated
  * story paragraphs                       -> dramatic
  * everything a little faster (the reads carry too much dead air between words)

What this does, per variant:
  1. prepares the clip text exactly like the pipeline (tts_sentence_utils.normalize_tts_text)
  2. prefixes the delivery cue tag the register asked for ("(excited)" / "(dramatic)")
  3. synthesises one Higgs TTS call per paragraph through python/tts_client.py
     (register "story" -> cfg routed by the shim; cfg_scale can be overridden)
  4. writes the RAW clip, then a TIGHTENED clip: silences longer than
     STOP_DURATION are capped to STOP_SILENCE and the whole read is sped by
     TEMPO (atempo is pitch-preserving)

Usage:
    python tools/tts_delivery_test.py [--out DIR] [--episode episode_015]
                                      [--only intro|story]
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

PROJ = Path(__file__).resolve().parents[1]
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

VOICE = Path(r"F:/aaaaaVIBECODING/System Breakers/voice_refs/split_node_joe_williams.wav")

# speed treatment
STOP_DURATION = 0.26      # any silence longer than this is trimmed ...
STOP_SILENCE = 0.10       # ... down to this
STOP_THRESHOLD = "-35dB"
TEMPO = 1.06              # pitch-preserving read speed-up


def wav_duration(path: Path) -> float:
    out = subprocess.check_output(
        [FFPROBE, "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)], text=True).strip()
    return float(out or 0)


def silence_stats(path: Path, thr: str = STOP_THRESHOLD, d: float = 0.12) -> dict:
    p = subprocess.run([FFMPEG, "-v", "info", "-i", str(path), "-af",
                        f"silencedetect=noise={thr}:d={d}", "-f", "null", "-"],
                       capture_output=True, text=True)
    gaps = [float(m.group(1)) for m in
            re.finditer(r"silence_duration: ([0-9.]+)", p.stdout + p.stderr)]
    return {"gaps": len(gaps), "total_gap_s": round(sum(gaps), 2),
            "longest_gap_s": round(max(gaps), 3) if gaps else 0.0}


def tighten(src: Path, dst: Path) -> Path:
    """Cap long silences and speed the read up slightly (pitch preserved)."""
    af = (f"silenceremove=stop_periods=-1:stop_duration={STOP_DURATION}"
          f":stop_threshold={STOP_THRESHOLD}:stop_silence={STOP_SILENCE},"
          f"atempo={TEMPO}")
    subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(src), "-af", af,
                    "-ar", "24000", "-ac", "1", "-c:a", "pcm_s16le", str(dst)],
                   check=True)
    return dst


def synthesize_variant(text: str, out_raw: Path, cfg: float | None, register: str) -> dict:
    spoken, rules = normalize_tts_text(text)
    t0 = time.time()
    tts_client.synthesize(spoken, out_raw, voice=VOICE, emotion_style=register,
                          cfg_scale=cfg, force=True, timeout=1800)
    gen_s = time.time() - t0
    return {"spoken_text": spoken, "normalization_rules": rules,
            "register": register, "cfg_scale": cfg,
            "gen_s": round(gen_s, 1), "raw_s": round(wav_duration(out_raw), 2),
            "words": len(re.findall(r"[A-Za-z0-9']+", spoken))}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", default="episode_015")
    ap.add_argument("--out", default=None)
    ap.add_argument("--only", choices=["intro", "story"], default=None)
    args = ap.parse_args()

    ep = PROJ / "episodes" / args.episode
    out = Path(args.out) if args.out else PROJ / "temp" / "tts_delivery_test"
    out.mkdir(parents=True, exist_ok=True)

    intro_text = (ep / "intro_transcript_spoken.txt").read_text(encoding="utf-8").strip()
    story_text = (ep / "tts_paragraphs" / "story_01" / "0001.txt").read_text(encoding="utf-8").strip()

    plan = {
        "intro": [
            ("intro_A_excited_cfg3.0", "(excited) " + intro_text, 3.0, "story"),
            ("intro_B_excited_animated_cfg3.5",
             "(excited) (animated) " + intro_text, 3.5, "story"),
        ],
        "story": [
            ("story_A_dramatic_cfg3.0", "(dramatic) " + story_text, 3.0, "story"),
            ("story_B_dramatic_cfg3.5", "(dramatic) " + story_text, 3.5, "story"),
        ],
    }

    tts_client.assert_engine()
    record: dict = {"out_dir": str(out), "engine": tts_client.engine_record(),
                    "speed_treatment": {"stop_duration": STOP_DURATION,
                                        "stop_silence": STOP_SILENCE,
                                        "tempo": TEMPO},
                    "variants": {}}

    # baselines: the audio this episode was actually rendered with
    for src, name in ((ep / "intro_authoritative.wav", "intro_CURRENT_baseline"),
                      (ep / "tts_paragraphs" / "story_01" / "0001.wav",
                       "story_CURRENT_baseline")):
        if src.exists():
            dst = out / f"{name}.wav"
            shutil.copy2(src, dst)
            record["variants"][name] = {
                "kind": "baseline (already rendered, current settings)",
                "dur_s": round(wav_duration(dst), 2),
                "silences": silence_stats(dst), "path": str(dst)}
            print(f"[BASE] {name}: {wav_duration(dst):.2f}s  {silence_stats(dst)}")

    for kind, items in plan.items():
        if args.only and args.only != kind:
            continue
        for name, text, cfg, register in items:
            raw = out / f"{name}_RAW.wav"
            info = synthesize_variant(text, raw, cfg, register)
            tight = tighten(raw, out / f"{name}.wav")
            info["tight_s"] = round(wav_duration(tight), 2)
            info["silences_raw"] = silence_stats(raw)
            info["silences_tight"] = silence_stats(tight)
            info["speedup"] = round(info["raw_s"] / info["tight_s"], 3) if info["tight_s"] else None
            info["path_raw"] = str(raw)
            info["path"] = str(tight)
            record["variants"][name] = info
            print(f"[GEN ] {name}: gen {info['gen_s']}s | raw {info['raw_s']}s -> "
                  f"tight {info['tight_s']}s ({info['speedup']}x) | "
                  f"gaps {info['silences_raw']['total_gap_s']}s -> "
                  f"{info['silences_tight']['total_gap_s']}s")
            print(f"       {info['path']}")

    (out / "delivery_test_report.json").write_text(
        json.dumps(record, indent=2), encoding="utf-8")
    print(f"\nreport: {out / 'delivery_test_report.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
