"""SFX track assembly: cue schedule from the plan + mixdown into one WAV.

Split from the renderer so each half is independently testable:

    collect_cues(plan)              -> every cue the plan wants (for generation)
    cue_schedule(plan, timeline)    -> cues resolved to ABSOLUTE timeline offsets
    build_track(schedule, total, ..)-> one 48 kHz WAV for the final music pass

Timeline contract: the renderer hands over its ordered item list with a
measured start offset per item (`start` seconds into the episode), the item
duration, and for story cards the paragraph number (`para`). Paragraph
numbers are the same 1..N the TTS produced (`tts_paragraphs/<name>/000N.wav`),
so every cue resolves exactly - no second LLM pass, no estimation.

All cue sources must resolve inside the reviewed ambience allowlist or approved
one-shot source pool. Ordinary one-shot SFX are peak-normalized to 0 dBFS then
mixed at -15 dB with 300 ms fades. Ambience is peak-normalized non-destructively
then mixed at -22 dB, ducked to -23 dB under voice, and continuously looped with
crossfaded transitions until a newly selected bed takes over.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from ffmpeg_tools import FFMPEG, FFPROBE  # noqa: E402
import sfx_library  # noqa: E402

SFX_DB = 0.0  # Pre-fader peak-normalization target; final one-shot fader is -9 dB.
AMBIENCE_DB = 0.0  # Pre-fader peak-normalization target; final ambience fader is -11 dB.
AMBIENCE_DUCK_DB = -12.0  # Under narration before the +2 dB DialogueFX lift.
AMBIENCE_DEFAULT_LOWPASS_HZ = 12000
AMBIENCE_INDOOR_LOWPASS_HZ = 6500
AMBIENCE_INDOOR_RAIN_LOWPASS_HZ = 2500
AMBIENCE_TARGET_LUFS = -24.0  # Legacy derived-copy prep only; final output is peak-normalized in-render.
AMBIENCE_TRUE_PEAK_DBTP = -1.0
# Per-cue inputs are peak-normalized in the render graph; the final renderer
# re-normalizes each completed layer stem to 0 dBFS before its fixed fader.
LOOP_XFADE_S = float(os.environ.get("DRS_LOOP_XFADE_S", "3.0"))
    # 3 s tail-over-head crossfade makes a bed loop seamlessly
BED_FADE_S = 3.0         # 3 s fade in and out at the edges of a bed
SHOT_EDGE_FADE_S = 0.3   # Joe: 300 ms fade-in/out on one-shots
META_SFX_SECONDS = 4.0   # default generation length for a meta span sound
LLM_SFX_SECONDS = 6.0    # default generation length for a plan sfx cue
# One-shots are trimmed to the story beat: they may never run
# longer than the paragraph they live in (from their offset to the
# paragraph end), and never shorter than a floor so a knock or a
# tap still reads. Joe, 2026-10-08: "don't want sound effects
# going for longer than needed - but as long as what makes sense".
SFX_MIN_SECONDS = 1.5


# Joe 2026-10-13 context-aware SFX filters.
# A cue prompt may carry context words that imply an audio filter; the filter
# is applied to the resolved WAV when the cue is mixed into the track.
# Mapping: keyword -> ffmpeg filter spec (appended to the per-cue aresample).
_CONTEXT_FILTERS: list[tuple[str, str]] = [
    ("muffled", "lowpass=f=900:pol=2"),
    ("echo", "aecho=0.8:0.9:1000:0.3"),
    ("reverb", "aecho=0.8:0.9:100:0.3"),
    ("in the background", "volume=-12dB"),
    ("distant", "volume=-15dB,lowpass=f=8000:pol=2"),
    ("far away", "volume=-15dB,lowpass=f=8000:pol=2"),
    ("behind", "volume=-8dB"),
    ("outside", "lowpass=f=500:pol=2"),
]


def _story_is_indoor(plan: dict, story_num: str, ambience: dict | None = None) -> bool:
    """Use explicit story-span context, never artwork or asset filenames."""
    ambience = ambience or {}
    location = str(ambience.get("location") or "").strip().lower()
    indoor_re = re.compile(r"\b(?:inside|indoors|interior|indoor|room|bedroom|house|apartment|hallway|kitchen|basement|office|school|hospital|church)\b", re.I)
    outdoor_re = re.compile(r"\b(?:outside|outdoors|exterior|outdoor|open air|street|field|forest|park|garden|beach|highway)\b", re.I)
    if location and outdoor_re.search(location):
        return False
    if location and indoor_re.search(location):
        return True
    context = " ".join(str(ambience.get(k) or "")
                       for k in ("story_context", "story_evidence", "selection_reason"))
    if indoor_re.search(context):
        return True
    if outdoor_re.search(context):
        return False
    return False

# Joe: intimacy sounds are NEVER used — only screams, grunts, etc.
_SKIP_SFX_PROMPTS = {"intimacy", "intimate", "kissing", "kiss",
                     "making love", "lovemaking"}


def context_filter(prompt: str) -> str | None:
    """Return the ffmpeg filter spec for a context-tagged prompt, or None."""
    pl = prompt.lower()
    for keyword, filt in _CONTEXT_FILTERS:
        if keyword in pl:
            return filt
    return None


def should_skip_sfx(prompt: str) -> bool:
    """Joe: skip intimacy/sexual cues entirely — never emit them."""
    pl = prompt.lower().strip()
    return any(s in pl for s in _SKIP_SFX_PROMPTS)


def collect_cues(plan: dict) -> list[dict]:
    """Every cue the plan wants, deduped for generation.

    Returns [{"prompt","kind","seconds","source","used_by":[...]}] - the exact
    input list for `sfx_library.ensure`.
    """
    out: dict[tuple, dict] = {}
    for story, s in (plan.get("stories") or {}).items():
        for bed in s.get("ambience", []):
            prompt = str(bed.get("prompt") or "").strip()
            if not prompt:
                continue
            key = ("ambience", prompt)
            out.setdefault(key, {"prompt": prompt, "kind": "ambience",
                                 "seconds": sfx_library.AMBIENCE_BUCKET,
                                 "source": bed.get("source", "plan"),
                                 "used_by": []})
            out[key]["used_by"].append(f"s{story}:a{bed.get('start_para')}-{bed.get('end_para')}")
        for cue in s.get("sfx", []):
            prompt = str(cue.get("prompt") or "").strip()
            if not prompt:
                continue
            src = cue.get("source", "plan")
            seconds = float(cue.get("seconds") or
                            (META_SFX_SECONDS if src == "meta" else LLM_SFX_SECONDS))
            key = ("sfx", prompt)
            out.setdefault(key, {"prompt": prompt, "kind": "sfx",
                                 "seconds": seconds, "source": src,
                                 "used_by": []})
            out[key]["used_by"].append(f"s{story}:p{cue.get('para')}")
    return list(out.values())


def _approved_path_for_kind(path: str | Path, kind: str) -> bool:
    p = Path(path)
    if not p.is_absolute():
        p = sfx_library.CACHE_DIR / p
    p = p.resolve()
    if not p.is_file() or p.stat().st_size <= 5000:
        return False
    root = sfx_library.AMBIENCE_REVIEW_DIR if kind == "ambience" else sfx_library.SFX_SOURCE_ROOT
    try:
        p.relative_to(root.resolve())
    except (OSError, ValueError):
        return False
    return sfx_library.is_approved_source_path(p)


def _resolve_sound(prompt: str, kind: str, seconds: float,
                   seed_text: str | None = None) -> dict | None:
    """Resolve only the user-allowlisted source folder for this cue kind."""
    enabled = os.environ.get("DRS_CLAP_SFX", "1").strip().lower() in {"1", "true", "yes"}
    exact = sfx_library.find(prompt, kind, seconds, seed_text=seed_text)
    if exact and not _approved_path_for_kind(exact.get("path", ""), kind):
        raise RuntimeError(f"exact cache result escaped the {kind} allowlist: {exact.get('path')!r}")
    if not enabled:
        return exact
    try:
        from clap_sfx_match import match as clap_match
        limit = max(1, int(os.environ.get("DRS_CLAP_TOP_K", "5")))
        minimum = float(os.environ.get("DRS_CLAP_MIN_SCORE", "0.20"))
        default_overlap = "0.15" if kind == "ambience" else "0.25"
        min_overlap = float(os.environ.get("DRS_CLAP_MIN_LEXICAL_OVERLAP", default_overlap))
        no_lexical_minimum = float(os.environ.get("DRS_CLAP_MIN_SCORE_NO_OVERLAP", "0.45"))
        ranked = clap_match(prompt, kind, seconds, limit=limit)
    except Exception as exc:
        print(f"[sfx] CLAP lookup unavailable; exact allowlisted match only: {exc}", flush=True)
        return exact
    eligible = [candidate for candidate in ranked
                if float(candidate["score"]) >= minimum
                and (float(candidate.get("semantic_overlap", 0.0)) >= min_overlap
                     or float(candidate["score"]) >= no_lexical_minimum)]
    if not eligible:
        return exact
    winner = eligible[0]
    path = Path(winner["path"]).resolve()
    if not _approved_path_for_kind(path, kind):
        raise RuntimeError(f"CLAP candidate escaped the {kind} allowlist: {path}")
    return {"key": winner.get("key"), "prompt": winner.get("prompt"),
            "kind": kind, "path": str(path), "source": "torrent" if kind == "sfx" else "ambient_loop_review",
            "clap_match": {"query": prompt, "score": float(winner["score"]),
                           "selection_score": float(winner.get("selection_score", winner["score"])),
                           "semantic_overlap": float(winner.get("semantic_overlap", 0.0)),
                           "duration_penalty": float(winner.get("duration_penalty", 0.0)),
                           "minimum_score": minimum,
                           "minimum_lexical_overlap": min_overlap,
                           "no_lexical_minimum_score": no_lexical_minimum,
                           "ranked": ranked,
                           "exact_cache_key": exact.get("key") if exact else None,
                           "exact_cache_path": exact.get("path") if exact else None,
                           "exact_cache_overridden": bool(exact and str(Path(exact.get("path", "")).resolve()) != str(path)),
                           "model_fingerprint": json.loads(
                               (sfx_library.CACHE_DIR / "clap_sfx_manifest.json").read_text(encoding="utf-8")
                           ).get("model")}}


def cue_schedule(plan: dict, timeline: list[dict],
                 problems_out: list | None = None) -> list[dict]:
    """Cues with absolute offsets, cache paths resolved.

    `timeline`: ordered [{"kind","story","para","start","duration"}] where
    `start` is the item's measured start in the episode and `para` is the
    paragraph number for story cards.

    `problems_out`: optional list; every skipped cue is appended as
    {"kind": "cache_miss"|"no_paragraph"|"too_short"|"no_timeline", "story",
     "prompt", "detail"}. The renderer treats any "cache_miss" as fatal - every
    effect the plan wants MUST play in the final mix (Joe, 2026-10-08).
    """
    if os.environ.get("DRS_CLAP_SFX", "1").strip().lower() in {"1", "true", "yes"}:
        prompts=[]
        for story in (plan.get("stories") or {}).values():
            prompts.extend(str(x.get("prompt") or "") for x in story.get("ambience", []))
            prompts.extend(str(x.get("prompt") or "") for x in story.get("sfx", []))
        from clap_sfx_match import prepare_text_embeddings
        ready=prepare_text_embeddings(prompts)
        print(f"[CLAP] Prepared {ready['requested']} cue prompts; newly embedded {ready['embedded_now']} on CPU",flush=True)

    def _note(kind: str, story, prompt, detail: str) -> None:
        if problems_out is not None:
            problems_out.append({"kind": kind, "story": str(story),
                                 "prompt": prompt, "detail": detail})
    paras: dict[int, dict[int, tuple[float, float, dict]]] = {}
    for item in timeline:
        if item.get("kind") == "story_card" and item.get("story"):
            try:
                para_start = int(item.get("para_start") or item.get("para") or 0)
                para_end = int(item.get("para_end") or para_start)
            except (TypeError, ValueError):
                continue
            for para_num in range(para_start, para_end + 1):
                if para_num > 0:
                    paras.setdefault(int(item["story"]), {})[para_num] = (
                        float(item["start"]), float(item["duration"]), item)
    cues: list[dict] = []
    for story, s in (plan.get("stories") or {}).items():
        snum = int(story)
        table = paras.get(snum) or {}
        if not table:
            print(f"[sfx] WARN story {story}: no timeline paragraphs; cues skipped", flush=True)
            _note("no_timeline", story, None, "no story cards in the timeline")
            continue
        last = max(table)
        for bed in s.get("ambience", []):
            a = max(1, min(int(bed.get("start_para") or 1), last))
            b = max(a, min(int(bed.get("end_para") or a), last))
            pb = next((p for p in range(b, a - 1, -1) if p in table), None)
            if pb is None:
                print(f"[sfx] WARN story {story}: ambience {a}-{b} has no paragraphs", flush=True)
                _note("no_paragraph", story, bed.get("prompt"),
                      f"ambience {a}-{b} has no timeline paragraphs")
                continue
            start = table[a][0] if a in table else table[pb][0]
            end = table[pb][0] + table[pb][1]
            if end - start < 3.0:
                print(f"[sfx] WARN story {story}: ambience {a}-{b} shorter than 3s; skipped", flush=True)
                _note("too_short", story, bed.get("prompt"),
                      f"ambience {a}-{b} is shorter than 3s")
                continue
            saved_path = bed.get("resolved_source_path")
            entry = ({"path": str(Path(saved_path).resolve()),
                      "source": "ambient_loop_review",
                      "clap_match": bed.get("resolved_clap_match")}
                     if saved_path and _approved_path_for_kind(saved_path, "ambience")
                     else _resolve_sound(bed.get("prompt", ""), "ambience",
                                         sfx_library.AMBIENCE_BUCKET))
            if not entry:
                print(f"[sfx] WARN story {story}: ambience not in cache: {bed.get('prompt')!r}", flush=True)
                _note("cache_miss", story, bed.get("prompt"), "ambience not in cache")
                continue
            weather_text = " ".join(str(bed.get(k) or "")
                                     for k in ("weather", "story_context", "story_evidence")).casefold()
            rain_bed = (str(bed.get("weather") or "").strip().lower() == "rain"
                        or re.search(r"\b(?:rain|raining|rainfall|downpour)\b", weather_text))
            indoor = _story_is_indoor(plan, story, bed)
            filters = [f"lowpass=f={AMBIENCE_DEFAULT_LOWPASS_HZ}:p=2"]  # subtle roll-off on every ambience loop
            if indoor:
                filters.append(f"lowpass=f={AMBIENCE_INDOOR_LOWPASS_HZ}:p=2")
            if rain_bed and indoor:
                filters.append(f"lowpass=f={AMBIENCE_INDOOR_RAIN_LOWPASS_HZ}:p=2")
            ambient_filter = ",".join(filters)
            cues.append({"type": "ambience", "prompt": bed.get("prompt"),
                         "path": str(entry["path"]),
                         "start_s": round(start, 3), "end_s": round(end, 3),
                         "level_db": AMBIENCE_DB,
                         "normalization_target_lufs": AMBIENCE_TARGET_LUFS,
                         "story": snum, "source": bed.get("source"),
                         "location": bed.get("location"),
                         "weather": bed.get("weather"),
                         "story_context": bed.get("story_context"),
                         "story_evidence": bed.get("story_evidence"),
                         "selection_reason": bed.get("selection_reason"),
                         "indoor_context_filter": indoor,
                         "rain_indoor_filter": bool(rain_bed and indoor),
                         "ctx_filter": ambient_filter,
                         **({"clap_match": entry["clap_match"]} if entry.get("clap_match") else {})})
        for cue_index, cue in enumerate(s.get("sfx", [])):
            para = int(cue.get("para") or 0)
            if para not in table:
                print(f"[sfx] WARN story {story}: sfx para {para} not in timeline", flush=True)
                _note("no_paragraph", story, cue.get("prompt"),
                      f"sfx para {para} not in timeline")
                continue
            start, dur, timeline_item = table[para]
            anchor = str(cue.get("anchor") or "").strip()
            words = timeline_item.get("word_timings") or []
            from sfx_word_alignment import find_anchor_time
            relative_at = (0.0 if cue.get("anchor_mode") == "paragraph_start"
                           else find_anchor_time(words, anchor))
            if relative_at is None:
                # A story-action cue is a heuristic anchored to a common word,
                # so ASR can legitimately miss it (a merged token, a
                # mispronunciation). Skip that one cue and keep the rest of the
                # mix; author-written and model cues stay fail-closed.
                if str(cue.get("source") or "") == "action":
                    print(f"[sfx] WARN story {story}: action anchor not found, "
                          f"cue skipped: {anchor!r}", flush=True)
                    _note("action_anchor_skipped", story, cue.get("prompt"),
                          f"action anchor {anchor!r} not in word timestamps")
                    continue
                _note("anchor_missing", story, cue.get("prompt"),
                      f"anchor {anchor!r} was not found in paragraph word timestamps")
                continue
            at = start + max(0.0, min(float(dur), relative_at))
            requested_pre_roll = float(cue.get("pre_roll_s") or 0.0)
            if not math.isfinite(requested_pre_roll) or requested_pre_roll < 0.0:
                _note("anchor_missing", story, cue.get("prompt"),
                      f"invalid negative/non-finite pre_roll_s={requested_pre_roll!r}")
                continue
            if requested_pre_roll > relative_at + 1e-6:
                _note("anchor_missing", story, cue.get("prompt"),
                      f"pre_roll_s={requested_pre_roll:.3f} exceeds available paragraph lead-in {relative_at:.3f}s")
                continue
            cue_start = at - requested_pre_roll
            seconds = float(cue.get("seconds") or
                            (META_SFX_SECONDS if cue.get("source") == "meta"
                             else LLM_SFX_SECONDS))
            variant_seed = (f"{plan.get('episode', 'unknown')}:story:{story}:"
                            f"para:{para}:cue:{cue_index}:{cue.get('prompt', '')}")
            # Joe 2026-10-13: intimacy/sexual cues are NEVER emitted — skip
            # them entirely rather than matching a catalog asset.
            if should_skip_sfx(cue.get("prompt", "")):
                print(f"[sfx] SKIP intimacy/sexual cue in story {story}: "
                      f"{cue.get('prompt')!r}", flush=True)
                _note("skipped_intimacy", story, cue.get("prompt"),
                      "intimate/sexual cue omitted per Joe rule")
                continue
            ctx_filter = context_filter(cue.get("prompt", ""))
            saved_path = cue.get("resolved_source_path")
            entry = ({"path": str(Path(saved_path).resolve()),
                      "source": "torrent",
                      "clap_match": cue.get("resolved_clap_match")}
                     if saved_path and _approved_path_for_kind(saved_path, "sfx")
                     else _resolve_sound(cue.get("prompt", ""), "sfx", seconds,
                                         seed_text=variant_seed))
            if not entry:
                print(f"[sfx] WARN story {story}: sfx not in cache: {cue.get('prompt')!r}", flush=True)
                _note("cache_miss", story, cue.get("prompt"), "sfx not in cache")
                continue
            cues.append({"type": "sfx", "prompt": cue.get("prompt"),
                         "path": str(entry["path"]),
                         "start_s": round(cue_start, 3),
                         "anchor": anchor,
                         "anchor_mode": cue.get("anchor_mode", "word"),
                         "anchor_word_time_s": round(relative_at, 4),
                         "anchor_target_s": round(at, 3),
                         "pre_roll_s": round(requested_pre_roll, 4),
                         # Bound one-shot to paragraph remainder after the actual word cue.
                         # starts at its offset inside the paragraph
                         # and may run to the paragraph's end. The
                         # floor keeps a knock/tap readable, but it
                         # never runs PAST the paragraph end - the
                         # paragraph end is the hard cap. The
                         # build_track branch applies the final
                         # min() against the clip's natural length
                         # so a 1 s tap is never padded to 4 s.
                         "end_s": round(min(cue_start + max(SFX_MIN_SECONDS,
                                                            (start + dur) - cue_start),
                                            start + dur), 3),
                         "level_db": SFX_DB,
                         "repeat_s": float(cue.get("repeat_s") or 0.0),
                        "ctx_filter": ctx_filter,
                         "story": snum, "source": cue.get("source"),
                         **({"clap_match": entry["clap_match"]} if entry.get("clap_match") else {})})
    # Turn selected ambience beds into a continuous episode bed: the last
    # selected source persists through unselected gaps, and each later source
    # crossfades over the current one instead of leaving silence.
    ambience = sorted((c for c in cues if c.get("type") == "ambience"),
                      key=lambda c: (float(c["start_s"]), int(c.get("story") or 0)))
    episode_end = max((float(x.get("start") or 0.0) + float(x.get("duration") or 0.0)
                       for x in timeline), default=0.0)
    selections: list[dict] = []
    for cue in ambience:
        if selections and str(Path(cue["path"]).resolve()).casefold() == str(Path(selections[-1]["path"]).resolve()).casefold():
            selections[-1].setdefault("same_source_reselections", []).append({
                "story": cue.get("story"), "selected_at_s": cue.get("start_s"),
                "story_context": cue.get("story_context")})
            continue
        selections.append(cue)
    playable_ids: set[int] = set()
    for index, cue in enumerate(selections):
        selected_at = float(cue["start_s"])
        previous_at = float(selections[index - 1]["start_s"]) if index else selected_at
        next_at = float(selections[index + 1]["start_s"]) if index + 1 < len(selections) else None
        cue_start = selected_at if index == 0 else max(previous_at, selected_at - LOOP_XFADE_S / 2.0)
        cue_end = episode_end if next_at is None else min(episode_end, next_at + LOOP_XFADE_S / 2.0)
        bed_len = max(0.0, cue_end - cue_start)
        if bed_len < 0.05:
            _note("too_short", cue.get("story"), cue.get("prompt"),
                  "ambience selection has no playable continuous window")
            continue
        cue["selected_at_s"] = round(selected_at, 3)
        cue["start_s"] = round(cue_start, 3)
        cue["end_s"] = round(cue_end, 3)
        cue["play_s"] = round(bed_len, 3)
        cue["fallback_until_next_selection"] = next_at is not None
        cue["crossfade_seconds"] = 0.0
        cue["fade_in_s"] = min(BED_FADE_S, LOOP_XFADE_S if index else BED_FADE_S, bed_len / 4.0)
        cue["fade_out_s"] = min(BED_FADE_S, LOOP_XFADE_S if next_at is not None else BED_FADE_S, bed_len / 4.0)
        playable_ids.add(id(cue))
    for previous, current in zip(selections, selections[1:]):
        overlap = min(float(previous["end_s"]), float(current["end_s"])) - max(
            float(previous["start_s"]), float(current["start_s"]))
        current["crossfade_seconds"] = round(max(0.0, overlap), 3)
    cues = [c for c in cues if c.get("type") != "ambience" or id(c) in playable_ids]
    cues.sort(key=lambda c: (c["start_s"], c["type"]))
    return cues


def _measure_loudness(path: Path) -> dict:
    proc = subprocess.run(
        [FFMPEG, "-hide_banner", "-i", str(path), "-af",
         f"loudnorm=I={AMBIENCE_TARGET_LUFS}:TP={AMBIENCE_TRUE_PEAK_DBTP}:LRA=11:print_format=json",
         "-f", "null", "NUL"], capture_output=True, text=True)
    match = re.search(r"\{\s*\"input_i\".*?\}", proc.stderr or "", re.S)
    if not match:
        raise RuntimeError(f"loudness measurement failed for {path}: {(proc.stderr or '')[-500:]}")
    data = json.loads(match.group())
    if str(data.get("input_i")) == "-inf":
        raise RuntimeError(f"ambient loop is silent: {path}")
    return data


def normalize_ambience_loop(path: Path) -> dict:
    """Atomically replace an ambience WAV with verified -24 LUFS / -1 dBTP audio."""
    path = Path(path)
    marker = path.with_suffix(".normalization.json")
    try:
        meta = json.loads(marker.read_text(encoding="utf-8"))
        measured = _measure_loudness(path)
        if (meta.get("version") == 3
                and meta.get("target_lufs") == AMBIENCE_TARGET_LUFS
                and meta.get("target_true_peak_dbtp") == AMBIENCE_TRUE_PEAK_DBTP
                and abs(float(measured["input_i"]) - AMBIENCE_TARGET_LUFS) <= 0.10
                and float(measured["input_tp"]) <= AMBIENCE_TRUE_PEAK_DBTP + 0.10):
            return {**meta, "path": str(path), "verified_lufs": float(measured["input_i"]),
                    "verified_true_peak_dbtp": float(measured["input_tp"]),
                    "reused": True}
    except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
        pass
    source_measure = _measure_loudness(path)
    backup_dir = sfx_library.CACHE_DIR / "ambience_backup_before_lufs24"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup = backup_dir / path.name
    if not backup.exists():
        import shutil
        shutil.copy2(path, backup)
    tmp = path.with_name(path.stem + ".normalizing.wav")
    filt = (f"loudnorm=I={AMBIENCE_TARGET_LUFS}:TP={AMBIENCE_TRUE_PEAK_DBTP}:LRA=11:"
            f"measured_I={source_measure['input_i']}:measured_TP={source_measure['input_tp']}:"
            f"measured_LRA={source_measure['input_lra']}:"
            f"measured_thresh={source_measure['input_thresh']}:"
            f"offset={source_measure['target_offset']}:linear=false:print_format=summary")
    subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(path), "-af", filt,
                    "-c:a", "pcm_s16le", str(tmp)], check=True, capture_output=True, text=True)
    verified = _measure_loudness(tmp)
    achieved = float(verified["input_i"])
    peak = float(verified["input_tp"])
    # True-peak limiter leaves a 1 dB ceiling; tighter than the requested -1 dBTP
    # unnecessarily prevented low-level periodic ambience from reaching -24 LUFS.
    limiter = "alimiter=limit=0.8913:attack=5:release=100:level=false"
    for attempt in range(3):
        correction = AMBIENCE_TARGET_LUFS - achieved
        if not math.isfinite(correction) or abs(correction) > 18.0:
            tmp.unlink(missing_ok=True)
            raise RuntimeError(f"ambience normalization needs unsafe gain: {path.name} "
                               f"{achieved:.2f} LUFS / {peak:.2f} dBTP")
        if abs(correction) <= 0.02 and peak <= AMBIENCE_TRUE_PEAK_DBTP + 0.10:
            break
        corrected = path.with_name(path.stem + f".corrected{attempt}.wav")
        af = f"volume={correction:.4f}dB,{limiter}"
        subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(tmp),
                        "-af", af, "-c:a", "pcm_s16le", str(corrected)],
                       check=True, capture_output=True, text=True)
        tmp.unlink(missing_ok=True)
        tmp = corrected
        verified = _measure_loudness(tmp)
        achieved = float(verified["input_i"])
        peak = float(verified["input_tp"])
    if (abs(achieved - AMBIENCE_TARGET_LUFS) > 0.10
            or peak > AMBIENCE_TRUE_PEAK_DBTP + 0.10):
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"normalized ambience outside target: {path.name} "
                           f"{achieved:.2f} LUFS / {peak:.2f} dBTP")
    try:
        tmp.replace(path)
    except PermissionError:
        # Windows SearchIndexer/preview handlers can deny replacement while a
        # WAV is open without delete-sharing. Keep that original untouched,
        # publish the verified normalized sibling, and atomically retarget the
        # library index/catalog instead of aborting or forcing a process kill.
        base = path.with_name(path.stem + "_normalized.wav")
        replacement = base
        serial = 2
        while replacement.exists():
            replacement = path.with_name(f"{path.stem}_normalized_{serial}.wav")
            serial += 1
        tmp.replace(replacement)
        old_rel = path.relative_to(sfx_library.CACHE_DIR).as_posix()
        new_rel = replacement.relative_to(sfx_library.CACHE_DIR).as_posix()
        index = sfx_library.load_index()
        changed = False
        for entry in (index.get("entries") or {}).values():
            if str(entry.get("path", "")).replace("\\", "/") == old_rel:
                entry["path"] = new_rel
                changed = True
        if not changed:
            replacement.unlink(missing_ok=True)
            raise RuntimeError(f"locked ambience path not present in index: {old_rel}")
        sfx_library.save_index(index)
        tools_dir = HERE.parent / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        import reclassify_sfx_library  # noqa: E402
        reclassify_sfx_library._write_catalog(index["entries"])
        path = replacement
        marker = path.with_suffix(".normalization.json")
    meta = {"target_lufs": AMBIENCE_TARGET_LUFS,
            "target_true_peak_dbtp": AMBIENCE_TRUE_PEAK_DBTP,
            "measured_lufs": achieved, "measured_true_peak_dbtp": peak,
            "normalizer": "ffmpeg loudnorm two-pass", "version": 3}
    marker.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return {**meta, "path": str(path), "verified_lufs": achieved,
            "verified_true_peak_dbtp": peak, "backup": str(backup), "reused": False}


def normalize_ambience_cache() -> dict:
    """Compatibility entry point; new episodes normalize cue/layer gains in render filters."""
    return {"version": 5, "normalized": 0, "rewritten": 0, "reused": 0,
            "normalization_peak_dbfs": 0, "target_mix_db": -18.0,
            "target_duck_db": -20.0, "source_files_modified": False,
            "note": "source WAVs are preserved; each cue and final layer are peak-normalized in render filters"}

    # Historical cache-walking implementation retained below for reference;
    # it is intentionally unreachable so old loops are never consumed/written.
    index = sfx_library.load_index()
    results = []
    loop_results = []
    excluded = []
    index_changed = False
    active_source_stems = set()
    for key, entry in sorted((index.get("entries") or {}).items()):
        if entry.get("kind") != "ambience" or entry.get("disabled"):
            continue
        path_value = str(entry.get("path", ""))
        path = sfx_library.CACHE_DIR / path_value
        if Path(path_value).parts[0] != "loops":
            raise RuntimeError(f"ambience index entry is not in loops/: {key} -> {path_value}")
        duration = float(entry.get("duration_s") or 0.0)
        if duration < 2.0 or not path.is_file():
            # Too-short assets cannot form a stable loop; missing files are
            # retained as explicit exclusions, never regenerated or restored.
            entry["disabled"] = True
            entry["disabled_reason"] = (
                "non_loopable_short_asset" if duration < 2.0 else "user_removed_or_missing")
            excluded.append({"key": key, "prompt": entry.get("prompt"),
                             "path": path_value, "duration_s": duration,
                             "reason": entry["disabled_reason"]})
            index_changed = True
            continue
        result = normalize_ambience_loop(path)
        path = Path(result.get("path") or path)
        active_source_stems.add(path.stem)
        results.append({"key": key, "prompt": entry.get("prompt"),
                        "path": str(path), **result})
    if index_changed:
        sfx_library.save_index(index)
        tools_dir = HERE.parent / "tools"
        if str(tools_dir) not in sys.path:
            sys.path.insert(0, str(tools_dir))
        import reclassify_sfx_library  # noqa: E402
        reclassify_sfx_library._write_catalog(index["entries"])
    orphan_loops = []
    for loop_path in sorted(sfx_library.LOOPS_DIR.glob("*__loop.wav")):
        source_stem = loop_path.name.removesuffix("__loop.wav")
        if source_stem not in active_source_stems:
            orphan_loops.append(loop_path.name)
            continue
        loop_results.append({"path": str(loop_path), **normalize_ambience_loop(loop_path)})
    summary = {"version": 3, "target_lufs": AMBIENCE_TARGET_LUFS,
               "target_true_peak_dbtp": AMBIENCE_TRUE_PEAK_DBTP,
               "target_mix_db": AMBIENCE_DB, "target_duck_db": AMBIENCE_DUCK_DB,
               "normalization_note": "fixed source loudness; mix and duck gains are applied by render_episode_chunked.py",
               "normalized": len(results),
               "rewritten": sum(not row.get("reused") for row in results),
               "reused": sum(bool(row.get("reused")) for row in results),
               "loop_normalized": len(loop_results),
               "loop_rewritten": sum(not row.get("reused") for row in loop_results),
               "loop_reused": sum(bool(row.get("reused")) for row in loop_results),
               "orphan_loop_files": orphan_loops,
               "missing_index_files": [], "excluded_assets": excluded,
               "files": results,
               "loop_files": loop_results}
    report_path = sfx_library.CACHE_DIR / "ambience_normalization_report.json"
    report_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary


def make_loopable(src: Path, dst: Path, xf: float = LOOP_XFADE_S) -> Path | None:
    """A seamless loop of `src`: tail-over-head crossfade (classic method).

    out = crossfade(src[L-xf : L], src[0 : xf]) ++ src[xf : L-xf]
    The loop point blends the tail into the head, and the loop ends back at
    src[L-xf] - so the seam is continuous by construction. Returns None when
    the source is too short to loop this way.
    """
    if dst.exists() and dst.stat().st_size > 5000:
        return dst
    L = float(subprocess.check_output(
        [FFPROBE, "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(src)], text=True).strip())
    if L <= 2.0:
        return None
    # Retain the default 3 s crossfade for long bed renders; adapt shorter
    # AudioGen sources down to one third of their duration so loopable ambient
    # candidates are not silently demoted to a single one-shot play.
    xf = min(max(0.25, float(xf)), L / 3.05)
    if xf < 0.5:
        return None
    lc = L - xf
    graph = (
        f"[0:a]asplit=3[a][b][c];"
        f"[a]atrim=start={lc:.4f}:end={L:.4f},asetpts=PTS-STARTPTS[t];"
        f"[b]atrim=start=0:end={xf:.4f},asetpts=PTS-STARTPTS[h];"
        f"[c]atrim=start={xf:.4f}:end={lc:.4f},asetpts=PTS-STARTPTS[m];"
        f"[t][h]acrossfade=d={xf:.4f}:c1=tri:c2=tri[th];"
        f"[th][m]concat=n=2:v=0:a=1[out]"
    )
    dst.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(src),
                    "-filter_complex", graph, "-map", "[out]",
                    "-c:a", "pcm_s16le", str(dst)],
                   check=True, capture_output=True, text=True)
    return dst


def _measure_peak(path: Path, start: float = 0.0, dur: float | None = None) -> float | None:
    """Peak of the region that will actually be played, not of the whole file.

    Cues are trimmed to the story beat (`shot_len`) before placement, so a file
    whose loudest hit sits outside that window would otherwise be normalised
    against energy the listener never hears - which is how a 0 dBFS source ends
    up 12 dB under its intended -7 dB.
    """
    args = [FFMPEG, "-hide_banner", "-nostats"]
    # Trim on the INPUT side: an output-side -t does not restrict what
    # volumedetect reports (verified: it still measures the whole stream).
    if start > 0:
        args += ["-ss", f"{start:.4f}"]
    if dur:
        args += ["-t", f"{dur:.4f}"]
    args += ["-i", str(path), "-af", "volumedetect", "-f", "null", "NUL"]
    v = subprocess.run(args, capture_output=True, text=True)
    m = re.search(r"max_volume:\s*(-?\d+(?:\.\d+)?)\s*dB", v.stderr or "")
    return float(m.group(1)) if m else None


class SilentCue(RuntimeError):
    """A one-shot SFX window is silent; the cue is dropped, the render continues."""


def _one_shot_gain_db(level_db: float, peak_dbfs: float) -> float:
    """Normalize the played slice to its pre-fader target (0 dBFS for DRS).

    A cue whose played window is essentially silent (below ``_SILENT_WINDOW_DBFS``)
    is dropped by the caller; anything merely quiet is clamped to the maximum
    corrective gain instead of aborting the whole segment render. A 37.6 dB boost
    on a typing cue used to raise here and killed the entire segments stage.
    """
    gain = float(level_db) - float(peak_dbfs)
    if gain > 36.0:
        if float(peak_dbfs) <= _SILENT_WINDOW_DBFS:
            raise SilentCue(
                f"cue window is silent ({peak_dbfs:.1f} dBFS); dropping cue")
        print(f"[sfx] clamped gain {gain:.1f} dB -> 36.0 dB "
              f"(peak {peak_dbfs:.1f} dBFS)", flush=True)
        gain = 36.0
    return gain


# A cue whose played window is essentially silent must not receive an
# unlimited boost, and no cue needs more than this much corrective gain.
_SILENT_WINDOW_DBFS = -50.0
_MAX_TRIM_GAIN_DB = 18.0
# Generated cues routinely start with a little silence, which pushes the
# perceived hit late of the spoken word it belongs to. A cue is aligned by
# trimming that head so its first real transient lands on the anchor.
_ONSET_FLOOR_DB = 20.0     # "hit" = first sample within 20 dB of the cue peak
_MAX_ONSET_TRIM_S = 1.5    # generated clips often pad up to a second of headroom;
                           # trimming only part of it left the hit late (measured
                           # 450 ms off) so the cap must clear a full second
_MAX_ONSET_TRIM_FRACTION = 0.6   # never eat more than this much of the clip
HIT_TOLERANCE_MS = 120     # a placed hit must land within this of its anchor


def cue_onset(path: Path, start: float = 0.0, dur: float | None = None,
              peak_db: float | None = None) -> float:
    """Seconds from `start` to the cue's first transient (its hit point).

    silencedetect's events must be read IN ORDER: for a file that begins with
    the sound, the first event is a `silence_start` at the end of the hit, and
    ffmpeg also emits a spurious `silence_end` at EOF. Treating that EOF event
    as the onset (the earlier bug) trimmed whole cues away to silence.
    """
    peak = peak_db if peak_db is not None else _measure_peak(path, start, dur)
    if peak is None:
        return 0.0
    args = [FFMPEG, "-hide_banner", "-nostats"]
    if start > 0:
        args += ["-ss", f"{start:.4f}"]
    if dur:
        args += ["-t", f"{dur:.4f}"]
    args += ["-i", str(path), "-af",
             f"silencedetect=noise={peak - _ONSET_FLOOR_DB:.3f}dB:d=0.005",
             "-f", "null", "NUL"]
    out = subprocess.run(args, capture_output=True, text=True).stderr or ""
    events = re.findall(r"silence_(start|end):\s*([\d.]+)", out)
    if not events:
        return 0.0
    first_kind, first_pos = events[0][0], float(events[0][1])
    if first_kind == "end" or first_pos > 0.02:
        # The clip is already sounding when it starts.
        return 0.0
    for kind, pos in events[1:]:
        if kind == "end":
            limit = _MAX_ONSET_TRIM_S
            if dur:
                limit = min(limit, dur * _MAX_ONSET_TRIM_FRACTION)
            return max(0.0, min(float(pos), limit))
    return 0.0


def analyse_hit_points(track: Path, cues: list[dict],
                       tolerance_ms: int = HIT_TOLERANCE_MS) -> dict:
    """Measure where every placed hit actually lands, then judge it.

    Reads the BUILT track (not the sources), so it covers gain, trim, fades and
    delay as they were really applied. `ok` is False only when a hit is further
    than the tolerance from the anchor it was written to.
    """
    checked: list[dict] = []
    late: list[dict] = []
    for cue in cues:
        start = float(cue.get("start_s") or 0.0)
        window = max(0.35, min(float(cue.get("play_s") or 1.0), 2.0))
        peak = _measure_peak(track, start, window)
        if peak is None or peak <= _SILENT_WINDOW_DBFS:
            rec = {"prompt": cue.get("prompt"), "type": cue.get("type"),
                   "start_s": round(start, 3), "hit_s": None,
                   "hit_offset_ms": None, "peak_dbfs": peak}
            late.append(rec)
            continue
        hit = cue_onset(track, start, window, peak_db=peak)
        expected_pre_roll = float(cue.get("pre_roll_s") or 0.0)
        offset_ms = round((hit - expected_pre_roll) * 1000.0)
        rec = {"prompt": cue.get("prompt"), "type": cue.get("type"),
               "start_s": round(start, 3),
               "anchor": cue.get("anchor"),
               "anchor_word_time_s": cue.get("anchor_word_time_s"),
               "anchor_target_s": cue.get("anchor_target_s"),
               "pre_roll_s": round(expected_pre_roll, 4),
               "hit_s": round(start + hit, 3),
               "hit_offset_ms": offset_ms,
               "lead_trim_s": cue.get("lead_trim_s"),
               "peak_dbfs": peak}
        if cue.get("type") == "sfx":
            if abs(offset_ms) > tolerance_ms:
                late.append(rec)
            else:
                checked.append(rec)
        else:
            checked.append(rec)   # beds are continuous; only presence matters
    checked.sort(key=lambda r: r["start_s"])
    return {"ok": not late, "tolerance_ms": tolerance_ms,
            "hits": checked, "off_target": late,
            "checked": len(checked), "off_target_count": len(late)}


def correct_hit_prerolls(cues: list[dict], hit_report: dict) -> list[dict]:
    """Adjust cue pre-roll from measured rendered-track onset error.

    `analyse_hit_points` measures the finished one-shot bus after source trimming
    and the required edge fades. For each off-target cue, move its start earlier
    by the measured late offset (or later for an early onset), bounded by the
    available pre-anchor audio. Returns the cues changed; callers must rebuild
    the track and re-measure before accepting it.
    """
    changed=[]
    for hit in hit_report.get("off_target",[]):
        prompt=str(hit.get("prompt") or "")
        target=hit.get("anchor_target_s");reported_start=hit.get("start_s")
        candidates=[c for c in cues if str(c.get("prompt") or "")==prompt and
                    (target is None or abs(float(c.get("anchor_target_s") or 0)-float(target))<0.002) and
                    (reported_start is None or abs(float(c.get("start_s") or 0)-float(reported_start))<0.002)]
        if len(candidates)!=1:continue
        cue=candidates[0]
        error=float(hit.get("hit_offset_ms") or 0)/1000.0
        old=float(cue.get("pre_roll_s") or 0.0)
        desired=old+error
        segment_lead=max(0.0,float(cue.get("anchor_word_time_s") or 0.0))
        # At a segment boundary, permit a tiny cross-boundary pre-roll into the
        # previous timeline asset so a slow attack can still land on the word.
        # Bound it by the episode-global target to ensure no cue starts before t=0.
        episode_lead=max(0.0,float(cue.get("anchor_target_s") or 0.0))
        available=min(episode_lead,segment_lead+0.05)
        # Clamp to the usable pre-anchor silence; if the requested correction
        # exceeds it, apply the maximum safe shift and let the measured recheck
        # fail closed if the residual error is still outside tolerance.
        new=min(available,max(0.0,desired))
        delta=new-old
        if abs(delta)<1e-6:continue
        cue["pre_roll_s"]=round(new,4)
        cue["start_s"]=round(float(cue["start_s"])-delta,4)
        cue["measured_preroll_adjustment_s"]=round(delta,4)
        changed.append(cue)
    return changed
def trim_to_hit(src: Path, dst: Path) -> Path | None:
    """Trim a cue to just its own hit (head silence and tail removed).

    Used as the unit of a repeating cue: a "water drop" file is mostly silence,
    so repeating the raw file would space the drops by the file's length rather
    than by the interval the story asks for.
    """
    peak = _measure_peak(src)
    if peak is None or peak <= _SILENT_WINDOW_DBFS:
        return None
    onset = cue_onset(src, peak_db=peak)
    natural = float(subprocess.check_output(
        [FFPROBE, "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(src)], text=True).strip())
    # last sample within 30 dB of the peak
    out = subprocess.run(
        [FFMPEG, "-hide_banner", "-nostats", "-i", str(src), "-af",
         f"silencedetect=noise={peak - 30.0:.3f}dB:d=0.02",
         "-f", "null", "NUL"], capture_output=True, text=True).stderr or ""
    ends = [float(m) for m in re.findall(r"silence_end:\s*([\d.]+)", out)]
    starts = [float(m) for m in re.findall(r"silence_start:\s*([\d.]+)", out)]
    tail = natural
    for s in starts:
        if s > onset + 0.02:
            tail = s
            break
    if ends and max(ends) > onset + 0.02 and starts:
        tail = min(starts[-1], natural) if starts[-1] > onset else natural
    body = max(0.08, min(tail - onset, natural - onset))
    dst.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(src), "-af",
                    f"atrim=start={onset:.4f}:end={onset + body:.4f},"
                    f"asetpts=PTS-STARTPTS", "-c:a", "pcm_s16le", "-ar", "48000",
                    "-ac", "1", str(dst)], check=True, capture_output=True, text=True)
    return dst


def make_repeating(src: Path, interval_s: float, total_s: float,
                   dest: Path) -> Path | None:
    """One hit every `interval_s` seconds across `total_s` (e.g. a dripping tap).

    The unit is the cue trimmed to its own hit, then placed at exact offsets and
    summed, so the rhythm is the story's - a 2.5 s drip is a 2.5 s drip no matter
    how long the generated file happens to be.
    """
    interval = float(interval_s)
    total = float(total_s)
    if interval <= 0.2 or total <= 0.6:
        return None
    if dest.exists() and dest.stat().st_size > 5000:
        return dest
    unit = trim_to_hit(src, dest.with_name(dest.stem + "__unit.wav"))
    if unit is None:
        return None
    # Only copies that fit inside the window: a hit placed at exactly `total`
    # would be truncated by the final atrim (a silent last drip).
    count = int((total - 0.05) / interval) + 1
    count = max(1, min(count, 240))
    chains, labels, inputs = [], [], []
    for i in range(count):
        inputs += ["-i", str(unit)]
        chains.append(f"[{i}:a]adelay={int(round(i * interval * 1000))}:all=1[p{i}]")
        labels.append(f"[p{i}]")
    graph = (";".join(chains) + ";" + "".join(labels)
             + f"amix=inputs={count}:duration=longest:normalize=0,"
               f"atrim=0:{total:.4f},asetpts=PTS-STARTPTS,"
               f"alimiter=limit=0dB,aresample=48000[out]")
    dest.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run([FFMPEG, "-y", "-v", "error", *inputs, "-filter_complex",
                           graph, "-map", "[out]", "-c:a", "pcm_s16le",
                           "-ar", "48000", "-ac", "1", str(dest)],
                          capture_output=True, text=True)
    if proc.returncode != 0 or not dest.exists():
        print(f"[sfx] repeat build failed for {src.name}: "
              f"{(proc.stderr or '')[-300:]}", flush=True)
        return None
    return dest


def align_to_hit(src: Path, natural: float, max_passes: int = 5) -> tuple[float, float, list[dict]]:
    """Iteratively walk the head of a cue up to its first real transient.

    A single trim is not enough: trimming to the detected onset can expose a
    slightly later transient (and a generated clip may hold 2 s+ of near-silence
    before its hit). Each pass measures the onset of what remains and advances
    the head, so the cue's audible hit lands on the spoken anchor. Returns
    (lead, peak_of_played_region, passes) with the played region running from
    `lead` to the end of the clip.
    """
    lead = 0.0
    limit = max(0.0, natural * _MAX_ONSET_TRIM_FRACTION)
    passes: list[dict] = []
    for _ in range(max_passes):
        remaining = natural - lead
        if remaining <= 0.05:
            break
        peak = _measure_peak(src, lead, remaining)
        if peak is None or peak <= _SILENT_WINDOW_DBFS:
            break
        rel = cue_onset(src, lead, remaining, peak_db=peak)
        passes.append({"lead_s": round(lead, 4), "peak_dbfs": round(peak, 2),
                       "onset_s": round(rel, 4)})
        if rel < 0.01:
            break
        step = min(rel, max(0.0, limit - lead))
        if step <= 0.0:
            break
        lead += step
    peak = _measure_peak(src, lead, max(0.05, natural - lead))
    return lead, (peak if peak is not None else _SILENT_WINDOW_DBFS), passes


def clean_one_shot(path: Path, backup_dir: Path | None = None) -> dict:
    """Trim a cached one-shot so it STARTS at its hit (in place, one backup).

    Generated clips routinely carry up to a couple of seconds of near-silence
    before the transient. Left in place, that silence pushes every placement late
    of the spoken word it belongs to, and no amount of downstream trimming can be
    right for all cues at once. Cleaning the asset keeps the library honest: the
    file starts where the sound starts.
    """
    natural = float(subprocess.check_output(
        [FFPROBE, "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(path)], text=True).strip())
    peak = _measure_peak(path, 0.0, natural)
    if peak is None or peak <= _SILENT_WINDOW_DBFS:
        return {"file": path.name, "action": "skip-silent", "lead_s": 0.0}
    lead = 0.0
    for _ in range(6):
        remaining = natural - lead
        if remaining <= 0.05:
            break
        p = _measure_peak(path, lead, remaining)
        if p is None or p <= _SILENT_WINDOW_DBFS:
            break
        rel = cue_onset(path, lead, remaining, peak_db=p)
        if rel < 0.02:
            break
        if lead + rel > natural * 0.9:
            break
        lead += rel
    if lead < 0.02:
        return {"file": path.name, "action": "already-clean", "lead_s": 0.0}
    if backup_dir is not None:
        backup_dir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, backup_dir / path.name)
    tmp = path.with_name(path.stem + "__clean.wav")
    proc = subprocess.run(
        [FFMPEG, "-y", "-v", "error", "-i", str(path), "-af",
         f"atrim=start={lead:.4f},asetpts=PTS-STARTPTS", "-ac", "1",
         "-ar", "48000", "-c:a", "pcm_s16le", str(tmp)],
        capture_output=True, text=True)
    if proc.returncode != 0 or not tmp.exists():
        tmp.unlink(missing_ok=True)
        return {"file": path.name, "action": "failed", "lead_s": lead}
    shutil.move(str(tmp), str(path))
    return {"file": path.name, "action": "cleaned", "lead_s": round(lead, 4)}


def clean_cache() -> dict:
    """Clean every indexed one-shot; ambience beds are left alone (looped)."""
    index = sfx_library.load_index()
    rows = []
    for entry in index.get("entries", {}).values():
        if entry.get("kind") != "sfx":
            continue
        path = sfx_library.CACHE_DIR / str(entry.get("path", ""))
        if not path.is_file():
            continue
        rows.append(clean_one_shot(path, sfx_library.RAW_DIR))
    cleaned = [r for r in rows if r["action"] == "cleaned"]
    return {"checked": len(rows), "cleaned": len(cleaned),
            "already_clean": sum(1 for r in rows if r["action"] == "already-clean"),
            "skipped_silent": sum(1 for r in rows if r["action"] == "skip-silent"),
            "failed": [r for r in rows if r["action"] == "failed"],
            "details": cleaned}


def build_track(cues: list[dict], total_s: float, out_path: Path) -> Path | None:
    """Build a full-length stem from approved source files only.

    Each one-shot is peak-normalized and placed at its measured word anchor; the
    final renderer applies -15 dB (ducked to -16 dB during narration). Reviewed
    ambience is looped/faded and mixed at -22 dB (-23 dB under narration).
    """
    for cue in cues:
        kind = "ambience" if cue.get("type") == "ambience" else "sfx"
        if not _approved_path_for_kind(cue.get("path", ""), kind):
            allowed = (sfx_library.AMBIENCE_REVIEW_DIR if kind == "ambience"
                       else sfx_library.SFX_SOURCE_ROOT)
            raise RuntimeError(
                f"refusing non-approved {kind} asset: {cue.get('path')!r}; "
                f"only files under {allowed} are allowed")
    cues = [c for c in cues if Path(c.get("path", "")).exists()]
    if not cues or total_s <= 5:
        return None
    inputs: list[str] = []
    chains: list[str] = []
    labels: list[str] = []
    for i, cue in enumerate(cues):
        src = Path(cue["path"])
        delay_ms = int(round(float(cue["start_s"]) * 1000))
        if cue["type"] == "ambience":
            # Loop the approved source via a separate derivative, then normalize
            # this cue's rendered input peak inside the stem-build filter graph.
            # Never loudnorm or overwrite any WAV source file.
            natural = float(subprocess.check_output(
                [FFPROBE, "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=nw=1:nk=1", str(src)], text=True).strip())
            identity = hashlib.sha1((str(src.resolve()).casefold()+f"|{src.stat().st_size}|{src.stat().st_mtime_ns}").encode()).hexdigest()[:10]
            loop_path = sfx_library.LOOPS_DIR / f"{src.stem}_{identity}__peaknorm_v1_loop.wav"
            looped = make_loopable(src, loop_path)
            play_src = looped or src
            inputs += ["-stream_loop", "-1", "-i", str(play_src)]
            bed_len = max(1.0, float(cue["end_s"]) - float(cue["start_s"]))
            fade_in = min(float(cue.get("fade_in_s", BED_FADE_S)), bed_len / 4)
            fade_out = min(float(cue.get("fade_out_s", BED_FADE_S)), bed_len / 4)
            body = (f"atrim=0:{bed_len:.4f},asetpts=PTS-STARTPTS,"
                    f"afade=t=in:curve=qsin:d={fade_in:.3f},"
                    f"afade=t=out:curve=qsin:st={max(0.0, bed_len - fade_out):.3f}:d={fade_out:.3f}")
            cue_peak = _measure_peak(play_src, 0.0, min(natural, float(subprocess.check_output(
                [FFPROBE, "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=nw=1:nk=1", str(play_src)], text=True).strip())))
            cue_peak = cue_peak if cue_peak is not None else _SILENT_WINDOW_DBFS
            if cue_peak <= _SILENT_WINDOW_DBFS:
                raise RuntimeError(f"ambience source is silent or unreadable: {src}")
            gain = _one_shot_gain_db(float(cue.get("level_db", AMBIENCE_DB)), cue_peak)
            cue["play_s"] = round(bed_len, 4)
            cue["normalization_gain_db"] = round(gain, 4)
            cue["normalized_peak_target_dbfs"] = float(cue.get("level_db", AMBIENCE_DB))
            cue["source_file_modified"] = False
        else:
            # One-shot: play only as long as the story beat needs -
            # the cue's end_s is its offset-to-paragraph-end window,
            # and the natural clip length is the cap. A 1 s tap in a
            # 6 s paragraph stays 1 s; a 12 s creak in a 4 s
            # paragraph end. One-shots receive the requested 300 ms fades.
            natural = float(subprocess.check_output(
                [FFPROBE, "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=nw=1:nk=1", str(src)], text=True).strip())
            want = float(cue.get("end_s") or 0.0) - float(cue["start_s"])
            repeat_s = float(cue.get("repeat_s") or 0.0)
            # A CLAP winner can be acoustically unusable: its played slice is so
            # quiet that normalising it to the 0 dBFS one-shot target needs an
            # absurd boost (measured: -37.6 dBFS -> 37.6 dB on ep032's "typing"
            # cues). One such asset used to abort a finished 3-hour render. Walk
            # the recorded ranked candidates first; _one_shot_gain_db stays the
            # authority, and if nothing qualifies the original failure is raised
            # with the same diagnostics as before.
            level_db = min(float(cue.get("level_db", SFX_DB)), SFX_DB)
            alternates = [Path(c.get("path"))
                          for c in ((cue.get("clap_match") or {}).get("ranked") or [])
                          if c.get("path")]
            selection = None
            first_failure = None
            for candidate in [src] + [p for p in alternates if p != src]:
                cand_peak = None
                try:
                    if not candidate.is_file() or not _approved_path_for_kind(str(candidate), "sfx"):
                        continue
                    cand_natural = float(subprocess.check_output(
                        [FFPROBE, "-v", "error", "-show_entries", "format=duration",
                         "-of", "default=nw=1:nk=1", str(candidate)], text=True).strip())
                    cand_src, cand_repeat = candidate, 0.0
                    if repeat_s > 0 and want > repeat_s:
                        rep = make_repeating(candidate, repeat_s, want,
                                             sfx_library.REPEATS_DIR
                                             / f"{candidate.stem}__r{repeat_s:g}s_{want:.1f}s.wav")
                        if rep is not None:
                            cand_src, cand_natural, cand_repeat = rep, want, repeat_s
                    if cue.get("align_hit", True):
                        cand_lead, _p, cand_passes = align_to_hit(cand_src, cand_natural)
                    else:
                        cand_lead, cand_passes = 0.0, []
                    cand_play_end = (min(cand_natural, cand_lead + want)
                                     if want > 0 else cand_natural)
                    cand_play_len = max(0.05, cand_play_end - cand_lead)
                    cand_peak = _measure_peak(cand_src, cand_lead, cand_play_len)
                    cand_peak = (cand_peak if cand_peak is not None
                                 else _SILENT_WINDOW_DBFS)
                    if cand_peak <= _SILENT_WINDOW_DBFS:
                        raise RuntimeError(
                            f"one-shot source is silent or unreadable: {candidate}")
                    _one_shot_gain_db(level_db, cand_peak)
                except (RuntimeError, subprocess.CalledProcessError,
                        OSError, ValueError) as exc:
                    if first_failure is None:
                        first_failure = (candidate, cand_peak, str(exc))
                    continue
                selection = (cand_src, cand_natural, cand_repeat, cand_lead,
                             cand_passes, cand_play_end, cand_play_len, cand_peak,
                             candidate)
                break
            if selection is None:
                fail_src, fail_peak, fail_msg = first_failure or (src, None, "")
                raise RuntimeError(
                    f"{fail_msg}; cue={cue.get('prompt')} story={cue.get('story')} "
                    f"para={cue.get('para')} anchor={cue.get('anchor')} "
                    f"path={fail_src} candidates_tried="
                    f"{1 + len(alternates)}")
            (src, natural, repeat_used, lead, align_passes, play_end, play_len,
             played_peak, chosen_source) = selection
            if repeat_used:
                cue["repeated_every_s"] = round(repeat_used, 3)
                cue["repeat_layers"] = max(1, int((want - 0.05) / repeat_used) + 1)
            if chosen_source != Path(cue.get("path", "")):
                cue["level_fallback_from"] = str(cue.get("path"))
                cue["path"] = str(chosen_source)
            inputs += ["-i", str(src)]
            cue["hit_align_passes"] = align_passes
            cue["lead_trim_s"] = round(lead, 4)
            cue["play_s"] = round(play_len, 4)
            cue_peak = played_peak
            body = (f"atrim=start={lead:.4f}:end={play_end:.4f},asetpts=PTS-STARTPTS,"
                    f"afade=t=in:d={SHOT_EDGE_FADE_S},"
                    f"afade=t=out:st={max(0.0, play_len - SHOT_EDGE_FADE_S):.3f}:"
                    f"d={SHOT_EDGE_FADE_S}")
        if cue["type"] != "ambience":
            # Normalize the actually played slice to the pre-fader 0 dBFS target;
            # the final render applies the one-shot layer's -9 dB fader later.
            level = min(float(cue.get("level_db", SFX_DB)), SFX_DB)
            if cue_peak is None or cue_peak <= _SILENT_WINDOW_DBFS:
                raise RuntimeError(f"one-shot source is silent or unreadable: {cue.get('path')}")
            try:
                gain = _one_shot_gain_db(level, cue_peak)
            except RuntimeError as exc:
                raise RuntimeError(
                    f"{exc}; cue={cue.get('prompt')} story={cue.get('story')} "
                    f"para={cue.get('para')} anchor={cue.get('anchor')} "
                    f"path={cue.get('path')} play_start={cue.get('start_s')} "
                    f"lead_trim={cue.get('lead_trim_s')} play_s={cue.get('play_s')} "
                    f"played_peak_dbfs={cue_peak:.2f} target_db={level:.2f}"
                ) from exc
            cue["normalization_gain_db"] = round(gain, 4)
            cue["normalized_peak_target_dbfs"] = level
            cue["source_file_modified"] = False
        cue["applied_gain_db"] = round(gain, 4)
        ctx = cue.get("ctx_filter") or ""
        if ctx:
            ctx = "," + ctx
        chains.append(
            f"[{i}:a]aresample=48000,aformat=sample_rates=48000:channel_layouts=mono,"
            f"{body},volume={gain:.3f}dB,adelay={delay_ms}:all=1{ctx}[c{i}]")
        labels.append(f"[c{i}]")
    weights = ["0.0"] + ["1.0"] * len(labels)
    graph = ";".join([
        f"anullsrc=r=48000:cl=mono:d={total_s:.4f}[base]",
        *chains,
        (f"[base]{''.join(labels)}amix=inputs={len(labels) + 1}:duration=first:"
         f"weights={' '.join(weights)}:normalize=0[x]"),
        "[x]alimiter=limit=0dB,aresample=48000[out]",
    ])
    out_path.parent.mkdir(parents=True, exist_ok=True)
    # Windows CreateProcess has a 32,767-character command-line ceiling. A
    # full-episode SFX bed can have dozens of branches, so keep the generated
    # filter graph in a sibling script file rather than passing it as one argv
    # string. This preserves the exact FFmpeg graph while allowing long episodes.
    graph_path = out_path.with_suffix(out_path.suffix + ".filter.txt")
    graph_path.write_text(graph, encoding="utf-8")
    proc = subprocess.run(
        [FFMPEG, "-y", "-v", "error", *inputs,
         "-filter_complex_script", str(graph_path),
         "-map", "[out]", "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "1",
         str(out_path)], capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"sfx track render failed: {(proc.stderr or '')[-800:]}")
    if not out_path.exists() or out_path.stat().st_size < 5000:
        raise RuntimeError(f"sfx track missing/empty: {out_path}")
    return out_path


def verify_track(track: Path, cues: list[dict]) -> dict:
    """Per-cue presence evidence: peak inside each cue's window."""
    evidence = {"track": str(track), "cues": len(cues), "checked": [], "missing": []}
    for cue in cues:
        start = float(cue["start_s"])
        dur = 1.0 if cue["type"] == "sfx" else min(3.0, float(cue["end_s"]) - start)
        if dur <= 0:
            continue
        v = subprocess.run(
            [FFMPEG, "-hide_banner", "-nostats",
             "-ss", f"{max(0.0, start):.3f}", "-t", f"{dur:.3f}",
             "-i", str(track), "-af", "volumedetect", "-f", "null", "NUL"],
            capture_output=True, text=True)
        m = re.search(r"max_volume:\s*(-?\d+(?:\.\d+)?)\s*dB", v.stderr or "")
        peak = float(m.group(1)) if m else None
        rec = {"prompt": cue.get("prompt"), "type": cue["type"],
               "start_s": start, "peak_dbfs": peak}
        (evidence["checked"] if (peak is not None and peak > -50) else evidence["missing"]).append(rec)
    evidence["ok"] = not evidence["missing"]
    return evidence


def write_schedule(path: Path, cues: list[dict], total_s: float,
                   skipped: list[dict] | None = None) -> None:
    """Persist the resolved cue timeline.

    `skipped` records heuristic story-action cues whose anchor word ASR did not
    return. They are intentionally dropped from the mix, and the checklist gate
    accounts for them so a legitimately skipped action is not read as a missing
    effect.
    """
    path.write_text(json.dumps({"total_s": total_s, "cues": cues,
                                "skipped_action_cues": skipped or []}, indent=2),
                    encoding="utf-8")
