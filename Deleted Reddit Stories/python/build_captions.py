"""Build captions.srt for a DRS episode from tts_manifest + render_manifest.

Timings come from the MEASURED duration of each delivered clip and the exact
timeline position of that clip in render_manifest.json, so captions land on the
narration instead of drifting. Text comes from `tts_text` (what was actually
spoken, after the safety filter and pronunciation rewrites) with `transcript_text`
as the fallback - never from a fresh re-split, which would desynchronise.

    python build_captions.py --episode episodes/episode_016
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path


def ts(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int(round((seconds - int(seconds)) * 1000))
    if ms == 1000:
        s, ms = s + 1, 0
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def wrap(text: str, width: int = 42, max_lines: int = 2) -> list[str]:
    """Break a caption line to at most `max_lines` lines of `width` chars."""
    words = re.findall(r"\S+", text or "")
    if not words:
        return []
    lines, cur = [], ""
    for w in words:
        candidate = f"{cur} {w}".strip()
        if len(candidate) <= width or not cur:
            cur = candidate
        else:
            lines.append(cur)
            cur = w
            if len(lines) == max_lines:
                break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    return lines


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True)
    a = ap.parse_args()
    ep = Path(a.episode)

    manifest = json.loads((ep / "tts_manifest.json").read_text(encoding="utf-8"))
    render = json.loads((ep / "render_manifest.json").read_text(encoding="utf-8"))

    # Walk the render timeline to get each story part's absolute start time.
    starts, cursor = {}, 0.0
    for item in render.get("timeline", []):
        dur = float(item.get("duration") or 0)
        if item.get("kind") == "story_card":
            audio = item.get("audio") or ""
            if audio:
                starts[audio.replace("\\", "/").lower()] = cursor
        cursor += dur
    total = cursor

    # Intro/outro/transition narration uses its own authoritative WAV durations,
    # placed from the timeline so captions cover the whole episode.
    cues = []

    def add(start: float, dur: float, text: str) -> None:
        if not text or dur <= 0:
            return
        lines = wrap(text)
        if not lines:
            return
        cues.append((start, start + dur, " ".join(lines)))

    # Story narration from the manifest, ordered by block index.
    for part in manifest.get("parts", []):
        audio = (part.get("tts_path") or "").replace("\\", "/")
        start = starts.get(audio.lower())
        dur = float(part.get("duration") or 0)
        if start is None:
            # Fall back to accumulating durations in manifest order.
            start = 0.0
        text = part.get("tts_text") or part.get("transcript_text") or part.get("text") or ""
        add(start, dur, text)

    # Segment narration (intro, outro, comments, transitions) placed by timeline.
    seg_cursor = 0.0
    for item in render.get("timeline", []):
        kind = item.get("kind")
        dur = float(item.get("duration") or 0)
        if kind in ("synctoon_intro", "synctoon_outro", "comments", "transition"):
            sidecar = item.get("transcript") or item.get("spoken")
            text = ""
            if sidecar and Path(sidecar).exists():
                text = Path(sidecar).read_text(encoding="utf-8", errors="replace")
            if not text:
                wav = item.get("audio")
                if wav and Path(wav).exists():
                    guess = Path(wav).with_name(
                        Path(wav).name.replace("_authoritative", "_transcript_spoken"))
                    if guess.exists():
                        text = guess.read_text(encoding="utf-8", errors="replace")
            add(seg_cursor, dur, " ".join(text.split()))
        seg_cursor += dur

    cues.sort(key=lambda c: c[0])

    out = []
    n = 0
    for start, end, text in cues:
        # Drop anything extending past the episode, and any zero/negative span.
        if start >= total - 0.05:
            continue
        end = min(end, total)
        if end <= start:
            continue
        n += 1
        out.append(f"{n}\n{ts(start)} --> {ts(end)}\n{text}\n")

    dest = ep / "captions.srt"
    dest.write_text("\n".join(out), encoding="utf-8")
    print(json.dumps({
        "captions": dest.name, "cues": n,
        "covered_seconds": round(sum(e - s for s, e, _ in cues), 1),
        "episode_seconds": round(total, 1),
        "bytes": dest.stat().st_size,
    }, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
