"""Align ASR word timestamps to exact source-story tokens, without changing text."""
from __future__ import annotations

from difflib import SequenceMatcher
import re
import unicodedata


def _norm(token: str) -> str:
    token = unicodedata.normalize("NFKC", str(token or "")).casefold()
    token = token.replace("’", "'").replace("‘", "'")
    return re.sub(r"[^a-z0-9']+", "", token)


def source_tokens(paragraphs: list[str]) -> list[dict]:
    out = []
    for paragraph_number, paragraph in enumerate(paragraphs, 1):
        for match in re.finditer(r"\S+", str(paragraph or "")):
            raw = match.group(0)
            norm = _norm(raw)
            if norm:
                out.append({"raw": raw, "norm": norm, "paragraph": paragraph_number})
    if not out:
        raise ValueError("source story contains no word tokens")
    return out


def _find_start(asr_norm: list[str], source_norm: list[str], cursor: int) -> tuple[int, float]:
    if not asr_norm:
        raise ValueError("ASR alignment contains no words")
    lo = max(0, cursor - 5)
    hi = min(len(source_norm), cursor + 1800)
    for n in (12, 10, 8, 7, 6, 5, 4):
        if len(asr_norm) < n:
            continue
        needle = asr_norm[:n]
        for pos in range(lo, min(hi, len(source_norm) - n + 1)):
            if source_norm[pos:pos + n] == needle:
                return pos, 1.0
    k = min(16, len(asr_norm))
    best_pos, best_score = -1, 0.0
    for pos in range(lo, min(hi, len(source_norm) - k + 1)):
        score = SequenceMatcher(None, asr_norm[:k], source_norm[pos:pos + k], autojunk=False).ratio()
        if score > best_score:
            best_pos, best_score = pos, score
    if best_pos < 0 or best_score < 0.50:
        raise ValueError(f"could not anchor ASR group near source token {cursor} (best={best_score:.2f})")
    return best_pos, best_score


def align_asr_words_to_source(asr_words: list[dict], source: list[dict], cursor: int = 0) -> dict:
    """Map ASR timestamps to original source tokens; ASR supplies timing only."""
    source_norm = [x["norm"] for x in source]
    asr_norm = [_norm(x.get("word", "")) for x in asr_words]
    keep = [i for i, token in enumerate(asr_norm) if token]
    if len(keep) != len(asr_norm):
        asr_words = [asr_words[i] for i in keep]
        asr_norm = [asr_norm[i] for i in keep]
    start, anchor_score = _find_start(asr_norm, source_norm, cursor)
    span = min(len(source_norm), start + len(asr_norm) + max(100, len(asr_norm) // 3))
    window = source_norm[start:span]
    matcher = SequenceMatcher(None, asr_norm, window, autojunk=False)
    mapping: dict[int, int] = {}
    multi_mapping: dict[int, list[int]] = {}
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for delta in range(i2 - i1):
                mapping[i1 + delta] = start + j1 + delta
        elif tag == "replace" and i2 > i1 and j2 > j1:
            count, source_count = i2 - i1, j2 - j1
            if count == 1 and 2 <= source_count <= 3:
                src_indices = list(range(start + j1, start + j2))
                if asr_norm[i1] == "".join(source_norm[k] for k in src_indices):
                    multi_mapping[i1] = src_indices
                    mapping[i1] = src_indices[0]
                    continue
            for offset, asr_i in enumerate(range(i1, i2)):
                mapping[asr_i] = start + j1 + min(source_count - 1, int(offset * source_count / count))
        elif tag == "insert":
            nearest = start + j1 - 1 if j1 else start
            for asr_i in range(i1, i2):
                mapping[asr_i] = max(start, min(nearest, len(source) - 1))
    aligned = []
    last_source = max(start, cursor) - 1
    for i, word in enumerate(asr_words):
        source_index = mapping.get(i)
        matched = source_index is not None
        if source_index is None or source_index <= last_source:
            # ASR-only words and repeated mappings cannot add or duplicate source text.
            continue
        indices = multi_mapping.get(i, [source_index])
        indices = [idx for idx in indices if last_source < idx < len(source)]
        if not indices:
            continue
        word_start = max(0.0, float(word.get("start", 0.0)))
        word_end = max(word_start, float(word.get("end", word_start)))
        piece = (word_end - word_start) / len(indices)
        for offset, idx in enumerate(indices):
            text = source[idx]["raw"]
            if not text:
                continue
            aligned.append({
                "word": text,
                "start": word_start + piece * offset,
                "end": word_end if offset == len(indices) - 1 else word_start + piece * (offset + 1),
                "source_index": idx,
                "source_paragraph": source[idx]["paragraph"],
                "source_matched": matched,
                "interpolated": len(indices) > 1,
            })
        last_source = indices[-1]
    # Fill short source-token gaps between trusted ASR anchors. This restores
    # occasional dropped words (e.g. a proper name) while keeping ASR strictly
    # limited to timing; gaps larger than three tokens may be silent/editorial text.
    expanded = []
    for item in aligned:
        if expanded:
            prev = expanded[-1]
            missing = item["source_index"] - prev["source_index"] - 1
            span_s = item["start"] - prev["end"]
            if 1 <= missing <= 3 and span_s >= 0.08 * (missing + 1):
                step = span_s / (missing + 1)
                for k in range(missing):
                    idx = prev["source_index"] + k + 1
                    start_s = prev["end"] + step * (k + 1)
                    end_s = min(item["start"], start_s + step)
                    if end_s > start_s:
                        expanded.append({"word": source[idx]["raw"], "start": start_s,
                                         "end": end_s, "source_index": idx,
                                         "source_paragraph": source[idx]["paragraph"],
                                         "source_matched": True, "interpolated": True})
        expanded.append(item)
    aligned = expanded
    next_cursor = max(cursor, max((x["source_index"] for x in aligned if x["source_index"] is not None), default=start) + 1)
    paragraph_numbers = [x["source_paragraph"] for x in aligned if x["source_paragraph"] is not None]
    return {
        "text": " ".join(x["word"] for x in aligned),
        "words": aligned,
        "source_start_paragraph": min(paragraph_numbers) if paragraph_numbers else None,
        "source_end_paragraph": max(paragraph_numbers) if paragraph_numbers else None,
        "source_cursor_next": next_cursor,
        "source_anchor_score": round(anchor_score, 3),
        "matched_words": sum(bool(x["source_matched"]) for x in aligned),
        "unmatched_words": sum(not x["source_matched"] for x in aligned),
    }
