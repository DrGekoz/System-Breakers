"""Review (and optionally set/approve) an episode's thumbnail phrase.

Compact, complete story titles under four words may be used exactly as the
thumbnail caption. Longer phrases must be coherent 4-7 word titles/captions.
The phrase is rendered INTO the image by the model (no overlay), and a human/
agent must read it and confirm it makes sense BEFORE image generation.
`thumbnail_codex.py` enforces the rule and `phrase_reviewed` gate.

Usage:
    # show the phrase and whether it passes the rule
    python tools/drs_review_thumbnail_phrase.py --episode episodes/episode_024

    # replace the phrase (you must judge it makes sense), then mark reviewed
    python tools/drs_review_thumbnail_phrase.py --episode episodes/episode_024 \
        --set "Fused To The Tree"

    # approve the current phrase after reading it
    python tools/drs_review_thumbnail_phrase.py --episode episodes/episode_024 --approve

The tool NEVER approves a phrase that fails the 4-7 word coherence rule.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
PY = HERE.parents[1] / "python"
sys.path.insert(0, str(PY))

from thumbnail_phrase_rules import coherent, coherent_title_phrase, review_reason  # noqa: E402


def _rebuild_prompt(scene: str, phrase: str) -> str:
    """Same prompt shape as master_episode_pipeline.thumbnail_analysis()."""
    return (
        "Dark cinematic horror YouTube thumbnail, 16:9. "
        f"{scene}. "
        "Moody low-key lighting, deep shadows, cold desaturated grade, subtle film grain, "
        "high detail, the subject dominant in frame with clear empty space for the title text. "
        f"Render this exact short phrase as large bold thumbnail text, spelled EXACTLY: {phrase.upper()}. "
        "No other text, no subtitles, no watermarks, no logos."
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True)
    ap.add_argument("--set", dest="set_phrase", default=None,
                    help="replace the phrase with this text, then mark reviewed")
    ap.add_argument("--approve", action="store_true",
                    help="mark the current phrase reviewed after you have read it")
    args = ap.parse_args()

    ep = Path(args.episode)
    path = ep / "thumbnail_prompt_analysis.json"
    if not path.exists():
        raise SystemExit(f"missing {path}; run the thumbnail analysis first")
    data = json.loads(path.read_text(encoding="utf-8"))

    if args.set_phrase:
        words = re.findall(r"[A-Za-z]+", args.set_phrase)
        data["words"] = words
        data["phrase"] = " ".join(words)
        data["prompt"] = _rebuild_prompt(str(data.get("scene") or ""), " ".join(words))
        data["phrase_reviewed"] = False  # a new phrase must be re-approved

    phrase = str(data.get("phrase") or "").strip()
    words = phrase.split()
    final_title = str(data.get("final_story_title") or "").strip()
    ok = coherent(words) or (
        phrase == final_title and coherent_title_phrase(words)
    )
    print(json.dumps({
        "episode": ep.name,
        "phrase": phrase,
        "words": len(words),
        "coherent": ok,
        "reason": review_reason(words),
        "phrase_reviewed": bool(data.get("phrase_reviewed")),
        "final_story_title": data.get("final_story_title"),
    }, indent=2, ensure_ascii=False))

    if args.set_phrase or args.approve:
        if not ok:
            raise SystemExit(f"REFUSED: phrase {phrase!r} fails the rule ({review_reason(words)})")
        data["phrase_reviewed"] = True
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"[REVIEWED] {ep.name}: {phrase!r}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
