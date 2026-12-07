"""Render the A/B line set through the live Breeze TTS stack (:8769).

Uses the exact DRS call method (Test B): rounded-paren cue in the TTS text plus
the short mapped instruction in the separate `instruction` field, clone-only
reference, cfg 3.5, seed 42.

Writes per-line WAVs, a concat file, and a timing manifest.
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BASE = Path(r"F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories")
OUT = BASE / "cache/tts_engine_ab_s1mini/breeze"
SHIM = "http://127.0.0.1:8769/tts"
CURL = "C:/Windows/System32/curl.exe"


def probe(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True)
    return float(out.stdout.strip() or 0.0)


def synth(text: str, voice: Path, instruction: str | None, out: Path,
          cfg: float, seed: int) -> float:
    with tempfile.NamedTemporaryFile("w", suffix=".txt", encoding="utf-8",
                                     delete=False, dir=str(OUT)) as fh:
        fh.write(text)
        text_path = fh.name
    cmd = [CURL, "-sS", "--fail", "--max-time", "1800", "-X", "POST", SHIM,
           "-F", f"text=<{text_path}",
           "-F", f"voice_wav=@{voice}",
           "-F", "emotion=0",
           "-F", "condition_on_previous_text=false",
           "-F", f"cfg_scale={cfg}",
           "-F", f"seed={seed}",
           "-o", str(out)]
    if instruction:
        cmd += ["-F", f"instruction={instruction}"]
    t0 = time.time()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=1860)
    finally:
        try:
            Path(text_path).unlink()
        except OSError:
            pass
    if proc.returncode != 0 or not out.exists() or out.stat().st_size < 10000:
        raise RuntimeError(f"breeze call failed rc={proc.returncode}: {proc.stderr[-300:]}")
    gen_seconds = time.time() - t0
    return gen_seconds


def main() -> int:
    spec = json.loads((ROOT / "lines.json").read_text(encoding="utf-8"))
    voice = Path(spec["breeze_ref"])
    cfg = float(spec["breeze_cfg"])
    seed = int(spec["breeze_seed"])
    OUT.mkdir(parents=True, exist_ok=True)

    # Warm-up: registers the voice_id and normalises/transcribes the reference once,
    # so the timed runs measure steady-state generation, not first-call overhead.
    print("[warmup] registering reference + first call ...", flush=True)
    t0 = time.time()
    synth("Warm up line for the voice registration.", voice, None,
          OUT / "warmup.wav", cfg, seed)
    warm = time.time() - t0
    print(f"[warmup] {warm:.1f}s", flush=True)

    rows = []
    for item in spec["lines"]:
        out = OUT / f"line_{item['id']}.wav"
        if out.exists() and out.stat().st_size > 10000:
            dur = probe(out)
            rows.append({
                "id": item["id"], "label": item["label"], "cue": item["cue"],
                "text": item["breeze_text"], "instruction": item.get("breeze_instruction"),
                "wav": str(out), "gen_s": None, "audio_s": round(dur, 2),
                "rtf": None, "reused": True,
            })
            print(f"[breeze {item['id']}] reuse {dur:.1f}s", flush=True)
            continue
        print(f"[breeze {item['id']}] {item['label']} ...", flush=True)
        t0 = time.time()
        synth(item["breeze_text"], voice, item.get("breeze_instruction"), out, cfg, seed)
        gen = time.time() - t0
        dur = probe(out)
        rows.append({
            "id": item["id"], "label": item["label"], "cue": item["cue"],
            "text": item["breeze_text"], "instruction": item.get("breeze_instruction"),
            "wav": str(out), "gen_s": round(gen, 2), "audio_s": round(dur, 2),
            "rtf": round(gen / dur, 3) if dur else None,
        })
        print(f"   gen {gen:.1f}s | clip {dur:.1f}s | {gen / dur:.2f}x", flush=True)

    # ---- concat with 0.8 s gaps between lines ----
    gap = OUT / "_gap.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
                    "-i", "anullsrc=r=24000:cl=mono", "-t", "0.8",
                    "-c:a", "pcm_s16le", str(gap)], check=True)
    listing = OUT / "concat.txt"
    with listing.open("w", encoding="utf-8") as fh:
        for i, row in enumerate(rows):
            if i:
                fh.write(f"file '{gap.as_posix()}'\n")
            fh.write(f"file '{Path(row['wav']).as_posix()}'\n")
    bundle = OUT / "breeze_all_chunks.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
                    "-i", str(listing), "-c:a", "pcm_s16le", "-ar", "24000",
                    "-ac", "1", str(bundle)], check=True)

    total_gen = sum(r["gen_s"] for r in rows if r.get("gen_s"))
    total_audio = sum(r["audio_s"] for r in rows)
    manifest = {
        "engine": "Breeze TTS 2 (Q8_0) via shim :8769",
        "reference_wav": str(voice),
        "cfg_scale": cfg, "seed": seed,
        "warmup_s": round(warm, 2),
        "chunks": rows,
        "totals": {
            "chunks": len(rows),
            "gen_s": round(total_gen, 2),
            "audio_s": round(total_audio, 2),
            "rtf": round(total_gen / total_audio, 3) if total_audio else None,
            "gen_min": round(total_gen / 60, 2),
            "audio_min": round(total_audio / 60, 2),
        },
        "bundle_wav": str(bundle),
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(json.dumps(manifest["totals"], indent=2))
    print("bundle:", bundle)
    return 0


if __name__ == "__main__":
    sys.exit(main())
