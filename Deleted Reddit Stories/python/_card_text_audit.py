"""One-off: how many cards rendered the TTS wording instead of the source text.

Compares the spoken split against the display split for every story in every
episode. Any block that differs is a card that showed pronunciation rewrites on
screen (dates, numbers, honorifics) instead of the story's own words.

    python python/_card_text_audit.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import tts_sentence_utils as tsu  # noqa: E402

print(f"{'ep':<7}{'stories':<9}{'blocks':<8}{'cards showing spoken wording'}")
tot_blocks = tot_bad = 0
for n in range(5, 16):
    ep = ROOT / "episodes" / f"episode_{n:03d}"
    trs = sorted(p for p in ep.glob("story_*_transcript.txt"))
    if not trs:
        continue
    bad = blocks = 0
    sample = None
    for tr in trs:
        t = tr.read_text(encoding="utf-8", errors="replace")
        sp = tsu.split_tts_paragraphs(t)
        dp = tsu.split_tts_paragraphs(t, spoken=False)
        if len(sp) != len(dp):
            print(f"  {tr.stem}: SPLIT MISMATCH spoken={len(sp)} display={len(dp)}")
            continue
        blocks += len(sp)
        for a, b in zip(sp, dp):
            if a.strip() != b.strip():
                bad += 1
                if sample is None:
                    sample = (b.strip()[:56], a.strip()[:56])
    tot_blocks += blocks
    tot_bad += bad
    print(f"ep{n:03d}  {len(trs):<9}{blocks:<8}{bad}")
    if sample:
        print(f"        source : {sample[0]!r}")
        print(f"        showed : {sample[1]!r}")
print(f"\nTOTAL: {tot_bad} of {tot_blocks} cards rendered the spoken wording instead of the source text")
