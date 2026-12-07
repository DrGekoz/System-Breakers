#!/usr/bin/env python
"""Emotional-tag test output for Deleted Reddit Stories (Higgs Audio v3 TTS).

Generates ONE WAV per Higgs TTS vocal-event tag through the real shim
(:8769) with the canonical DRS narrator voice, so every tag type can
be listened to side by side.

Voice : voice_refs/split_node_joe_williams.wav  (DRS DEFAULT_VOICE)
Engine: Higgs Audio v3 TTS 4B (audiocpp_server on :8090) via python/tts_client.py (curl multipart)
Register: "story" (unrestricted vocabulary - all 32 tags permitted)

Clips:
  control_notag_emotion0   no tag, emotion=0 (title/warning behaviour)
  control_notag_cfg3.5     no tag, story register, cfg 3.5 (current story read)
  delivery_excited         leading (excited) cue, story register, cfg 3.0
  tag_01..tag_32           one clip per tag in the full vocabulary
  reg_comments             comments register + (chuckle)
  reg_documentary          documentary register + (clears throat)

Report: <out>/emotion_tag_test_report.json
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

PROJ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJ / "python"))

sys.path.insert(0, str(PROJ.parent))
import tts_client  # noqa: E402
from ffmpeg_tools import FFMPEG, FFPROBE  # noqa: E402
from breeze_emotion import RELIABLE_TAGS, EXTRA_TAGS  # noqa: E402

VOICE = Path(r"F:/aaaaaVIBECODING/System Breakers/voice_refs/split_node_joe_williams.wav")
OUT = PROJ / "temp" / "emotion_tag_test"

# One fixed sentence so every tag is comparable.
SENTENCE = ("The door was already open when I got home, "
            "and I knew something was wrong.")


def synthesize_raw(text: str, out: Path, register: str | None,
                   cfg: float, emotion: int | None) -> dict:
    """Direct shim call with full control (register, cfg, emotion flag)."""
    out.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    with tempfile.NamedTemporaryFile("w", suffix=".txt", encoding="utf-8",
                                     delete=False, dir=str(out.parent)) as fh:
        fh.write(text)
        text_path = fh.name
    try:
        cmd = [
            "curl", "-sS", "--fail", "--retry", "3", "--retry-delay", "2",
            "--max-time", "600", "-X", "POST", tts_client.TTS_ENDPOINT,
            "-F", f"text=<{text_path}",
            "-F", f"voice_wav=@{VOICE}",
        ]
        if register:
            cmd += ["-F", f"emotion_style={register}"]
        if emotion is not None:
            cmd += ["-F", f"emotion={emotion}"]
        if cfg is not None:
            cmd += ["-F", f"cfg_scale={cfg}"]
        cmd += ["-o", str(out)]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=660)
        if proc.returncode != 0:
            raise RuntimeError(f"shim failed: {proc.stderr.strip()[-300:]}")
    finally:
        try:
            import os
            os.unlink(text_path)
        except OSError:
            pass
    gen_s = time.time() - t0
    dur = float(subprocess.check_output(
        [FFPROBE, "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(out)], text=True).strip() or 0)
    vol = subprocess.run(
        [FFMPEG, "-i", str(out), "-af", "volumedetect", "-f", "null", "-"],
        capture_output=True, text=True)
    m = re.search(r"mean_volume: (-?[0-9.]+) dB", vol.stderr)
    peak = re.search(r"max_volume: (-?[0-9.]+) dB", vol.stderr)
    return {
        "text_sent": text,
        "register": register,
        "cfg_scale": cfg,
        "emotion_flag": emotion,
        "gen_s": round(gen_s, 1),
        "dur_s": round(dur, 2),
        "bytes": out.stat().st_size,
        "mean_db": float(m.group(1)) if m else None,
        "peak_db": float(peak.group(1)) if peak else None,
        "sha256_16": hashlib.sha256(out.read_bytes()).hexdigest()[:16],
        "path": str(out),
    }


def main() -> int:
    tts_client.assert_engine()
    info = tts_client.health()
    OUT.mkdir(parents=True, exist_ok=True)

    jobs: list[tuple[str, str, str | None, float, int | None]] = []
    # controls + pipeline deliveries
    jobs.append(("control_notag_emotion0", SENTENCE, None, 2.0, 0))
    jobs.append(("control_notag_story_cfg35", SENTENCE, "story", 3.5, None))
    jobs.append(("delivery_excited", "(excited) " + SENTENCE, "story", 3.0, None))
    # every tag in the vocabulary (story register: full vocabulary allowed)
    for i, tag in enumerate(RELIABLE_TAGS + EXTRA_TAGS, 1):
        jobs.append((f"tag_{i:02d}_{tag.replace(' ', '_')}",
                     f"({tag}) {SENTENCE}", "story", 3.0, None))
    # register-specific demos
    jobs.append(("reg_comments_chuckle", "(chuckle) " + SENTENCE, "comments", 3.0, None))
    jobs.append(("reg_documentary_clearsthroat", "(clears throat) " + SENTENCE,
                 "documentary", 3.0, None))

    report = {
        "engine": tts_client.engine_record(),
        "voice": str(VOICE),
        "voice_sha16": hashlib.sha256(VOICE.read_bytes()).hexdigest()[:16],
        "sentence": SENTENCE,
        "reliable_tags": list(RELIABLE_TAGS),
        "extra_tags": list(EXTRA_TAGS),
        "shim_emotion_mode": info.get("emotion_mode"),
        "clips": [],
    }

    for name, text, register, cfg, emotion in jobs:
        out = OUT / f"{name}.wav"
        try:
            rec = synthesize_raw(text, out, register, cfg, emotion)
            rec["name"] = name
            report["clips"].append(rec)
            print(f"[OK] {name}: {rec['dur_s']}s mean {rec['mean_db']}dB "
                  f"peak {rec['peak_db']}dB gen {rec['gen_s']}s", flush=True)
        except Exception as exc:  # noqa: BLE001 - record and keep going
            print(f"[FAIL] {name}: {exc}", flush=True)
            report["clips"].append({"name": name, "error": str(exc)[:300]})

    (OUT / "emotion_tag_test_report.json").write_text(
        json.dumps(report, indent=2), encoding="utf-8")
    ok = sum(1 for c in report["clips"] if "error" not in c)
    print(f"\n{ok}/{len(report['clips'])} clips OK -> {OUT}")
    print(f"report: {OUT / 'emotion_tag_test_report.json'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
