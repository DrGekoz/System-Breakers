"""Render the A/B line set through Fish/OpenAudio S1-mini (local, fish-speech 3.0).

Model + codec are loaded ONCE and the reference prompt tokens are encoded once,
so the per-line timings measure generation only. Run it with a clean environment
(Hermes exports PYTHONPATH at its own site-packages, which shadows this venv):

    env -u PYTHONPATH -u PYTHONHOME F:/fish-venv/Scripts/python.exe run_fish.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import torch

from fish_speech.models.text2semantic.inference import (
    decode_to_audio,
    encode_audio,
    generate_long,
    init_model,
    load_codec_model,
    resolve_codec_path,
)

ROOT = Path(__file__).resolve().parent
BASE = Path(r"F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories")
OUT = BASE / "cache/tts_engine_ab_s1mini/fish"
SEED = 42


def probe(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)],
        capture_output=True, text=True)
    return float(out.stdout.strip() or 0.0)


def synth(text: str, model, decode_one_token, codec, device, precision,
          prompt_text: str, prompt_tokens, out: Path) -> tuple[float, int]:
    """Generate one line, decode to wav, return (sample_rate, frames)."""
    import numpy as np
    import soundfile as sf

    torch.manual_seed(SEED)
    if torch.cuda.is_available():
        torch.cuda.manual_seed(SEED)

    codes = []
    written = None
    for response in generate_long(
        model=model,
        device=device,
        decode_one_token=decode_one_token,
        text=text,
        num_samples=1,
        top_p=0.7,
        top_k=30,
        temperature=0.7,
        compile=False,
        iterative_prompt=True,
        chunk_length=200,
        prompt_text=[prompt_text],
        prompt_tokens=[prompt_tokens],
    ):
        if response.action == "sample":
            codes.append(response.codes)
        elif response.action == "next":
            if codes:
                merged = torch.cat(codes, dim=1)
                audio = decode_to_audio(merged.to(device), codec)
                arr = audio.cpu().float().numpy()
                sf.write(str(out), arr, codec.sample_rate)
                written = arr.shape[-1]
            codes = []
    if not written:
        raise RuntimeError("no audio produced")
    return codec.sample_rate, written


def main() -> int:
    spec = json.loads((ROOT / "lines.json").read_text(encoding="utf-8"))
    checkpoint = Path(spec["fish_checkpoint"])
    ref_audio = Path(spec["fish_ref"])
    prompt_text = (ref_audio.parent / "ref_prompt_text.txt").read_text(encoding="utf-8").strip()

    device = "cuda"
    precision = torch.bfloat16
    OUT.mkdir(parents=True, exist_ok=True)

    print("[load] model + codec ...", flush=True)
    t0 = time.time()
    model, decode_one_token = init_model(checkpoint, device, precision, compile=False)
    with torch.device(device):
        model.setup_caches(max_batch_size=1, max_seq_len=model.config.max_seq_len,
                           dtype=next(model.parameters()).dtype)
    codec = load_codec_model(resolve_codec_path(checkpoint, None), device, precision)
    prompt_tokens = encode_audio(ref_audio, codec, device).cpu()
    load_s = time.time() - t0
    torch.cuda.synchronize()
    print(f"[load] {load_s:.1f}s | prompt tokens {tuple(prompt_tokens.shape)}", flush=True)

    rows = []
    for item in spec["lines"]:
        out = OUT / f"line_{item['id']}.wav"
        print(f"[fish {item['id']}] {item['label']} ...", flush=True)
        t0 = time.time()
        sr, frames = synth(item["fish_text"], model, decode_one_token, codec,
                           device, precision, prompt_text, prompt_tokens, out)
        gen = time.time() - t0
        dur = probe(out)
        rows.append({
            "id": item["id"], "label": item["label"], "cue": item["cue"],
            "text": item["fish_text"], "wav": str(out),
            "gen_s": round(gen, 2), "audio_s": round(dur, 2),
            "rtf": round(gen / dur, 3) if dur else None,
        })
        print(f"   gen {gen:.1f}s | clip {dur:.1f}s | {gen / dur:.2f}x", flush=True)

    gap = OUT / "_gap.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "lavfi",
                    "-i", f"anullsrc=r={sr}:cl=mono", "-t", "0.8",
                    "-c:a", "pcm_s16le", str(gap)], check=True)
    listing = OUT / "concat.txt"
    with listing.open("w", encoding="utf-8") as fh:
        for i, row in enumerate(rows):
            if i:
                fh.write(f"file '{gap.as_posix()}'\n")
            fh.write(f"file '{Path(row['wav']).as_posix()}'\n")
    bundle = OUT / "fish_s1mini_all_chunks.wav"
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
                    "-i", str(listing), "-c:a", "pcm_s16le", "-ar", str(sr),
                    "-ac", "1", str(bundle)], check=True)

    total_gen = sum(r["gen_s"] for r in rows)
    total_audio = sum(r["audio_s"] for r in rows)
    manifest = {
        "engine": "Fish/OpenAudio S1-mini (fish-speech 3.0.0, bf16, local)",
        "checkpoint": str(checkpoint),
        "reference_wav": str(ref_audio),
        "reference_text": prompt_text,
        "sampling": {"temperature": 0.7, "top_p": 0.7, "top_k": 30, "seed": SEED,
                     "chunk_length": 200, "iterative_prompt": True},
        "load_s": round(load_s, 2),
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
