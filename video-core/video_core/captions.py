"""Local delivery artifacts. Caption timing is measured from narration, not WPS."""
from __future__ import annotations

from pathlib import Path
from textwrap import wrap

from .timeline import Timeline


def stamp(seconds: float) -> str:
    n = max(0, round(seconds*1000))
    hours, n = divmod(n, 3_600_000)
    minutes, n = divmod(n, 60_000)
    sec, ms = divmod(n, 1000)
    return f'{hours:02d}:{minutes:02d}:{sec:02d},{ms:03d}'


def write_captions_from_clips(clips, path: Path, offset: float = 0.0) -> Path:
    """Caption cues straight from the narration clips, in spoken order.

    The shot-library path can merge several narration clips into one visual beat, and the
    manifest records no per-shot clip list, so the shot timeline cannot always say which
    words belong to which second. The clips can: they ARE the audio in the mix, measured.
    Sauce ep001 (2026-12-09) hit this - 61 shots against 68 clips, 23 cues overlapping or
    overrunning - so the fallback times the cues from the clips and says so in the warnings.
    """
    rows: list[str] = []
    cursor = float(offset)
    for clip in clips:
        text = getattr(clip, "display_text", "") or getattr(clip, "text", "") or ""
        duration = float(getattr(clip, "duration_sec", 0.0) or 0.0)
        if duration <= 0:
            continue
        copy = "\n".join(wrap(text.strip(), width=52))
        if copy:
            rows.append(f"{len(rows)+1}\n{stamp(cursor)} --> {stamp(cursor + duration)}\n{copy}")
        cursor += duration
    if not rows:
        raise ValueError('episode has no speakable captions')
    path.write_text("\n\n".join(rows) + "\n", encoding="utf-8")
    return path


def write_captions(timeline: Timeline, path: Path) -> Path:
    rows=[]
    previous_end=0.0
    for shot in timeline.shots:
        if not shot.narration:
            continue
        begin=shot.start_sec
        end=begin+shot.narration.duration_sec
        if begin + 0.001 < previous_end or end > timeline.duration_sec + 0.001:
            raise ValueError('narration timestamps would overlap or overrun the episode')
        # A narration WAV may span multiple visual sub-shots; it is one caption cue.
        copy='\n'.join(wrap(shot.narration.display_text, width=52))
        if copy:
            rows.append(f'{len(rows)+1}\n{stamp(begin)} --> {stamp(end)}\n{copy}')
        previous_end=end
    if not rows:
        raise ValueError('episode has no speakable captions')
    path.write_text('\n\n'.join(rows)+'\n',encoding='utf-8')
    return path
