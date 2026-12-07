"""Build accurate ADHOC DRS captions from existing grouped TTS audio.

ASR is used only for word timestamps; caption wording is mapped back to the
original story text or exact intro/title/outro transcript sidecars.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from sfx_word_alignment import align_audio_files
from source_word_alignment import source_tokens, align_asr_words_to_source


def _read_segment_text(ep: Path, item: dict) -> str:
    sidecar = item.get("transcript") or item.get("spoken")
    if sidecar:
        path = Path(sidecar)
        if path.is_file():
            return path.read_text(encoding="utf-8", errors="replace").strip()
    kind = item.get("kind")
    candidates = []
    if kind == "synctoon_intro":
        candidates = [ep / "intro_transcript_spoken.txt", ep / "intro_transcript.txt"]
    elif kind == "master_title":
        candidates = [ep / "title_tts" / "master_title.txt"]
    elif kind == "synctoon_outro":
        candidates = [ep / "outro_transcript_spoken.txt", ep / "outro_transcript.txt"]
    for path in candidates:
        if path.is_file():
            return path.read_text(encoding="utf-8", errors="replace").strip()
    return ""


def _ts(value: float) -> str:
    value = max(0.0, float(value))
    ms_total = int(round(value * 1000))
    h, rem = divmod(ms_total, 3_600_000)
    m, rem = divmod(rem, 60_000)
    s, ms = divmod(rem, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def _pack_words(words: list[dict], offset: float, clip_duration: float) -> list[tuple[float, float, str]]:
    cues = []
    current = []
    def flush():
        nonlocal current
        if not current:
            return
        text = " ".join(x["word"] for x in current).strip()
        start = offset + current[0]["start"]
        end = offset + current[-1]["end"]
        end = min(offset + clip_duration, max(start + 0.25, end + 0.12))
        if text and end > start:
            cues.append((start, end, text))
        current = []
    for word in words:
        text = str(word.get("word") or "").strip()
        if not text:
            continue
        start = max(0.0, min(clip_duration, float(word.get("start", 0.0))))
        end = max(start, min(clip_duration, float(word.get("end", start))))
        if end <= start:
            continue
        item = {"word": text, "start": start, "end": end}
        current_text = " ".join(x["word"] for x in current)
        gap = start - current[-1]["end"] if current else 0.0
        if current and (len(current) >= 6 or len(current_text) + len(text) + 1 > 42 or gap > 0.6):
            flush()
        current.append(item)
        if re.search(r"[.!?][\"'”’)]*$", text):
            flush()
    flush()
    return cues


def _complete_source_word_events(source: list[dict], start: int, end: int,
                                 anchors: list[dict], duration: float) -> list[dict]:
    """Use every authoritative source token; ASR anchors only set approximate timing."""
    start = max(0, min(len(source), int(start)))
    end = max(start, min(len(source), int(end)))
    if end <= start:
        return []
    by_index = {}
    for word in anchors:
        idx = word.get("source_index")
        if isinstance(idx, int) and start <= idx < end and idx not in by_index:
            by_index[idx] = word
    anchor_indices = sorted(by_index)
    if not anchor_indices:
        raise ValueError(f"no ASR timing anchors for source token range {start}:{end}")
    events = []
    for idx in range(start, end):
        if idx in by_index:
            item = by_index[idx]
            st = float(item.get("start", 0.0))
            en = float(item.get("end", st + 0.05))
        else:
            before = max((x for x in anchor_indices if x < idx), default=None)
            after = min((x for x in anchor_indices if x > idx), default=None)
            if before is not None and after is not None:
                left, right = by_index[before], by_index[after]
                missing = after - before - 1
                j = idx - before - 1
                gap_start = float(left.get("end", left.get("start", 0.0)))
                gap_end = float(right.get("start", gap_start))
                if gap_end - gap_start >= 0.02 * missing:
                    step = (gap_end - gap_start) / missing
                    st = gap_start + step * j
                    en = gap_start + step * (j + 1)
                else:
                    span_start = float(left.get("start", gap_start))
                    span_end = float(right.get("end", gap_end))
                    step = max(0.03, (span_end - span_start) / (missing + 2))
                    st = span_start + step * (j + 1)
                    en = st + step
            elif after is not None:
                right = by_index[after]
                span = max(0.04, float(right.get("start", 0.0)) / (after - start + 1))
                st = max(0.0, float(right.get("start", 0.0)) - span * (after - idx))
                en = st + span
            else:
                left = by_index[before]
                span = max(0.04, (duration - float(left.get("end", 0.0))) / (end - before))
                st = float(left.get("end", 0.0)) + span * (idx - before - 1)
                en = st + span
        st = max(0.0, min(max(0.0, duration - 0.02), st))
        en = max(st + 0.02, min(duration, en))
        events.append({"word": source[idx]["raw"], "start": st, "end": en})
    return events


def build(ep: Path, output: Path, model_name: str = "small.en") -> dict:
    manifest_path = ep / "render_manifest.json"
    story_path = ep / "story_01.json"
    if not manifest_path.is_file() or not story_path.is_file():
        raise FileNotFoundError("ADHOC captions require render_manifest.json and story_01.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    story = json.loads(story_path.read_text(encoding="utf-8"))
    source = source_tokens(story.get("paragraphs", []))

    segments = []
    audio_paths = []
    cursor_seconds = 0.0
    for item in manifest.get("timeline", []):
        duration = float(item.get("duration") or 0.0)
        kind = item.get("kind")
        audio = Path(item.get("audio", "")) if item.get("audio") else None
        if audio and not audio.is_absolute():
            audio = (ROOT / audio).resolve()
        if kind == "story_card" or kind in {"synctoon_intro", "master_title", "synctoon_outro"}:
            if not audio or not audio.is_file():
                raise FileNotFoundError(f"caption source audio missing for {kind}: {audio}")
            text = "" if kind == "story_card" else _read_segment_text(ep, item)
            if kind != "story_card" and not text:
                raise ValueError(f"caption source transcript missing for {kind}")
            segments.append({"item": item, "audio": audio, "start": cursor_seconds,
                             "duration": duration, "kind": kind, "text": text})
            audio_paths.append(audio)
        cursor_seconds += duration
    if not segments:
        raise ValueError("no captionable segments found")

    alignments = align_audio_files(list(dict.fromkeys(audio_paths)),
                                   ep / "render_chunks" / "sfx_word_alignment",
                                   model_name=model_name)
    cues = []
    source_cursor = 0
    story_segment_positions = [i for i, x in enumerate(segments) if x["kind"] == "story_card"]
    last_story_segment = story_segment_positions[-1] if story_segment_positions else -1
    alignment_stats = []
    for segment_index, segment in enumerate(segments):
        asr_words = alignments[str(segment["audio"].resolve())]
        if segment["kind"] == "story_card":
            range_start = source_cursor
            mapped = align_asr_words_to_source(asr_words, source, source_cursor)
            range_end = len(source) if segment_index == last_story_segment else mapped["source_cursor_next"]
            range_end = max(range_start, min(len(source), range_end))
            words = _complete_source_word_events(source, range_start, range_end,
                                                 mapped["words"], segment["duration"])
            source_cursor = range_end
            alignment_stats.append({"kind": "story_card", "matched": mapped["matched_words"],
                                    "unmatched": mapped["unmatched_words"],
                                    "anchor": mapped["source_anchor_score"],
                                    "source_tokens_included": range_end - range_start,
                                    "paragraph_range": [mapped["source_start_paragraph"], mapped["source_end_paragraph"]]})
        else:
            direct_source = source_tokens([segment["text"]])
            mapped = align_asr_words_to_source(asr_words, direct_source, 0)
            words = _complete_source_word_events(direct_source, 0, len(direct_source),
                                                 mapped["words"], segment["duration"])
            alignment_stats.append({"kind": segment["kind"], "matched": mapped["matched_words"],
                                    "unmatched": mapped["unmatched_words"], "anchor": mapped["source_anchor_score"],
                                    "source_tokens_included": len(direct_source)})
        cues.extend(_pack_words(words, segment["start"], segment["duration"]))

    if source_cursor < len(source) * 0.80:
        raise ValueError(f"caption alignment only covered {source_cursor}/{len(source)} source words")
    cues.sort(key=lambda x: (x[0], x[1]))
    clean = []
    previous_end = 0.0
    total = cursor_seconds
    for start, end, text in cues:
        start = max(start, previous_end)
        end = min(total, max(start + 0.20, end))
        if end <= start:
            continue
        clean.append((start, end, text))
        previous_end = end
    if len(clean) < 500 or not clean:
        raise ValueError(f"too few caption cues ({len(clean)}); refusing to replace SRT")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(f"{i}\n{_ts(a)} --> {_ts(b)}\n{text}\n"
                                 for i, (a, b, text) in enumerate(clean, 1)),
                      encoding="utf-8")
    return {
        "output": str(output), "cue_count": len(clean),
        "timeline_seconds": round(total, 3), "last_cue_end": round(clean[-1][1], 3),
        "source_cursor_words": source_cursor, "source_word_count": len(source),
        "alignment": alignment_stats,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--episode", required=True)
    parser.add_argument("--output", default="")
    parser.add_argument("--model", default="small.en")
    args = parser.parse_args()
    ep = Path(args.episode).resolve()
    output = Path(args.output).resolve() if args.output else ep / "captions_grouped_preview.srt"
    report = build(ep, output, args.model)
    report_path = output.with_suffix(".report.json")
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
