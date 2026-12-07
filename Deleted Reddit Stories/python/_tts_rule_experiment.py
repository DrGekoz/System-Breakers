"""Which TTS normalisation rules are still needed on Higgs TTS?

Each rule in tts_sentence_utils.normalize_tts_text exists because an older engine
mispronounced something. This script tests them empirically against the engine we
actually ship now:

  1. synthesise the RAW sentence (no normalisation)
  2. synthesise the NORMALISED sentence (production path)
  3. transcribe both with faster-whisper
  4. compare - if the raw read already matches the intended spoken form, the rule
     is obsolete and can be dropped (and the on-screen/card text can stay closer
     to the source).

Nothing here writes into an episode. Output goes to cache/tts_rule_experiment/.

    python python/_tts_rule_experiment.py
    python python/_tts_rule_experiment.py --only clock,ordinal
"""
import argparse
import glob
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

# ctranslate2 needs the CUDA 12 DLLs bundled in the Hermes venv, not Torch's CUDA 13.
for _d in glob.glob(r"C:/Users/josep/AppData/Local/hermes/hermes-agent/venv/Lib/site-packages/nvidia/*/bin"):
    if _d not in os.environ.get("PATH", ""):
        os.environ["PATH"] = _d + os.pathsep + os.environ.get("PATH", "")

import tts_client  # noqa: E402
import tts_sentence_utils as tsu  # noqa: E402

WORK = ROOT / "cache" / "tts_rule_experiment"
VOICE = tts_client.DEFAULT_VOICE

# (key, what the rule is for, raw text as the author wrote it, the spoken form the
#  rule is trying to force)
CASES = [
    ("honorific", "Mr./Dr./Ms./Mrs. spoken as words",
     "Mr. Hartley said Dr. Vance was late again.", "mister ... doctor"),
    ("clock", "3:02am -> three oh two am",
     "It was 3:02am when I finally woke up.", "three oh two a m"),
    ("year_ctx", "2005 in a date context -> two thousand and five",
     "We moved there in August 2005 and never left.", "two thousand and five"),
    ("year_plain", "control: a number that only looks like a year",
     "The crate weighed 2005 pounds in total.", "two thousand and five OR 2005"),
    ("mom", "mom -> mum",
     "My mom called me at midnight and hung up.", "mum"),
    ("stutter", "I-I -> letter SOUND repeated, not the letter name",
     "W-we have to leave right now, before he gets back.", "wuh-we (NOT double-you-we)"),
    ("ordinal", "23rd -> twenty-third",
     "On January 23rd, 2011, I left home for good.", "twenty-third"),
    ("hum", "HMMMMM -> hmmm",
     "HMMMMMM, she said, completely unconvinced.", "hmmm"),
    ("link", "reddit link boilerplate removed entirely",
     "here is the link to the previous post: https://www.reddit.com/r/nosleep/comments/abc123/x/",
     "(removed)"),
    ("emdash", "em dash -> full stop (layout)",
     "I ran\u2014fast\u2014and never looked back.", "I ran. fast. and ..."),
    ("possessive", "\"n't\"/'s contractions left intact",
     "Her mother's car wouldn't start, so she didn't wait.", "unchanged"),
    ("numbers", "plain numbers left alone",
     "There were 47 of them and 3 got away.", "forty seven / three"),
]


def safety_case():
    """Pick a real term out of the safety map so the case is not invented."""
    try:
        data = json.loads((ROOT / "python" / "tts_safety_words.json").read_text(encoding="utf8"))
    except Exception:
        return None
    # The file is {"_comment": ..., "terms": {term: {...}}} - the terms live under
    # "terms", not at the top level (a top-level scan picks up the meta keys).
    terms = (data.get("terms") or {}) if isinstance(data, dict) else {}
    for t in terms:
        if isinstance(t, str) and t.isalpha() and len(t) > 3:
            return ("safety", "policy-trigger vocabulary spoken as letter-words",
                    f"He said she was a {t} and then walked off.", f"{t} -> letter-words")
    return None


def whisper_model():
    """small.en, CPU by default.

    CUDA float16 was tried and hung during model init on this box (it stalled
    before the first transcript with no error), and CPU int8 finishes this
    experiment's handful of clips quickly enough that the GPU is not worth the
    risk. Set DRS_WHISPER_DEVICE=cuda to try it.
    """
    from faster_whisper import WhisperModel
    dev = os.environ.get("DRS_WHISPER_DEVICE", "cpu")
    if dev == "cuda":
        try:
            return WhisperModel("small.en", device="cuda", compute_type="float16"), "cuda/float16"
        except Exception as exc:
            print(f"[WHISPER] cuda unavailable ({exc}); falling back to cpu", flush=True)
    return WhisperModel("small.en", device="cpu", compute_type="int8"), "cpu/int8"


def heard(model, wav: Path) -> str:
    segs, _ = model.transcribe(str(wav), language="en", beam_size=5, vad_filter=True)
    return " ".join(s.text.strip() for s in segs).strip()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default=None, help="comma-separated rule keys")
    args = ap.parse_args()
    WORK.mkdir(parents=True, exist_ok=True)

    cases = CASES + ([safety_case()] if safety_case() else [])
    if args.only:
        want = {k.strip() for k in args.only.split(",")}
        cases = [c for c in cases if c[0] in want]

    print(f"[RULES] {len(cases)} cases | voice={VOICE.name}")
    model, dev = whisper_model()
    print(f"[WHISPER] {dev}\n", flush=True)

    rows = []
    for key, label, raw, expected in cases:
        norm, _ = tsu.normalize_tts_text(raw)
        row = {"key": key, "label": label, "raw": raw, "expected": expected,
               "normalised": norm}
        for tag, text in (("raw", raw), ("norm", norm)):
            out = WORK / f"{key}.{tag}.wav"
            t0 = time.time()
            try:
                tts_client.synthesize(text, out, voice=VOICE, emotion_style=None,
                                      delivery=None, force=True, timeout=300)
                row[f"{tag}_secs"] = round(time.time() - t0, 1)
                row[f"{tag}_heard"] = heard(model, out)
            except Exception as exc:
                row[f"{tag}_heard"] = f"ERROR {exc}"
        print(f"--- {key}: {label}")
        print(f"    raw  IN : {raw[:96]}")
        print(f"    raw  OUT: {row.get('raw_heard','')[:110]}")
        print(f"    norm IN : {norm[:96]}")
        print(f"    norm OUT: {row.get('norm_heard','')[:110]}")
        print(f"    want    : {expected}\n", flush=True)
        rows.append(row)

    out_path = WORK / "results.json"
    # MERGE, never clobber: a `--only` re-run of one case must not wipe the full
    # sweep (it did, the first time this was used).
    merged: dict[str, dict] = {}
    if out_path.exists():
        try:
            for r in json.loads(out_path.read_text(encoding="utf-8")):
                merged[r.get("key", "")] = r
        except Exception:
            pass
    for r in rows:
        merged[r["key"]] = r
    merged = {k: v for k, v in merged.items() if k}
    out_path.write_text(json.dumps(list(merged.values()), indent=2, ensure_ascii=False),
                        encoding="utf-8")
    print(f"[DONE] {len(rows)} cases this run, {len(merged)} stored -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
