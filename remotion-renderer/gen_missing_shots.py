#!/usr/bin/env python3
"""Generate missing shot images for ep003 (the carry-forward duplicates bug).

For every narration index WITHOUT a dedicated shotNN_*.png, build a prompt
from the narration text (via crayon_lore._build_shot_prompt with a minimal
shot dict) and generate a real image via the pipeline's own provider layer
(IMAGE_BACKEND=fal by default here - can override via env).

Saves as shotNN_text.png matching the existing naming convention so the
rebuilt manifest picks them up and no long stretch reuses one image.

Usage:
  IMAGE_BACKEND=fal python gen_missing_shots.py <episode_dir>
"""
import json
import os
import re
import sys
from pathlib import Path

EP = Path(sys.argv[1] if len(sys.argv) > 1 else
          r"F:\aaaaaVIBECODING\System Breakers\Crayon Lore\episodes\ep003")
os.environ.setdefault("IMAGE_BACKEND", "fal")

# import the pipeline module (its dir must be on sys.path)
PIPE_DIR = Path(r"F:\aaaaaVIBECODING\System Breakers\Crayon Lore")
sys.path.insert(0, str(PIPE_DIR))
sys.path.insert(0, str(PIPE_DIR.parent))  # for providers, pixabay_music etc

import crayon_lore as cl  # noqa: E402

STOP = {"the", "a", "an", "of", "to", "in", "on", "at", "and", "or", "but",
        "was", "were", "had", "has", "have", "he", "she", "it", "they", "them",
        "his", "her", "their", "that", "this", "with", "from", "for", "by",
        "as", "not", "no", "so", "if", "then", "there", "when", "what", "who",
        "which", "you", "your", "i", "we", "us", "our", "me", "my", "is",
        "are", "be", "been", "will", "would", "could", "should", "can", "do",
        "did", "does", "all", "one", "two", "some", "more", "most", "just",
        "also", "very", "really", "about", "into", "out", "up", "down", "over",
        "like", "because", "after", "before", "said", "say", "says", "chapter",
        "question", "kind", "miracle"}


def slug_from_text(text: str) -> str:
    toks = re.findall(r"[a-z0-9']+", text.lower())
    keep = [t for t in toks if t not in STOP and len(t) > 2]
    if not keep:
        keep = [t for t in toks if len(t) > 2][:5]
    return "_".join(keep[:6]) or "scene"


def build_prompt(text: str, idx: int) -> str:
    """A simple cinematic prompt from the narration text, matching the show's
    Crayon Lore style (arcane fantasy documentary)."""
    clean = re.sub(r"\s+", " ", text).strip()
    return (
        f"Cinematic documentary still, dark arcane fantasy world of the Duck "
        f"Pope and Broccolini Biceps. Scene: {clean} "
        f"High detail, moody volumetric light, painterly, no text, no words."
    )


def main():
    nm = json.loads((EP / "tts" / "narration_map.json").read_text(encoding="utf-8"))
    int_texts = {}
    for k, v in nm.items():
        try:
            int_texts[int(k)] = v
        except ValueError:
            pass

    # existing shot indices
    existing = set()
    for f in EP.glob("shot*.png"):
        m = re.match(r"shot(\d+)_", f.name)
        if m:
            existing.add(int(m.group(1)) - 1)

    missing = sorted(i for i in int_texts if i not in existing)
    print(f"[GEN] {len(missing)} missing shot indices: {missing}")
    if not missing:
        print("[GEN] nothing to do")
        return

    # Parallel codex generation (Joe 2026-08-09 benchmark: peak ~20 workers)
    from concurrent.futures import ThreadPoolExecutor
    workers = int(os.environ.get("IMAGE_CONCURRENCY", "10"))

    def gen_one(idx):
        text = int_texts.get(idx, "")
        if not text:
            return idx, False, "no text"
        seq = idx + 1
        slug = slug_from_text(text)
        out = EP / f"shot{seq:02d}_{slug}.png"
        if out.is_file() and out.stat().st_size > 1000:
            return idx, True, "exists"
        prompt = build_prompt(text, idx)
        seed = 1000 + idx * 7
        try:
            good = cl._krea_generate(prompt, seed, str(out))
            if good and out.is_file() and out.stat().st_size > 1000:
                return idx, True, out.name
            return idx, False, "no output"
        except Exception as e:
            return idx, False, str(e)[:100]

    ok = fail = 0
    with ThreadPoolExecutor(max_workers=workers) as ex:
        futs = {ex.submit(gen_one, i): i for i in missing}
        for fut in futs:
            idx, good, msg = fut.result()
            if good:
                ok += 1
                print(f"[GEN] shot{idx+1:02d} OK ({msg})")
            else:
                fail += 1
                print(f"[GEN] shot{idx+1:02d} FAIL: {msg}")
    print(f"[GEN] done: {ok} ok, {fail} failed")


if __name__ == "__main__":
    main()
