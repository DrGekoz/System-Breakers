"""Render the A/B line set through a running Fish/OpenAudio S1-mini api_server.

Posts the DRS action lines (each already carrying its S1 marker) to
http://127.0.0.1:8095/v1/tts with the exact same 30 s slice of the DRS
reference clip, then concatenates the chunks and records per-chunk timings.

Run with the fish venv (needs ormsgpack + requests):
    env -u PYTHONPATH -u PYTHONHOME F:/fish-venv/Scripts/python.exe run_fish_server.py
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path

import ormsgpack
import requests

ROOT = Path(__file__).resolve().parent
OUT = Path(r"F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/cache/tts_engine_ab_s1mini/fish")
URL = "http://127.0.0.1:8095/v1/tts"
SR = 24000


def probe(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True)
    return float(out.stdout.strip() or 0.0)


def main() -> int:
    spec = json.loads((ROOT / "lines.json").read_text(encoding="utf-8"))
    ref = Path(spec["fish_ref"])
    ref_text = (ref.parent / "ref_prompt_text.txt").read_text(encoding="utf-8").strip()
    ref_bytes = ref.read_bytes()
    OUT.mkdir(parents=True, exist_ok=True)

    rows = []
    for item in spec["lines"]:
        out = OUT / f"line_{item['id']}.wav"
        if out.exists() and out.stat().st_size > 10000:
            dur = probe(out)
            print(f"[fish {item['id']}] reuse {dur:.1f}s", flush=True)
            rows.append({"id": item["id"], "label": item["label"], "cue": item["cue"],
                         "text": item["fish_text"], "wav": str(out),
                         "gen_s": None, "audio_s": round(dur, 2), "rtf": None,
                         "reused": True})
            continue
        payload = {
            "text": item["fish_text"],
            "references": [{"audio": ref_bytes, "text": ref_text}],
            "max_new_tokens": 1024,
            "top_p": 0.7,
            "repetition_penalty": 1.2,
            "temperature": 0.7,
            "format": "wav",
            "normalize": True,
            "use_memory_cache": "on",
            "seed": 42,
            "streaming": False,
        }
        print(f"[fish {item['id']}] {item['label']} ...", flush=True)
        t0 = time.time()
        r = requests.post(URL, data=ormsgpack.packb(payload),
                          headers={"Content-Type": "application/msgpack"}, timeout=1800)
        gen = time.time() - t0
        if r.status_code != 200:
            print(f"   FAIL {r.status_code} {r.text[:200]}", flush=True)
            return 1
        out.write_bytes(r.content)
        dur = probe(out)
        rows.append({"id": item["id"], "label": item["label"], "cue": item["cue"],
                     "text": item["fish_text"], "wav": str(out),
                     "gen_s": round(gen, 2), "audio_s": round(dur, 2),
                     "rtf": round(gen / dur, 3) if dur else None})
        print(f"   gen {gen:.1f}s | clip {dur:.1f}s | {gen / dur:.2f}x", flush=True)

    gap = OUT / "_gap.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
                    "-i", f"anullsrc=r={SR}:cl=mono", "-t", "0.8",
                    "-c:a", "pcm_s16le", str(gap)], check=True)
    listing = OUT / "concat.txt"
    with listing.open("w", encoding="utf-8") as fh:
        for i, row in enumerate(rows):
            if i:
                fh.write(f"file '{gap.as_posix()}'\n")
            fh.write(f"file '{Path(row['wav']).as_posix()}'\n")
    bundle = OUT / "fish_s1mini_all_chunks.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
                    "-i", str(listing), "-c:a", "pcm_s16le", "-ar", str(SR),
                    "-ac", "1", str(bundle)], check=True)

    total_gen = sum(r["gen_s"] for r in rows if r.get("gen_s"))
    total_audio = sum(r["audio_s"] for r in rows)
    manifest = {
        "engine": "Fish/OpenAudio S1-mini (api_server :8095, half)",
        "reference_wav": str(ref), "reference_text": ref_text,
        "chunks": rows,
        "totals": {"chunks": len(rows), "gen_s": round(total_gen, 2),
                   "audio_s": round(total_audio, 2),
                   "rtf": round(total_gen / total_audio, 3) if total_audio else None,
                   "gen_min": round(total_gen / 60, 2),
                   "audio_min": round(total_audio / 60, 2)},
        "bundle_wav": str(bundle),
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(json.dumps(manifest["totals"], indent=2))
    print("bundle:", bundle)
    return 0


if __name__ == "__main__":
    sys.exit(main())
