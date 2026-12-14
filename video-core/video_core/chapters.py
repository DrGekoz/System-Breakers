"""YouTube chapter markers for any GEKZ show, derived from the voiced clips.

Every show knows its script sections (cold open / items / sign-off) and every voiced line's
text and measured duration, so a chapter boundary is the clip that opens that section - never
a guessed percentage of the runtime.

`build()` returns [(seconds, title)] for sections that could be located, and the description
block that goes above `Sources:`. A section that cannot be located is skipped with a warning
rather than given a fabricated timestamp: YouTube needs >= 3 chapters, all >= 10s apart, with
the first at 0:00.
"""
from __future__ import annotations

import re

MIN_GAP = 10.0


def _norm(word: str) -> str:
    return re.sub(r'[^a-z0-9]', '', word.lower())


def _tokens(text: str, limit: int = 12) -> list[str]:
    out = [_norm(w) for w in re.findall(r"[A-Za-z0-9']+", text or '')]
    return [w for w in out if len(w) > 1][:limit]


def _stamp(seconds: float) -> str:
    minutes, secs = divmod(int(round(seconds)), 60)
    return f'{minutes}:{secs:02d}'


def _locate(paragraph: str, clips: list[tuple[str, float]], cursor: int) -> tuple[int, float] | None:
    """(clip index, fraction into that clip) where this paragraph starts being voiced.

    A section usually opens mid-clip (the previous section's last sentence shares the clip),
    so search the whole clip, not just its first words, and place the boundary by the word's
    share of the clip's duration.
    """
    want = _tokens(paragraph, 8)
    if not want:
        return None
    for offset in (0, 1, 2):
        for size in (4, 3, 2):
            needle = want[offset:offset + size]
            if len(needle) < size:
                continue
            for i in range(cursor, len(clips)):
                toks = _tokens(clips[i][0], 10_000)
                for j in range(len(toks) - size + 1):
                    if toks[j:j + size] == needle:
                        return i, j / max(1, len(toks))
    return None


def build(script: list[dict], clips: list[tuple[str, float]]) -> tuple[list[tuple[float, str]], list[str]]:
    """Return ([(seconds, title)], warnings) for the episode's script sections."""
    starts, t = [], 0.0
    for _, dur in clips:
        starts.append(t)
        t += dur

    chapters, warnings, cursor = [], [], 0
    for section in script or []:
        paragraphs = section.get('paragraphs') or []
        if not paragraphs:
            continue
        title = (section.get('paragraph_title') or section.get('title') or '').strip()
        if not title:
            continue
        index = _locate(paragraphs[0], clips, cursor)
        if index is None:
            warnings.append(f'chapter skipped (opening not found in the voiced clips): {title}')
            continue
        clip_index, fraction = index
        cursor = clip_index
        chapters.append((starts[clip_index] + clips[clip_index][1] * fraction, title))

    if not chapters:
        return [], warnings
    chapters[0] = (0.0, chapters[0][1])
    kept: list[tuple[float, str]] = []
    for at, title in chapters:
        if kept and at - kept[-1][0] < MIN_GAP:
            warnings.append(f'chapter merged (under {MIN_GAP:.0f}s after the previous one): {title}')
            continue
        kept.append((at, title))
    if len(kept) < 3:
        warnings.append(f'only {len(kept)} usable chapter(s); YouTube needs at least 3')
        return [], warnings
    return kept, warnings


def block(chapters: list[tuple[float, str]]) -> str:
    return 'Chapters:\n' + '\n'.join(f'{_stamp(at)} {title}' for at, title in chapters)


def insert(description: str, chapters: list[tuple[float, str]]) -> str:
    """Put the Chapters block directly above Sources, replacing any existing block."""
    text = re.sub(r'Chapters:\n(?:\d+:\d\d [^\n]*\n)+', '', description or '')
    text = re.sub(r'\n{3,}', '\n\n', text).strip()
    if not chapters:
        return text
    marker = '\nSources:'
    if marker in text:
        return re.sub(r'\n{3,}', '\n\n', text.replace(marker, f'\n\n{block(chapters)}{marker}', 1))
    return f'{text}\n\n{block(chapters)}'
