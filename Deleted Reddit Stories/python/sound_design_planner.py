"""Sound-design planner: the Gemma 4 LLM pass that reads the narration script.

Produces `episodes/<episode>/sound_design.json` - the single source of truth
for everything the sound layers do:

    ambience   continuous background beds covering paragraph ranges
    sfx        one-shot sound effects anchored to exact spoken word timings
    meta       the classification of every bracketed/italic candidate span:
               "sound" (removed from the spoken TTS, generated as audio) or
               "keep"  (emphasis, vocalisations, headers - spoken as written)
    dialogue   one location treatment per quotation, selected after reading
               its complete paragraph context; all unmatched dialogue fails closed

Anchoring: paragraph numbers use the TTS numbering (1..N ==
tts_paragraphs/<name>/000N.wav). SFX anchors resolve against actual ASR word
start-times for that paragraph audio; no character-proportion or fixed offsets.

Everything is validated here - out-of-range paragraph numbers, unknown
presets, stale/uncurated ambience files, weak ambience evidence, oversized
prompts and duplicate/overlapping cues are dropped rather than trusted. A story
whose LLM pass fails gets a deterministic non-ambience fallback; ambience is
omitted instead of guessed from global keywords or a location-only match.

CLI:
    python sound_design_planner.py --episode episodes/episode_025
    python sound_design_planner.py --episode ... --story 3 --force
    python sound_design_planner.py --episode ... --dry-run
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

# `local_llm` lives in the parent System Breakers tree, next to the runtime.
_SYS_BREAKERS = Path(r"F:/aaaaaVIBECODING/System Breakers")
if str(_SYS_BREAKERS) not in sys.path:
    sys.path.insert(0, str(_SYS_BREAKERS))

from drs_llm_config import DRS_LLM_MODEL, configure_drs_llm
configure_drs_llm()

import sound_meta  # noqa: E402
from dialogue_fx import (DEFAULT_PRESET, DEFAULT_INTENSITY, PRESETS,
                         split_story_dialogue_runs)  # noqa: E402
from tts_sentence_utils import split_tts_paragraphs  # noqa: E402

PLAN_NAME = "sound_design.json"
SFX_DB_DEFAULT = 0.0  # Per-cue pre-fader peak-normalization target; final layer fader is -9 dB.
AMBIENCE_DB_DEFAULT = 0.0  # Peak-normalization target; final fader -11 dB plus DialogueFX lift.
AMBIENCE_DUCK_DB = -12.0
MAX_AMBIENCE_PER_STORY = (8 if os.environ.get("DRS_AMBIENCE_ENABLED", "0").strip().lower()
                          in ("1", "true", "yes", "on") else 0)
MAX_AMBIENCE_SPAN_PARAGRAPHS = 24
MAX_SFX_PER_STORY = 14
MAX_ACTION_SFX_PER_STORY = 16
DEFAULT_SFX_SECONDS = 2.0
MAX_DIALOGUE_QUOTES_PER_STORY = 256
MAX_META_CANDIDATES = 40
MAX_PROMPT_CHARS = 120
_DIALOGUE_QUOTE_RE = re.compile(r"\u201c([^\u201d]+)\u201d|\"([^\"]+)\"|\u2018([^\u2019]+)\u2019")
LLM_TIMEOUT = float(os.environ.get("DRS_SOUND_LLM_TIMEOUT", "420"))
# The shared Gemma 4 server can be mid-boot when the planner first calls it
# The Gemma cpp server can briefly answer 503 while the model loads; retries cover that
# short transition without attempting to start or load a model.
LLM_ATTEMPTS = int(os.environ.get("DRS_SOUND_LLM_ATTEMPTS", "7"))
LLM_RETRY_DELAYS = [15, 30, 45, 60, 90, 120]
PROMPT_VERSION = 22


def _dialogue_occurrences(paragraphs: list[str]) -> list[list[tuple[int, str]]]:
    """Quote content per paragraph, with open quotes carried across paragraphs."""
    grouped = split_story_dialogue_runs(paragraphs)
    result: list[list[tuple[int, str]]] = []
    for runs in grouped:
        rows = []
        for kind, raw, idx in runs:
            if kind != "dialogue" or idx is None:
                continue
            quote = raw.strip()
            if quote[:1] in ('“', '"', '‘'):
                quote = quote[1:]
            if quote[-1:] in ('”', '"', '’'):
                quote = quote[:-1]
            if quote.strip():
                rows.append((idx, quote.strip()))
        result.append(rows)
    return result

# Retired mapping data; never consumed. Ambient selection is LLM-context-only.
# ambience prompt that is KNOWN to exist in the sfx_library index (checked
# at runtime against available_ambience_catalog). Prompts here must use the
# exact short names exposed by the catalog so the `prompt in available_beds`
# membership test actually succeeds. Ordered; the first few hits per story
# become beds.
# Retired mapping data; never consumed. Ambient selection is LLM-context-only.
# ambience prompt that is KNOWN to exist in the sfx_library index. ONLY prompts
# exposed by available_ambience_catalog() are listed here so the
# `prompt in available_beds` membership test in _deterministic_story_plan
# succeeds. Ordered; the first few hits per story become beds.
_KEYWORD_AMBIENCE = [
    (r"\brain(?:ing|s|y)?\b|\bdrizzle|\bstorm|\bthunder", "rain"),
    (r"\bwind(?:y|s)?\b|\bgale|\bhowl(?:ing|s)? wind", "wind"),
    (r"\bocean\b|\bwaves\b|\bsea\b|\bbeach\b|\bsurf\b", "ocean waves"),
    (r"\bcity\b|\btraffic\b|\bstreet\b|\bdowntown\b|\bsirens\b", "crowd murmur"),
    (r"\bschool\b|\bclassroom\b|\bhallway\b|\bcorridor\b", "school ambience"),
    (r"\bchurch\b|\bchapel\b|\bcathedral\b", "church ambience"),
    (r"\bfire\b|\bcampfire\b|\bflames\b|\bbonfire\b", "fire crackling"),
    (r"\btrain\b|\bsubway\b|\bstation\b", "train station"),
    (r"\boffice\b|\bworkplace\b", "office ambience"),
    (r"\bfactory\b|\bindustrial\b", "factory"),
    (r"\bfarm\b|\bfarmland\b|\bbarn\b", "farm"),
    (r"\bforest\b|\bwoods\b|\btrees\b|\bleaves\b", "forest ambience"),
    (r"\bairport\b|\bairplane\b|\bflight\b", "airport"),
]


def _sha16(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _clean_prompt(text, limit: int = MAX_PROMPT_CHARS) -> str:
    s = re.sub(r"\s+", " ", str(text or "")).strip().strip('"').strip("'")
    s = re.sub(r"^(?:a |an |the )?(?:sound|sfx|audio)\s+of\s+", "", s, flags=re.I)
    # The model likes to append "sound"/"sounds"/"sound effect" - the
    # generator prompt reads better without the redundant tail.
    s = re.sub(r"[\s,.-]*\b(?:sound effects?|sounds?|sfx)\s*$", "", s, flags=re.I)
    return s.strip(" .,-")[:limit]


def _story_paragraphs(ep: Path, story: int) -> list[str]:
    transcript = ep / f"story_{story:02d}_transcript.txt"
    if not transcript.exists():
        return []
    return split_tts_paragraphs(transcript.read_text(encoding="utf-8"))


def _story_title(ep: Path, story: int) -> str:
    sj = ep / f"story_{story:02d}.json"
    if sj.exists():
        try:
            return str(json.loads(sj.read_text(encoding="utf-8")).get("title") or "")
        except Exception:
            return ""
    return ""


def _force_keep_textual_asterisk(candidate: dict, prompt: str | None = None) -> bool:
    """Don't let an LLM turn dialogue/emphasis/header text into removable audio cues."""
    kind = str(candidate.get("kind") or "").casefold()
    inner = str(candidate.get("inner") or "").strip()
    prompt_text = str(prompt or "").strip().casefold()
    if kind == "bracket" and (
            prompt_text.startswith("text-to-s")
            or re.search(r"\b(?:log|chapter|entry|file|transcript|header)\b", inner, re.I)):
        return True
    if kind != sound_meta.KIND_ASTERISK:
        return False

    tokens = re.findall(r"[A-Za-z0-9]+(?:'[A-Za-z0-9]+)?", inner.casefold())
    sound_words = (getattr(sound_meta, "_ONOMATOPOEIA", set())
                   | getattr(sound_meta, "_VOCAL_WORDS", set()))
    if len(tokens) == 1 and tokens[0] not in sound_words:
        return True
    if str(prompt or "").strip().casefold() == "emphasis":
        return True
    speech_words = {"i", "i'm", "i've", "i'll", "you", "you're", "you've", "you'll",
                    "we", "we're", "they", "he", "she", "it", "it's", "my", "your",
                    "our", "me", "is", "was", "were", "are", "will", "would", "should",
                    "can", "can't", "do", "did", "does", "have", "has", "had", "go", "get",
                    "when", "what", "where", "why", "how", "because", "not", "no", "yes"}
    if str(prompt or "").strip().casefold() == "vocalisation" and len(tokens) >= 3:
        if any(token in speech_words for token in tokens) or re.search(r"[.!?]", inner):
            return True
    return False


def _collect_candidates(paragraphs: list[str]) -> list[dict]:
    """Meta candidates for the whole story, deduped by RAW text.

    The planner classifies each raw string once; stripping later removes every
    occurrence of an approved raw. Candidates that a deterministic rule already
    settles (onomatopoeia, vocalisations, headers, explicit markers) are
    resolved HERE and never reach the model.
    """
    resolved: dict[str, dict] = {}
    pending: dict[str, dict] = {}
    for p_index, para in enumerate(paragraphs, 1):
        for span in sound_meta.extract_candidates(para):
            if span.raw in resolved:
                resolved[span.raw]["paragraphs"].append(p_index)
                continue
            if span.raw in pending:
                pending[span.raw]["paragraphs"].append(p_index)
                continue
            decision = sound_meta.deterministic_decision(span)
            if decision is None and span.kind == sound_meta.KIND_ASTERISK:
                tokens = re.findall(r"[A-Za-z0-9]+(?:'[A-Za-z0-9]+)?", span.inner.casefold())
                sound_words = (getattr(sound_meta, "_ONOMATOPOEIA", set())
                               | getattr(sound_meta, "_VOCAL_WORDS", set()))
                if len(tokens) == 1 and tokens[0] not in sound_words:
                    decision = {"decision": "keep", "prompt": None,
                                "source": "deterministic-single-word-emphasis"}
            record = {"id": len(resolved) + len(pending) + 1,
                      "raw": span.raw, "inner": span.inner, "kind": span.kind,
                      "paragraphs": [p_index],
                      "offset_frac": round(span.start / max(1, len(para)), 4),
                      "para_len": len(para)}
            if decision:
                record.update(decision)
                resolved[span.raw] = record
            else:
                pending[span.raw] = record
    out = list(resolved.values()) + list(pending.values())
    out.sort(key=lambda r: r["paragraphs"][0])
    return out


def _estimate_prompt_tokens(paragraphs: list[str], window_start: int,
                            window_end: int) -> int:
    """Approximate token count for the {numbered} narration block of one LLM
    window. Joe 2026-10-13: uses ~4 chars/token (Gemma q1_0 BPE) plus a 50-token
    per-paragraph structural overhead so the estimate stays conservative."""
    block = "\n".join(f"{i+1}. {p}" for i, p in
                      enumerate(paragraphs[window_start:window_end], window_start))
    return len(block) // 4 + (window_end - window_start) * 50


def _token_budget_paragraphs(paragraphs: list[str],
                             token_budget: int) -> int:
    """Largest window of consecutive paragraphs whose narration block fits in
    `token_budget` tokens, leaving room for the system + catalog + shared
    per-chunk prompt (about 2000 tokens). Joe 2026-10-13."""
    narration_budget = token_budget - 2000
    best = 1
    for size in range(8, len(paragraphs) + 1, 4):
        if _estimate_prompt_tokens(paragraphs, 0, size) <= narration_budget:
            best = size
        else:
            break
    return best


def _llm_story_plan_chunked(paragraphs: list[str], story: int, title: str,
                            candidates: list[dict],
                            cached_ambience: list[str],
                            cached_sfx: list[str],
                            window_size: int, system: str) -> dict:
    """Run the sound-design LLM over a long story in token-bounded windows and
    merge the per-window ambience/sfx/meta results. Joe 2026-10-13: works around
    Gemma 4's 12,544-token context ceiling on LM Studio so ep61 (130 paras)
    stops hard-failing with HTTP 400 (n_keep >= n_ctx)."""
    from local_llm import text as llm_text  # noqa: E402
    from drs_system_prompts import build_prompt, messages_for_llm  # noqa: E402

    ambience, sfx, meta = [], [], []
    window_start = 0
    total = len(paragraphs)
    win = max(window_size, 8)
    OVERLAP = 4  # paragraphs carried into the tail of each window for boundary anchors
    pass_num = 0
    while window_start < total:
        window_end = min(window_start + win, total)
        # Include a small overlap at the tail so anchors near a boundary land
        # inside the window that actually sees them. The next window advances
        # past window_end (minus overlap) so the loop terminates.
        if window_start > 0 and window_end < total:
            window_end = min(window_end + OVERLAP, total)
        window_paras = paragraphs[window_start:window_end]
        user = (f"Story {story} title: {title or '(untitled)'}\n\n"
                f"Design the soundscape for paragraphs {window_start+1}"
                f"..{window_end} of {total}.\n")
        user += _sound_design_user_body(window_paras, story, title,
                                       candidates, cached_ambience, cached_sfx)
        messages = messages_for_llm(build_prompt("sound_design", user,
                                                 extra_system=system))
        pass_num += 1
        ok = False
        for attempt in range(1, LLM_ATTEMPTS + 1):
            try:
                completion = llm_text(messages, max_tokens=10000,
                                      temperature=0.2, timeout=LLM_TIMEOUT)
                raw = _parse_json_tolerant(completion)
                if isinstance(raw, dict):
                    ok = True
                    break
                # Non-dict response: treat as a parse failure and retry.
                raise json.JSONDecodeError(
                    f"planner returned {type(raw).__name__}, expected object",
                    "", 0)
            except json.JSONDecodeError as exc:
                # Gemma 4 may emit trailing commentary after the JSON object.
                print(f"[sound] chunked LLM pass {pass_num} JSON parse failed"
                      f" ({exc}); retrying", flush=True)
                last_exc = exc
                if attempt >= LLM_ATTEMPTS:
                    raise
                import time as _time
                _time.sleep(LLM_RETRY_DELAYS[
                    min(attempt - 1, len(LLM_RETRY_DELAYS) - 1)])
            except Exception as exc:  # noqa: BLE001
                last_exc = exc
                if attempt >= LLM_ATTEMPTS or not _is_transient(exc):
                    raise
                delay = LLM_RETRY_DELAYS[
                    min(attempt - 1, len(LLM_RETRY_DELAYS) - 1)]
                print(f"[sound] chunked LLM pass {pass_num}"
                      f" attempt {attempt}/{LLM_ATTEMPTS} failed"
                      f" ({exc}); retrying in {delay}s", flush=True)
                import time as _time
                _time.sleep(delay)
        if not ok:
            raise RuntimeError(f"chunked LLM pass for paras {window_start+1}"
                               f"..{window_end} exhausted retries")
        # The model numbers paragraphs locally within this window. Restore global
        # story indices before merging so later windows never schedule ambience
        # against the opening paragraphs by accident.
        for bed in raw.get("ambience", []):
            if not isinstance(bed, dict):
                continue
            for field in ("start_para", "end_para"):
                try:
                    bed[field] = int(bed[field]) + window_start
                except (KeyError, TypeError, ValueError):
                    pass
        for cue in raw.get("sfx", []):
            if isinstance(cue, dict):
                try:
                    cue["para"] = int(cue["para"]) + window_start
                except (KeyError, TypeError, ValueError):
                    pass
        ambience.extend(raw.get("ambience", []))
        sfx.extend(raw.get("sfx", []))
        meta.extend(raw.get("meta", []))
        print(f"[sound] chunked LLM pass done: paras {window_start+1}"
              f"..{window_end} -> ambience {len(raw.get('ambience', []))}"
              f" sfx {len(raw.get('sfx', []))}", flush=True)
        # Advance past the non-overlapping portion so the loop terminates.
        # Overlap on the tail was only for boundary context within this window.
        window_start = window_end
    return {"ambience": ambience, "sfx": sfx, "meta": meta, "dialogue": []}


def _sound_design_user_body(paragraphs: list[str], story: int, title: str,
                            candidates: list[dict],
                            cached_ambience: list[str],
                            cached_sfx: list[str]) -> str:
    """The repeatable per-window user prompt body for _llm_story_plan_chunked.
    Mirrors the original {numbered}/{cand_block}/catalog template so a chunked
    pass produces results compatible with the single-shot schema.
    Joe 2026-10-13."""
    numbered = "\n".join(f"{i+1}. {p}" for i, p in enumerate(paragraphs))
    if candidates:
        cand_block = "\n".join(
            f"- [{c['id']}] {str(c.get('text') or c.get('raw') or '')}" for c in candidates[:50])
    else:
        cand_block = "Bracketed candidate spans to classify: none."
    ambience_catalog_block = (
        "\n".join(f"- {prompt}" for prompt in cached_ambience)
        if cached_ambience else "(none available)")
    sfx_catalog_block = (
        "\n".join(f"- {prompt}" for prompt in cached_sfx)
        if cached_sfx else "(none available)")
    return f"""Story {story} title: {title or '(untitled)'}

Design the soundscape for this window of the story.

1) "ambience": 0-{MAX_AMBIENCE_PER_STORY} CONTEXT-ADAPTIVE continuous beds; zero is valid. Read the story events sequentially and select a bed for the ongoing scene/activity, not one fixed bed per story or a location label by itself. A quiet room-tone loop is suitable when the span clearly establishes an indoor scene. For an active outdoor scene, a subtle environmental bed may be inferred from the specific action/context (people holding an outdoor sale, investigators arriving at a driveway, walking in a forest); do NOT infer suburb/outdoors from someone's occupation or a bare place name. Do not invent weather, sirens, appliances, birds, or other distinct sources that the story does not mention. Avoid traffic/wind/leaves beds for indoor scenes unless the narration says those sounds are heard from inside. Choose only exact prompts from the curated catalog; every bed needs an exact quote, a concise event-focused story_context, and a selection_reason explaining the match. Add/change beds at meaningful narrative-context boundaries, not arbitrary paragraph changes; allow zero where no bed fits. For rain, state interior/exterior only when exact narration establishes it. Never infer sound from visuals.
2) "sfx": 0-{MAX_SFX_PER_STORY} discrete one-shot events that happen once at a specific spoken moment. For EVERY cue choose "anchor": the exact spoken word or phrase (1-6 words) from that paragraph where it happens. Place it on ASR word timestamps; never estimate offsets. Choose ONLY an exact prompt from the cached one-shot catalog below; if none fits, omit the cue. Never invent prompts or request generated audio.
2b) STORY-DRIVEN ACTION FOLEY: narration constantly describes physical actions that deserve a sound even though the author never bracketed them. Give each DISTINCT narrated action its own one-shot anchored to the exact action word, and use the SIMPLE canonical prompt list verbatim (one plain sound per concept): footsteps, running footsteps, door open, door close, door slam, creak, knock, lock click, doorbell, chair scrape, bed creak, light switch, window open, water drop, splash, alarm beep, phone ring, fridge hum, electricity buzz, camera shutter, page turn, paper rustle, keys, glass break, glass clink, zipper, drawer, match strike, candle blow, writing, typing, bag drop, gun cock, gunshot, handcuffs, body fall, drag, car door, engine start, tyres screech, seatbelt, siren, heartbeat, breathing, vomit, cough, intimacy, scream, branch snap, leaves rustle, digging, axe chop, rain hit, crow, rope strain. Rules: only NARRATION (never inside quotation marks), skip negated actions, at most four per paragraph, skip an action the candidate spans already cover.
CACHED AMBIENT LOOP PROMPTS (choose exact text only):
{ambience_catalog_block}
CACHED ONE-SHOT SFX PROMPTS (choose exact text only):
{sfx_catalog_block}
3) "meta": classify each candidate id. "kind" is "keep" when the narrator should still read it aloud or "sound" when it is a sound direction that must NOT be read. For "sound", choose an exact prompt from the cached one-shot catalog above; if none fits, return "keep".
4) "dialogue": return an empty array in this call.

Rules:
- Paragraph numbers must exist in this window (1..{len(paragraphs)}).
- Sound prompts: plain lowercase description, 3-12 words, no character names, no leading "sound of".
- Ambience beds should not overlap each other.
- Prefer SPECIFIC named sounds over generic ones.

NARRATION PARAGRAPHS:
{numbered}

{cand_block}

Return with STRICT JSON on a SINGLE LINE (minified - no indentation, no
newlines, no markdown fence), in exactly this shape:
{{"ambience":[{{"start_para":1,"end_para":5,"prompt":"exact cached prompt","story_evidence":"exact words from this span","story_context":"what is happening during this span","selection_reason":"why this continuous sound fits"}}],"sfx":[{{"para":7,"anchor":"exact spoken words","prompt":"..."}}],"meta":[{{"id":1,"kind":"keep"}}],"dialogue":[]}}"""


def _llm_story_plan(story: int, title: str, paragraphs: list[str],
                    candidates: list[dict]) -> dict:
    """One Gemma 4 call for one story -> raw plan dict (unvalidated).

    Retries transient failures (503 Loading model, connection resets) with
    backoff; a genuine model/JSON problem raises after the last attempt and
    the caller falls back to the deterministic plan.
    """
    import time as _time
    import urllib.error

    from local_llm import text as llm_text  # noqa: E402

    numbered = "\n".join(f"[{i}] {p}" for i, p in enumerate(paragraphs, 1))
    # Only candidates that a deterministic rule did NOT settle are sent to the
    # model. Ids stay keyed to the FULL candidate list (by_id at validation),
    # so replies still map back even when the id sequence has gaps.
    pending_ids = [i for i, c in enumerate(candidates, 1) if not c.get("decision")]
    if pending_ids:
        cand_lines = "\n".join(
            f"id {i}: {candidates[i - 1]['raw']}  (paragraph {candidates[i - 1]['paragraphs'][0]})"
            for i in pending_ids)
        cand_block = ("Bracketed candidate spans to classify (reply for EVERY id listed):\n"
                      + cand_lines)
    else:
        cand_block = "Bracketed candidate spans to classify: none."

    try:
        import sfx_library
        cached_ambience = sfx_library.available_ambience_catalog()
    except Exception:
        cached_ambience = []
    ambience_catalog_block = ("\\n".join(f"- {prompt}" for prompt in cached_ambience)
                              if cached_ambience else "(none available)")
    try:
        import sfx_library
        cached_sfx = sfx_library.available_sfx_catalog()
    except Exception:
        cached_sfx = []
    sfx_catalog_block = ("\\n".join(f"- {prompt}" for prompt in cached_sfx)
                         if cached_sfx else "(none available)")
    if not cached_sfx:
        action_catalog = []
    else:
        import sfx_library
        index = sfx_library.load_index()
        action_catalog = sorted({
            str(entry.get("prompt") or "").strip()
            for entry in (index.get("entries") or {}).values()
            if entry.get("kind") == "sfx"
            and entry.get("source") == "torrent"
            and entry.get("prompt")
            and sfx_library._approved_source_paths(entry)
        }, key=str.casefold)
    action_catalog_block = ", ".join(action_catalog) if action_catalog else "(none available)"

    system = (
        "You are the sound designer for a dark horror narration channel. "
        "You receive one story split into numbered narration paragraphs. "
        "You reply with strict JSON only - no commentary, no markdown."
    )
    user = f"""Story {story} title: {title or '(untitled)'}

Design the soundscape for this story.

1) "ambience": 0-{MAX_AMBIENCE_PER_STORY} CONTEXT-ADAPTIVE continuous beds; zero is valid. Read sequentially and select for the active scene/event, not a fixed bed per story or location label alone. Quiet room tone fits clearly established indoor scenes. For an active outdoor event, a subtle environmental bed may be inferred from the specific action/context (outdoor sale, investigators arriving at a driveway, walking in a forest); do not infer outdoors/suburb from someone's occupation or a bare place name. Do not invent weather, sirens, appliances, birds, or other distinct sources not described. Avoid traffic/wind/leaves beds for indoor scenes unless the narration says they are audible from inside. Choose exact curated prompts only; every selection needs an exact quote, event-focused context, and reason. Add/change at meaningful event/context boundaries; zero is valid where no bed fits. For rain, state interior/exterior only when explicit in the text. Never infer sound from visuals.
2) "sfx": 0-{MAX_SFX_PER_STORY} discrete one-shot events that happen once at a specific spoken moment. For EVERY cue choose "anchor": the exact spoken word or phrase (1-6 words) from that paragraph where it happens. Place it on ASR word timestamps; never estimate offsets. Choose ONLY an exact prompt from the cached one-shot catalog below; if none fits, omit the cue. Never invent prompts or request generated audio. Do not emit one-shots for continuous/steady environmental beds.
2b) STORY-DRIVEN ACTION FOLEY: narration constantly describes physical actions that deserve a sound even though the author never bracketed them. Give each DISTINCT narrated action its own one-shot anchored to the exact action word, and use ONLY a canonical prompt present in the APPROVED ACTION FOLEY CATALOG below; if no relevant approved source prompt exists, omit that action cue. Do not use any canonical name that is not listed in that catalog. Rules: only NARRATION (never inside quotation marks - characters are not foley), skip negated actions ("I didn't open the door"), at most four such cues per paragraph, and skip an action the candidate spans already cover. Do not duplicate an action the bracketed candidates already carry.
APPROVED ACTION FOLEY CATALOG (use exact prompts only): {action_catalog_block}
CACHED AMBIENT LOOP PROMPTS (choose exact text when one matches; these already exist on disk):
{ambience_catalog_block}
CACHED ONE-SHOT SFX PROMPTS (choose exact text only):
{sfx_catalog_block}
3) "meta": classify each candidate id. "kind" is "keep" when the narrator should still read it aloud (emphasis, a vocalisation, a header) or "sound" when it is a sound direction that must NOT be read. For "sound", choose an exact prompt from the cached one-shot catalog above; if none fits, return "keep".
4) "dialogue": return an empty array in this call. Quote-location decisions run in a separate bounded pass that sees each exact quote occurrence plus the full, unabridged numbered paragraph and full story context; do not emit dialogue rows here.

Rules:
- Paragraph numbers must exist in the story below (1..{len(paragraphs)}).
- Sound prompts: plain lowercase description of the sound itself, 3-12 words, no character names, no leading "sound of".
- Ambience beds should not overlap each other.
- Prefer SPECIFIC named sounds over generic ones: "three knocks on a wooden door" beats "knock"; "fingernails tapping on glass" beats "tapping".

NARRATION PARAGRAPHS:
{numbered}

{cand_block}

Return with STRICT JSON on a SINGLE LINE (minified - no indentation, no
newlines, no markdown fence), in exactly this shape:
{{"ambience":[{{"start_para":1,"end_para":5,"prompt":"exact cached prompt","story_evidence":"exact words from this span","story_context":"what is happening during this span","selection_reason":"why this continuous sound fits"}}],"sfx":[{{"para":7,"anchor":"exact spoken words","prompt":"..."}}],"meta":[{{"id":1,"kind":"keep"}}],"dialogue":[]}}"""
    raw = None
    last_exc: Exception | None = None
    from drs_system_prompts import build_prompt, messages_for_llm
    # Joe 2026-10-13: Gemma 4 on LM Studio is loaded with a 12,544-token context
    # window. A 130-paragraph story prompt (~22K tokens) makes LM Studio reject
    # the request with HTTP 400 (n_keep >= n_ctx) before the model runs. To make
    # the planner work regardless of n_ctx, split the story into token-bounded
    # windows, run one chunked LLM pass per window, and merge the per-window
    # ambience/sfx/meta results. Each window repeats the shared system prompt
    # and keeps the first 4 + last 2 paragraphs for cross-paragraph context.
    LLM_CHUNK_TOKEN_BUDGET = 8000  # tokens; leaves headroom under 12,544 for Gemma
    window_size = max(8, _token_budget_paragraphs(paragraphs, LLM_CHUNK_TOKEN_BUDGET))
    messages = messages_for_llm(build_prompt(
        "sound_design", user, extra_system=system))
    for attempt in range(1, LLM_ATTEMPTS + 1):
        try:
            if window_size >= len(paragraphs):
                # Single-shot path: stories that fit in one window (no regression).
                completion = llm_text(messages, max_tokens=10000, temperature=0.2,
                                      timeout=LLM_TIMEOUT)
                raw = _parse_json_tolerant(completion)
                break
            raw = _llm_story_plan_chunked(paragraphs, story, title, candidates,
                                          cached_ambience, cached_sfx,
                                          window_size, system)
            break
        except json.JSONDecodeError as exc:
            # Gemma 4 occasionally emits a missing quote/comma at q1_0; show a
            # slice of the offending output so the pattern is diagnosable.
            print(f"[sound] JSON parse failed ({exc}); head of reply: "
                  f"{str(completion)[:240]!r}", flush=True)
            last_exc = exc
            if attempt >= LLM_ATTEMPTS:
                raise
            delay = LLM_RETRY_DELAYS[min(attempt - 1, len(LLM_RETRY_DELAYS) - 1)]
            print(f"[sound] LLM attempt {attempt}/{LLM_ATTEMPTS} failed ({exc}); "
                  f"retrying in {delay}s", flush=True)
            _time.sleep(delay)
        except Exception as exc:  # noqa: BLE001 - classified below
            last_exc = exc
            if attempt >= LLM_ATTEMPTS or not _is_transient(exc):
                raise
            delay = LLM_RETRY_DELAYS[min(attempt - 1, len(LLM_RETRY_DELAYS) - 1)]
            print(f"[sound] LLM attempt {attempt}/{LLM_ATTEMPTS} failed ({exc}); "
                  f"retrying in {delay}s", flush=True)
            _time.sleep(delay)
    if raw is None:
        raise last_exc or RuntimeError("planner LLM unavailable")
    if not isinstance(raw, dict):
        raise ValueError(f"planner returned {type(raw).__name__}, expected object")
    return raw


def _parse_json_tolerant(completion: str) -> dict:
    """Parse the model's reply, repairing the small JSON defects a q1_0 quant
    actually makes: code fences, prose around the object, trailing commas,
    missing commas between elements, and friends (json_repair)."""
    raw = str(completion or "").strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    attempts = [raw]
    attempts.append(re.sub(r",\s*([}\]])", r"\1", raw))
    i, j = raw.find("{"), raw.rfind("}")
    if i >= 0 and j > i:
        block = raw[i:j + 1]
        attempts.append(block)
        attempts.append(re.sub(r",\s*([}\]])", r"\1", block))
    last_err: Exception | None = None
    for candidate in attempts:
        try:
            data = json.loads(candidate)
            if isinstance(data, dict):
                return data
        except json.JSONDecodeError as exc:
            last_err = exc
    # Last resort: json_repair reconstructs missing commas/quotes and truncation.
    try:
        from json_repair import repair_json  # type: ignore
        repaired = repair_json(raw, return_objects=True)
        if isinstance(repaired, dict) and repaired:
            return repaired
    except Exception as exc:  # noqa: BLE001
        last_err = exc if last_err is None else last_err
    raise json.JSONDecodeError(
        f"unparseable planner JSON ({last_err})", raw[:400], 0)


def _is_transient(exc: Exception) -> bool:
    """Worth another attempt: server mid-boot / connection trouble / bad JSON.

    A 27B model answers 503 "Loading model" for minutes on this box while it
    streams off disk, and the shared runtime attaches without waiting for
    readiness - so the planner waits it out instead of falling back.
    """
    import urllib.error

    if isinstance(exc, urllib.error.HTTPError):
        try:
            body = exc.read().decode("utf-8", "replace")
        except Exception:
            body = ""
        if exc.code in (500, 502, 503, 504):
            return True
        # Joe 2026-10-13: a 400 from "n_keep >= n_ctx" (Gemma 27B on LM Studio
        # rejecting a too-large context window) is recoverable - the caller
        # should retry with a smaller paragraph window, not fall back to the
        # deterministic plan. Treat 400 as transient ONLY when the body
        # mentions context/n_keep/n_ctx; a genuine 400 (bad JSON, bad request)
        # stays non-transient so it still propagates.
        if exc.code == 400 and any(
            word in body.lower()
            for word in ("n_keep", "n_ctx", "context window", "too long", "context",
                         "input too", "maximum context")
        ):
            return True
        return "loading model" in body.lower() or "unavailable" in body.lower()
    if isinstance(exc, urllib.error.URLError):
        reason = getattr(exc, "reason", None)
        reason_text = str(reason or exc).casefold()
        # A refused connection means the server process is gone, not that its
        # model is still streaming. Drop straight to the deterministic plan;
        # repeated 15/30/45/60/90/120s sleeps cannot restore the listener.
        if (isinstance(reason, ConnectionRefusedError)
                or "10061" in reason_text or "connection refused" in reason_text
                or "actively refused" in reason_text):
            return False
        return True
    if isinstance(exc, (TimeoutError, ConnectionError, OSError)):
        return True
    if isinstance(exc, json.JSONDecodeError):
        # One more sample can yield valid JSON at temperature 0.2.
        return True
    return False


def _action_source_is_relevant(resolved: dict | None) -> bool:
    """Require an approved asset and strong evidence for non-exact CLAP matches."""
    if not resolved:
        return False
    source = str(resolved.get("source") or "")
    if source != "torrent":
        return False
    path = Path(str(resolved.get("path") or ""))
    try:
        import sfx_library
        if not path.is_file() or not sfx_library.is_approved_source_path(path):
            return False
    except Exception:  # noqa: BLE001
        return False
    match = resolved.get("clap_match") or {}
    if not match:
        return True  # exact approved catalog hit
    try:
        score = float(match.get("score", 0.0))
        overlap = float(match.get("semantic_overlap", 0.0))
    except (TypeError, ValueError):
        return False
    return source == "torrent" and (overlap >= 0.25 or score >= 0.65)


def detect_story_actions(paragraphs: list[str]) -> list[dict]:
    """Detect authored foley rules and retain only well-matched approved sources."""
    try:
        import story_action_sfx
        actions = story_action_sfx.detect_actions(paragraphs)
    except Exception as exc:  # noqa: BLE001
        print(f"[sound] action-SFX detection skipped: {exc}", flush=True)
        actions = []

    # The core action table intentionally stays conservative. Augment it with
    # the broad story lexicon so weather, objects, creatures, and other narrated
    # events also resolve to clean canonical prompts (e.g. "storm" -> thunder).
    try:
        import sfx_concepts
        def _normal_prompt(value: str) -> str:
            return re.sub(r"[^a-z0-9]+", "", value.casefold())

        seen = {(int(a.get("para") or 0), _normal_prompt(str(a.get("prompt") or "")))
                for a in actions}
        cap = getattr(story_action_sfx, "MAX_ACTION_SFX_PER_STORY", 16)
        continuous_beds = {
            "rain", "wind", "hail", "forest ambience", "ocean waves", "stream water",
            "crowd murmur", "school ambience", "bar ambience", "church ambience",
            "office ambience", "factory", "farm", "train station", "airport",
            "casino", "supermarket", "camping", "pool swim", "gym", "construction",
        }
        surface_step_concepts = {
            "footsteps on gravel", "footsteps on leaves", "snow footsteps", "mud squelch",
        }
        surface_step_paras: set[int] = set()
        for para_num, paragraph in enumerate(paragraphs, 1):
            if len(actions) >= cap:
                break
            for name, matched in sfx_concepts.concepts_in(paragraph):
                if len(actions) >= cap:
                    break
                if name in continuous_beds:
                    continue  # ambience planner selects these as continuous beds
                if name == "footsteps" and para_num in surface_step_paras:
                    continue  # prefer surface-specific footsteps over a duplicate generic take
                if name in surface_step_concepts:
                    surface_step_paras.add(para_num)
                    # The surface-specific take replaces generic walking foley in
                    # this paragraph; running footsteps remain a separate action.
                    actions[:] = [a for a in actions if not (
                        int(a.get("para") or 0) == para_num and
                        str(a.get("prompt") or "").casefold() == "footsteps")]
                    seen.discard((para_num, "footsteps"))
                prompt = sfx_concepts.pipeline_prompt(name)
                identity = _normal_prompt(prompt)
                if (para_num, identity) in seen:
                    continue
                match = re.search(re.escape(matched), paragraph, re.I)
                if not match:
                    continue
                anchor = match.group(0)
                norm_anchor = _normal_prompt(anchor)
                if any(int(a.get("para") or 0) == para_num and
                       (norm_anchor in _normal_prompt(str(a.get("anchor") or "")) or
                        _normal_prompt(str(a.get("anchor") or "")) in norm_anchor)
                       for a in actions):
                    continue
                actions.append({
                    "para": para_num,
                    "anchor": anchor,
                    "prompt": prompt,
                    "rule": f"concept:{name}",
                    "source": "story_lexicon",
                    "seconds": 3.0 if name == "thunder" else 1.5,
                    "repeat_s": 0.0,
                })
                seen.add((para_num, identity))
    except Exception as exc:  # noqa: BLE001 - never break sound planning
        print(f"[sound] expanded concept lexicon skipped: {exc}", flush=True)

    # Do not emit a narrated action that cannot be served by an approved source
    # WAV. The sound planner is source-only; CLAP may select a close verified
    # source, but a weak semantic guess is omitted rather than forced into mix.
    supported = []
    try:
        import sfx_mix
        import sfx_library
        for action in actions:
            seconds = float(action.get("seconds") or DEFAULT_SFX_SECONDS)
            prompt = str(action.get("prompt") or "")
            resolved = sfx_library.find(prompt, "sfx", seconds)
            if not resolved:
                resolved = sfx_mix._resolve_sound(
                    prompt, "sfx", seconds,
                    seed_text=f"action:{action.get('para')}:{action.get('anchor')}")
            if not _action_source_is_relevant(resolved):
                match = (resolved or {}).get("clap_match") or {}
                score = float(match.get("score", 0.0) or 0.0)
                overlap = float(match.get("semantic_overlap", 0.0) or 0.0)
                print(f"[sound] omit action cue without a relevant approved source "
                      f"({score:.3f}, overlap {overlap:.3f}): "
                      f"{action.get('prompt')!r} at p{action.get('para')}", flush=True)
                continue
            match = resolved.get("clap_match") or {}
            action["approved_source"] = resolved.get("path")
            action["source_match"] = match
            supported.append(action)
    except Exception as exc:  # noqa: BLE001
        print(f"[sound] action source validation failed closed: {exc}", flush=True)
        return []
    supported.sort(key=lambda a: (int(a.get("para") or 0), str(a.get("anchor") or "")))
    return supported


def _canonicalise(prompt: str):
    """Fold a free-text sound prompt onto the canonical SFX set (or None)."""
    try:
        import story_action_sfx
        result = story_action_sfx.canonicalise(prompt)
        if not result:
            return None
        import sfx_library
        if not sfx_library.find(result[0], "sfx", result[1]):
            return None
        return result
    except Exception:  # noqa: BLE001 - never break planning over a lookup
        return None


def _approved_sfx_prompt(prompt: str, seconds: float = DEFAULT_SFX_SECONDS) -> bool:
    try:
        import sfx_library
        return bool(sfx_library.find(prompt, "sfx", seconds))
    except Exception:  # noqa: BLE001
        return False


def _merge_action_sfx(sfx: list[dict], paragraphs: list[str]) -> list[dict]:
    """Add detected story-action cues the plan did not already cover.

    Guarantees narration-driven foley regardless of what the model returned.
    A paragraph already carrying a cue for the SAME action keeps the model's
    choice, but a paragraph narrating several separate actions now gets all of
    them - the old "one cue per paragraph" ceiling was silently dropping hits
    the narration clearly called for (a chair scrape and a phone ring went
    missing from a two-paragraph test while the door and footsteps landed).
    `story_action_sfx` enforces its own per-paragraph and per-story ceilings.
    """
    actions = detect_story_actions(paragraphs)
    if not actions:
        return sfx
    seen_keys = {(int(cue.get("para") or 0),
                  re.sub(r"[^a-z0-9]+", "", str(cue.get("anchor") or "").casefold()))
                 for cue in sfx}
    covered_rules = {(int(cue.get("para") or 0), str(cue.get("rule") or ""))
                     for cue in sfx}
    # Overlapping anchors in the same paragraph are the same beat: "opened the
    # door" from the model and "opened" from a rule must not both fire.
    existing_anchors: dict[int, list[str]] = {}
    for cue in sfx:
        norm = re.sub(r"[^a-z0-9]+", "", str(cue.get("anchor") or "").casefold())
        if norm:
            existing_anchors.setdefault(int(cue.get("para") or 0), []).append(norm)
    added = 0
    for action in actions:
        if added >= MAX_ACTION_SFX_PER_STORY or len(sfx) >= MAX_SFX_PER_STORY + MAX_ACTION_SFX_PER_STORY:
            break
        key = (action["para"], re.sub(r"[^a-z0-9]+", "", action["anchor"].casefold()))
        if key in seen_keys:
            continue
        if any(key[1] in other or other in key[1]
               for other in existing_anchors.get(action["para"], [])):
            continue
        # Same action already planned by the model for this paragraph -> keep it.
        if (action["para"], action["rule"]) in covered_rules:
            continue
        seen_keys.add(key)
        covered_rules.add((action["para"], action["rule"]))
        existing_anchors.setdefault(action["para"], []).append(key[1])
        sfx.append({"para": action["para"], "anchor": action["anchor"],
                    "prompt": action["prompt"], "level_db": SFX_DB_DEFAULT,
                    "final_layer_db": -9, "normalization_peak_dbfs": 0,
                    "seconds": action.get("seconds", DEFAULT_SFX_SECONDS),
                    "repeat_s": action.get("repeat_s", 0.0),
                    "source": "action", "rule": action["rule"]})
        added += 1
    if added:
        sfx.sort(key=lambda c: (int(c.get("para") or 0), str(c.get("anchor") or "")))
        print(f"[sound] action SFX merged: {added} narration-driven cue(s)", flush=True)
    return sfx


def _deterministic_story_plan(paragraphs: list[str], candidates: list[dict]) -> dict:
    """Fallback non-LLM cues. Ambience is deliberately empty unless the LLM
    validates story-specific contextual evidence; a global keyword scan cannot
    place or time an adaptive bed safely."""
    beds = []
    meta = [{"id": i, "kind": c.get("decision") or "keep",
             "prompt": c.get("prompt")} for i, c in enumerate(candidates, 1)]
    actions = detect_story_actions(paragraphs)
    sfx = [{"para": a["para"], "anchor": a["anchor"], "prompt": a["prompt"],
            "level_db": SFX_DB_DEFAULT, "final_layer_db": -9,
            "normalization_peak_dbfs": 0, "source": "action", "rule": a["rule"],
            "seconds": a.get("seconds", DEFAULT_SFX_SECONDS),
            "repeat_s": a.get("repeat_s", 0.0)} for a in actions]
    dialogue = []
    for para_num, occurrences in enumerate(_dialogue_occurrences(paragraphs), 1):
        for quote_index, exact_quote in occurrences:
            dialogue.append({"para": para_num, "quote_index": quote_index,
                             "quote": exact_quote, "location": "NO LOCATION DATA",
                             "preset": DEFAULT_PRESET, "intensity": DEFAULT_INTENSITY})
    return {"ambience": beds, "sfx": sfx, "meta": meta, "dialogue": dialogue}


_SPEECH_ATTRIBUTION_VERBS = (
    "said|says|asked|asks|replied|replies|answered|answers|whispered|whispers|"
    "muttered|mutters|shouted|shouts|yelled|yells|called|calls|murmured|murmurs|"
    "remarked|remarks|added|adds|continued|continues|warned|warns|exclaimed|exclaims"
)


def _speaker_is_explicitly_attributed(speaker: str, paragraph: str, quote: str) -> bool:
    """Accept a named speaker only when the same paragraph explicitly attributes this quote.

    A character merely being mentioned nearby is not speaker evidence. Pronouns
    are deliberately not stable identity keys, so they cannot carry scene state.
    """
    name = str(speaker or "").strip()
    if not name or name.casefold() in {"unknown", "narrator", "he", "she", "they", "i"}:
        return False
    text = str(paragraph or "")
    q = str(quote or "")
    pos = text.casefold().find(q.casefold())
    if pos < 0:
        return False
    before = text[max(0, pos - 180):pos]
    after = text[pos + len(q):pos + len(q) + 180]
    after = after.lstrip(" ,;:—–-”’“‘" + chr(34) + chr(39))
    escaped = re.escape(name)
    verb = rf"(?:{_SPEECH_ATTRIBUTION_VERBS})"
    return bool(
        re.search(rf"\b{escaped}\b[^.!?]{{0,80}}\b{verb}\b[^.!?]{{0,100}}$", before, re.I)
        or re.search(rf"^\s*[,—–-]?\s*{escaped}\b\s+{verb}\b", after, re.I)
        or re.search(rf"\b{escaped}\s*:\s*$", before, re.I)
    )


def _ambience_prompt_supported(prompt: str, span_text: str) -> bool:
    """Keep an LLM's acoustic choices grounded in the narrated scene/event."""
    p = str(prompt or "").casefold()
    t = str(span_text or "").casefold()
    def has(pattern: str) -> bool:
        return bool(re.search(pattern, t, re.I))
    indoor = has(r"\b(?:inside|indoors|interior|room|house|home|apartment|kitchen|garage|bedroom|bathroom|basement|office|hallway|living room|dining room)\b")
    outdoor = has(r"\b(?:outside|outdoors|driveway|yard|street|road|field|forest|woods|porch|lawn|park|parking lot|gravel)\b")
    activity = has(r"\b(?:arriv(?:e|ed)|step(?:ped)? out|walk(?:ed|ing)|stand(?:ing)?|stood|sale|sell(?:ing)?|investigat(?:or|ors|ing)|meet(?:ing)?|wait(?:ing|ed)?|drive(?:n|ing)?|park(?:ed|ing)?|leave|left|carry(?:ing)?|people|visitors)\b")
    if "quiet room tone" in p:
        return indoor
    if not (indoor or outdoor):
        return False
    if re.search(r"\b(?:rain|rainfall|downpour|thunderstorm|hail)\b", p):
        return has(r"\b(?:rain|rainfall|raining|downpour|storm|thunder|hail)\b")
    if re.search(r"\b(?:forest|woods|ocean|waves?|seashore|beach|sailboat|boat deck|hospital|church|school|farm|gym|train station)\b", p):
        setting = re.search(r"\b(?:forest|woods|ocean|wave|sea|beach|boat|hospital|clinic|ward|church|school|classroom|farm|barn|gym|workout|train|station|rail)\b", p)
        if setting and not has(setting.group(0)):
            return False
    external_features = []
    if re.search(r"\btraffic\b", p) and not has(r"\b(?:traffic|cars? passing|vehicles?|engine|road noise)\b"):
        external_features.append("traffic")
    if re.search(r"\bwind\b", p) and not has(r"\b(?:wind|breeze|gust|draft|air blowing)\b"):
        external_features.append("wind")
    if re.search(r"\b(?:leaves?|trees?|foliage|branches)\b", p) and not has(r"\b(?:leaves?|trees?|foliage|branches|rustling leaves)\b"):
        external_features.append("foliage")
    if re.search(r"\b(?:birds?|owls?|crows?|chirping|bird calls?)\b", p) and not has(r"\b(?:birds?|owl|crow|chirp|bird call)\b"):
        external_features.append("wildlife")
    # Infer soft outdoor texture only from an actual outdoor action/scene,
    # never from occupation, mood, or a bare house reference.
    if external_features and not (outdoor and activity):
        return False
    # Indoor-only scenes do not inherit external traffic/wind beds.
    if indoor and not outdoor and external_features:
        return False
    if re.search(r"\b(?:liquor store|bottles|iv drip|monitor beep|church bells?)\b", p):
        if not has(r"\b(?:liquor store|store|bottle|iv|monitor|church|bell)\b"):
            return False
    return True


def _validate_story_plan(raw: dict, paragraphs: list[str], candidates: list[dict]) -> dict:
    """Clamp the model's reply into the plan contract. Never raises."""
    n = len(paragraphs)
    try:
        import sfx_library
        available_beds = set(sfx_library.available_ambience_catalog())
    except Exception:
        available_beds = set()
    ambience, sfx, dialogue, meta = [], [], [], []
    seen_para = set()
    for bed in (raw.get("ambience") or [])[:MAX_AMBIENCE_PER_STORY * 2]:
        if not isinstance(bed, dict):
            continue
        try:
            a = int(bed.get("start_para")); b = int(bed.get("end_para"))
        except (TypeError, ValueError):
            continue
        prompt = _clean_prompt(bed.get("prompt"))
        if (not prompt or prompt not in available_beds
                or not (1 <= a <= n and 1 <= b <= n)):
            continue
        a, b = min(a, b), max(a, b)
        if b - a + 1 > MAX_AMBIENCE_SPAN_PARAGRAPHS:
            continue
        location = str(bed.get("location") or "unknown").strip().lower()
        weather = str(bed.get("weather") or "none/unknown").strip().lower()
        evidence = str(bed.get("story_evidence") or "").strip()
        story_context = re.sub(r"\s+", " ", str(bed.get("story_context") or "")).strip()
        selection_reason = re.sub(r"\s+", " ", str(bed.get("selection_reason") or "")).strip()
        span_text = "\n".join(str(p) for p in paragraphs[a-1:b]).casefold()
        # Require exact in-span evidence and an explicit contextual rationale.
        # Without both, omit the bed instead of guessing from a location/keyword.
        if (not evidence or evidence.casefold() not in span_text
                or not story_context or not selection_reason
                or len(story_context.split()) > 40
                or len(selection_reason.split()) > 50
                or not _ambience_prompt_supported(prompt, span_text)):
            continue
        if weather == "rain" and re.search(r"\b(?:no|not|never|without)\s+(?:any\s+)?rain\b", evidence, re.I):
            continue
        ambience.append({"start_para": a, "end_para": b, "prompt": prompt,
                         "location": location, "weather": weather,
                         "story_evidence": evidence,
                         "story_context": story_context,
                         "selection_reason": selection_reason,
                         "level_db": AMBIENCE_DB_DEFAULT,
                         "final_layer_db": -11,
                         "duck_db_under_voice": -12,
                         "dialoguefx_boost_db": 2,
                         "dialoguefx_ramp_seconds": 0.08,
                         "normalization_peak_dbfs": 0,
                         "source": "llm"})
        if len(ambience) >= MAX_AMBIENCE_PER_STORY:
            break
    # Merge only the same continuous context. Different sounds never overlap:
    # truncate the previous span at the boundary where the next story state starts.
    merged: list[dict] = []
    for bed in sorted(ambience, key=lambda x: (x["start_para"], x["end_para"])):
        if not merged:
            merged.append(bed)
            continue
        prev = merged[-1]
        if (bed["start_para"] <= prev["end_para"]
                and bed["prompt"] == prev["prompt"]
                and bed["story_context"].casefold() == prev["story_context"].casefold()):
            prev["end_para"] = max(prev["end_para"], bed["end_para"])
            continue
        if bed["start_para"] <= prev["end_para"]:
            prev["end_para"] = bed["start_para"] - 1
            if prev["end_para"] < prev["start_para"]:
                merged.pop()
        merged.append(bed)
    ambience = merged

    for cue in (raw.get("sfx") or [])[:MAX_SFX_PER_STORY * 2]:
        if not isinstance(cue, dict):
            continue
        try:
            para = int(cue.get("para"))
        except (TypeError, ValueError):
            continue
        prompt = _clean_prompt(cue.get("prompt"))
        if not prompt or not (1 <= para <= n):
            continue
        anchor = str(cue.get("anchor") or "").strip()
        norm_anchor = re.sub(r"[^a-z0-9]+", "", anchor.casefold())
        norm_para = re.sub(r"[^a-z0-9]+", "", paragraphs[para - 1].casefold())
        if not anchor or len(re.findall(r"[A-Za-z0-9]+", anchor)) > 6 or norm_anchor not in norm_para:
            continue
        key = (para, norm_anchor)
        if key in seen_para:
            continue
        seen_para.add(key)
        # Fold the model's wording onto the canonical set so the library keeps
        # one clean sound per concept (a near-duplicate wording would otherwise
        # generate a second, slightly different file for the same sound).
        canon = _canonicalise(prompt)
        if canon:
            canon_prompt, canon_seconds, canon_repeat, canon_rule = canon
            sfx.append({"para": para, "anchor": anchor, "prompt": canon_prompt,
                        "level_db": SFX_DB_DEFAULT, "final_layer_db": -9,
                        "normalization_peak_dbfs": 0, "source": "llm",
                        "seconds": canon_seconds, "repeat_s": canon_repeat,
                        "rule": canon_rule})
        elif _approved_sfx_prompt(prompt):
            sfx.append({"para": para, "anchor": anchor, "prompt": prompt,
                        "level_db": SFX_DB_DEFAULT, "final_layer_db": -9,
                        "normalization_peak_dbfs": 0, "source": "llm"})
        if len(sfx) >= MAX_SFX_PER_STORY:
            break

    quoted_by_para = {para_num: {int(index): quote for index, quote in occurrences}
                      for para_num, occurrences in enumerate(
                          _dialogue_occurrences(paragraphs), 1)}
    seen_quote_indices = set()
    for d in (raw.get("dialogue") or [])[:MAX_DIALOGUE_QUOTES_PER_STORY]:
        if not isinstance(d, dict):
            continue
        try:
            para = int(d.get("para"))
        except (TypeError, ValueError):
            continue
        preset_raw = str(d.get("preset") or "").strip()
        location_raw = str(d.get("location") or "").strip()
        preset_marker = preset_raw.casefold() == "no location data"
        location_marker = ("location" not in d
                           or location_raw.casefold() == "no location data")
        no_location_data = preset_marker or location_marker
        preset = preset_raw.lower()
        location_candidate = location_raw.lower() if location_raw.lower() in PRESETS else None
        special_source_preset = preset in {"mirror", "dread", "radio"}
        if preset not in PRESETS and not preset_marker:
            preset = location_candidate or ""
        if location_candidate is None and not location_marker and not special_source_preset:
            location_candidate = preset if preset in PRESETS else None
        if (preset not in PRESETS and not preset_marker and not location_candidate) or not (1 <= para <= n):
            continue
        if no_location_data and not special_source_preset:
            if location_candidate:
                preset = location_candidate
                no_location_data = False
            else:
                preset = ""
        quote = str(d.get("quote") or "").strip()
        norm_quote = re.sub(r"[^a-z0-9]+", "", quote.casefold())
        actual_quotes = quoted_by_para.get(para, {})
        try:
            quote_index = int(d.get("quote_index", 0))
        except (TypeError, ValueError):
            quote_index = 0
        if quote_index < 1 or quote_index not in actual_quotes:
            quote_index = next((idx for idx, actual in actual_quotes.items()
                                if (para, idx) not in seen_quote_indices
                                and re.sub(r"[^a-z0-9]+", "", actual.casefold()) == norm_quote), 0)
        if not quote_index or not norm_quote:
            continue
        exact_quote = actual_quotes[quote_index]
        if norm_quote != re.sub(r"[^a-z0-9]+", "", exact_quote.casefold()):
            continue
        evidence = str(d.get("location_evidence") or "").strip()
        evidence_norm = re.sub(r"[^a-z0-9]+", " ", evidence.casefold()).strip()
        para_norm = re.sub(r"[^a-z0-9]+", " ", paragraphs[para - 1].casefold()).strip()
        evidence_valid = bool(evidence_norm and re.search(
            r"(?<![a-z0-9])" + re.escape(evidence_norm) + r"(?![a-z0-9])", para_norm))
        speaker = str(d.get("speaker") or "UNKNOWN").strip()
        if not _speaker_is_explicitly_attributed(
                speaker, paragraphs[para - 1], exact_quote):
            speaker = "UNKNOWN"
        if not evidence_valid:
            no_location_data = True
            location_candidate = None
            if not special_source_preset:
                preset = ""
        key = (para, quote_index)
        if key in seen_quote_indices:
            continue
        seen_quote_indices.add(key)
        try:
            intensity = max(0.2, min(1.0, float(d.get("intensity", DEFAULT_INTENSITY))))
        except (TypeError, ValueError):
            intensity = DEFAULT_INTENSITY
        dialogue.append({"para": para, "quote_index": quote_index,
                         "quote": exact_quote,
                         "preset": None if no_location_data and not special_source_preset else preset,
                         "location": location_candidate,
                         "location_evidence": evidence if evidence_valid else None,
                         "speaker": speaker,
                         "_no_location_data": no_location_data,
                         "_source_only_preset": special_source_preset,
                         "intensity": round(intensity, 2), "source": "llm"})
        if len(dialogue) >= MAX_DIALOGUE_QUOTES_PER_STORY:
            break

    dialogue.sort(key=lambda row: (int(row["para"]), int(row["quote_index"])))
    last_found_location = None
    last_location_by_speaker = {}
    for row in dialogue:
        no_location = row.pop("_no_location_data", False)
        source_only = row.pop("_source_only_preset", False)
        if no_location:
            if source_only:
                row["location_resolution"] = "source_effect_no_location"
            else:
                speaker = str(row.get("speaker") or "UNKNOWN")
                carried = last_location_by_speaker.get(speaker) if speaker != "UNKNOWN" else None
                row["preset"] = carried or DEFAULT_PRESET
                row["location"] = carried
                row["location_resolution"] = ("same_speaker_location" if carried
                                              else "default_room_no_prior_location")
        else:
            found_location = row.get("location") or row["preset"]
            last_found_location = found_location
            speaker = str(row.get("speaker") or "UNKNOWN")
            if speaker != "UNKNOWN":
                last_location_by_speaker[speaker] = found_location
            row["location"] = found_location
            row["location_resolution"] = "location_evidence_in_paragraph"

    by_id = {i: c for i, c in enumerate(candidates, 1)}
    seen_ids = set()
    for m in (raw.get("meta") or []):
        if not isinstance(m, dict):
            continue
        try:
            mid = int(m.get("id"))
        except (TypeError, ValueError):
            continue
        if mid in seen_ids or mid not in by_id:
            continue
        # Deterministic decisions are NOT the model's to overturn: a header
        # like "**Part 1- Home**" or an onomatopoeia span is settled before
        # the prompt is written, and the model never sees those ids.
        if by_id[mid].get("decision"):
            continue
        seen_ids.add(mid)
        kind = str(m.get("kind") or "keep").strip().lower()
        kind = "sound" if kind == "sound" else "keep"
        prompt = _clean_prompt(m.get("prompt")) if kind == "sound" else None
        source = "llm"
        if kind == "sound" and _force_keep_textual_asterisk(by_id[mid], prompt):
            kind, prompt = "keep", None
            source = "deterministic-emphasis-guard"
        if kind == "sound" and not prompt:
            # A sound with no prompt is unusable - keep the text instead of
            # removing it from the speech.
            kind, prompt, source = "keep", None, "invalid-sound-prompt"
        if kind == "sound" and prompt:
            canon = _canonicalise(prompt)
            if canon:
                prompt = canon[0]
            elif not _approved_sfx_prompt(prompt):
                kind, prompt, source = "keep", None, "source_only_asset_unavailable"
        meta.append({"id": mid, "kind": kind, "prompt": prompt, "source": source})
    # Any PENDING candidate the model skipped keeps its text (safe side);
    # deterministic ones are merged in _finalise_story instead.
    for mid, c in by_id.items():
        if mid not in seen_ids and not c.get("decision"):
            meta.append({"id": mid, "kind": "keep", "prompt": None,
                         "source": "unclassified"})
    sfx = _merge_action_sfx(sfx, paragraphs)
    return {"ambience": ambience, "sfx": sfx, "meta": meta, "dialogue": dialogue}


def _finalise_story(paragraphs: list[str], candidates: list[dict], plan: dict,
                    llm_ok: bool, llm_error: str = "", title: str = "") -> dict:
    """Attach the resolved meta records + derived meta sfx cues to a plan.

    Priority per candidate: a deterministic decision (settled before the LLM
    was involved) wins; otherwise the model's verdict; otherwise the text is
    kept (safe: a span is only ever removed when something affirmatively
    classified it as a sound).
    """
    by_id = {i: c for i, c in enumerate(candidates, 1)}
    verdict = {m["id"]: m for m in plan["meta"]}
    t_norm = re.sub(r"[^a-z0-9]+", "", (title or "").lower())
    meta_records = []
    meta_sfx = []
    for mid, c in by_id.items():
        m = verdict.get(mid)
        if c.get("decision"):
            kind, prompt, source = (c["decision"], c.get("prompt"),
                                    c.get("source") or "deterministic")
        elif m is not None:
            kind, prompt, source = m["kind"], m.get("prompt"), m.get("source") or "llm"
        else:
            kind, prompt, source = "keep", None, "unclassified"
        if kind == "sound" and prompt:
            canon = _canonicalise(prompt)
            if canon:
                prompt = canon[0]
            elif not _approved_sfx_prompt(prompt):
                kind, prompt, source = "keep", None, "source_only_asset_unavailable"
        # A span that repeats the story's own title (the transcript opens with
        # "**Title**") is narration, never a sound - pinned here because the
        # title is spoken today and removing it would silently change the read.
        if kind == "sound" and t_norm:
            inner_norm = re.sub(r"[^a-z0-9]+", "", str(c.get("inner") or "").lower())
            if inner_norm and len(inner_norm) > 6 and (
                    inner_norm in t_norm or t_norm in inner_norm):
                kind, prompt = "keep", None
                source = f"{source}+title"
        rec = {"raw": c["raw"], "inner": c["inner"], "kind": c["kind"],
               "decision": kind,
               "prompt": prompt,
               "paragraphs": c["paragraphs"],
               "beat_seconds": 1.4 if kind == "sound" else None,
               "source": source}
        meta_records.append(rec)
        if kind == "sound":
            para_num = int(c["paragraphs"][0])
            source_para = paragraphs[para_num - 1]
            start_char = source_para.find(str(c.get("raw") or ""))
            after = source_para[max(0, start_char) + len(str(c.get("raw") or "")):]
            following = re.findall(r"[A-Za-z0-9]+(?:'[A-Za-z0-9]+)?", after)
            before = re.findall(r"[A-Za-z0-9]+(?:'[A-Za-z0-9]+)?", source_para[:max(0, start_char)])
            removed_here = {str(other.get("raw") or "") for mid, other in by_id.items()
                            if para_num in other.get("paragraphs", []) and
                            ((verdict.get(mid) or {}).get("kind") == "sound"
                             or other.get("decision") == "sound")}
            spoken_para = source_para
            for raw_span in removed_here:
                if raw_span:
                    spoken_para = spoken_para.replace(raw_span, "")
            anchorless = not re.search(r"[A-Za-z0-9]", spoken_para)
            if anchorless:
                anchor = ""
            else:
                anchor = (following[0] if following else (before[-1] if before else ""))
            if not anchorless and not anchor:
                raise ValueError(f"cannot find spoken word anchor for meta sound {c['raw']!r}")
            canon = _canonicalise(prompt)
            if canon:
                prompt, canon_seconds, canon_repeat, canon_rule = canon
                meta_sfx.append({"para": para_num, "anchor": anchor,
                                 "anchor_mode": "paragraph_start" if anchorless else "word",
                                 "prompt": prompt,
                                 "level_db": SFX_DB_DEFAULT,
                                 "seconds": canon_seconds,
                                 "repeat_s": canon_repeat,
                                 "rule": canon_rule,
                                 "source": "meta"})
            else:
                meta_sfx.append({"para": para_num, "anchor": anchor,
                                 "anchor_mode": "paragraph_start" if anchorless else "word",
                                 "prompt": prompt,
                                 "level_db": SFX_DB_DEFAULT,
                                 "source": "meta"})
    # Meta sounds are authoritative for their paragraph: drop LLM sfx cues
    # that would double-fire the same moment.
    meta_paras = {cue["para"] for cue in meta_sfx}
    sfx = [cue for cue in plan["sfx"] if cue["para"] not in meta_paras]
    sfx.extend(meta_sfx)
    sfx.sort(key=lambda c: (c["para"], str(c.get("anchor") or "")))
    return {
        "paragraphs": len(paragraphs),
        "text_sha256_16": _sha16("\n\n".join(paragraphs)),
        "llm": {"ok": llm_ok, "error": llm_error[:300] if llm_error else ""},
        "ambience": plan["ambience"],
        "sfx": sfx,
        "meta_spans": meta_records,
        "dialogue_fx": plan["dialogue"],
    }


def _missing_dialogue_assignments(dialogue: list[dict], paragraphs: list[str]) -> list[dict]:
    """Report every quote occurrence without exactly one location decision."""
    assigned = {(int(d.get("para", 0)), int(d.get("quote_index", 0))): d
                for d in dialogue if isinstance(d, dict)}
    missing = []
    for para_num, occurrences in enumerate(_dialogue_occurrences(paragraphs), 1):
        for quote_index, quote in occurrences:
            row = assigned.get((para_num, quote_index))
            quote_key = re.sub(r"[^a-z0-9]+", "", quote.casefold())
            row_key = re.sub(r"[^a-z0-9]+", "", str(row.get("quote", "")).casefold()) if row else ""
            if not row or row_key != quote_key:
                missing.append({"para": para_num, "quote_index": quote_index, "quote": quote[:100]})
    return missing


QUOTE_FILL_BATCH_SIZE = 8


def _llm_complete_missing_quote_rows(story: int, title: str, paragraphs: list[str],
                                    missing: list[dict],
                                    batch_size: int = QUOTE_FILL_BATCH_SIZE) -> list[dict]:
    """Ask Gemma 4 for omitted quote locations in bounded output batches.

    Include each target quote's full, unabridged numbered paragraph (never a
    truncated excerpt), but avoid retransmitting unrelated story paragraphs in
    every 8-quote batch.
    """
    if not missing:
        return []
    try:
        from local_llm import text as llm_text
    except Exception as exc:  # noqa: BLE001
        print(f"[sound] quote-fill LLM unavailable: {exc}", flush=True)
        return []
    accepted = []
    for start in range(0, len(missing), batch_size):
        batch = missing[start:start + batch_size]
        # Include the immediately preceding paragraph for speaker/scene continuity,
        # never future paragraphs that can leak a later location into this decision.
        context_indices = sorted({nearby for row in batch
                                  for nearby in range(max(1, int(row["para"]) - 1),
                                                      int(row["para"]) + 1)})
        context = "\n".join(f"[{i}] {paragraphs[i - 1]}" for i in context_indices
                           if 1 <= i <= len(paragraphs))
        targets = "\n".join(
            f"id {i}: paragraph {int(row['para'])}, quote_index {int(row['quote_index'])}: {row['quote']}"
            for i, row in enumerate(batch, 1))
        system = ("You are assigning sound treatment to exact dialogue quotations in a horror story. "
                  "Return one strict JSON object only, no markdown or commentary.")
        user = f"""Story {story}: {title or '(untitled)'}

Read the full, unabridged numbered paragraph(s) included below. The target quote must be decided from its own paragraph. Adjacent context is only for identifying the same speaker and tracking a continuing scene; do not let unrelated nearby locations override the target paragraph. For every specific spatial assignment, return an exact location_evidence phrase copied verbatim from that quote's own paragraph. If you cannot provide an exact evidence phrase, return location and preset exactly as NO LOCATION DATA. Source-only mirror, dread, or radio is allowed only when the target paragraph/quote explicitly supports it, with location_evidence set to the exact supporting words.
Spatial presets are exactly: {', '.join(sorted(PRESETS))}.
For each id return preset, location, location_evidence, speaker (exact name/pronoun only when identified in the provided story text; otherwise UNKNOWN), and intensity from 0.2 to 1.0. Never rewrite quote text.

FULL TARGET PARAGRAPHS (unabridged):
{context}

ONLY THESE EXACT QUOTE OCCURRENCES NEED DECISIONS:
{targets}

Return minified JSON exactly shaped as:
{{"dialogue":[{{"id":1,"location":"NO LOCATION DATA","preset":"NO LOCATION DATA","location_evidence":"","speaker":"UNKNOWN","intensity":0.5}}]}}"""
        from drs_system_prompts import build_prompt, messages_for_llm
        messages = messages_for_llm(build_prompt(
            "dialogue_sound", user, extra_system=system))
        try:
            raw = llm_text(messages,
                           max_tokens=6000, temperature=0.1, timeout=LLM_TIMEOUT)
            data = _parse_json_tolerant(raw)
        except Exception as exc:  # noqa: BLE001
            print(f"[sound] quote-fill batch {start // batch_size + 1} failed: {exc}", flush=True)
            continue
        by_id = {}
        for row in (data.get("dialogue") or []):
            if not isinstance(row, dict):
                continue
            try:
                key = int(row.get("id"))
            except (TypeError, ValueError):
                continue
            by_id[key] = row
        before_accepted = len(accepted)
        for quote_id, source in enumerate(batch, 1):
            row = by_id.get(quote_id)
            if row is None:
                continue
            location = str(row.get("location") or "NO LOCATION DATA").strip()
            preset = str(row.get("preset") or "NO LOCATION DATA").strip().lower()
            loc_key = location.lower()
            special = preset in {"mirror", "dread", "radio"}
            if loc_key == "no location data":
                location = "NO LOCATION DATA"
                if preset not in PRESETS and not special:
                    preset = DEFAULT_PRESET
            elif loc_key not in PRESETS or (preset not in PRESETS and not special):
                continue
            try:
                intensity = max(0.2, min(1.0, float(row.get("intensity", DEFAULT_INTENSITY))))
            except (TypeError, ValueError):
                intensity = DEFAULT_INTENSITY
            evidence = str(row.get("location_evidence") or "").strip()
            speaker = str(row.get("speaker") or "UNKNOWN").strip()
            accepted.append({"para": int(source["para"]),
                             "quote_index": int(source["quote_index"]),
                             "quote": str(source["quote"]),
                             "location": location, "preset": preset,
                             "location_evidence": evidence,
                             "speaker": speaker,
                             "intensity": round(intensity, 2), "source": "llm_quote_fill"})
        print(f"[sound] quote-fill batch {start // batch_size + 1}: "
              f"accepted {len(accepted) - before_accepted}/{len(batch)} validated ids",
              flush=True)
    return accepted


def _complete_missing_quote_coverage(validated: dict, paragraphs: list[str],
                                     candidates: list[dict], story: int = 0,
                                     title: str = "", llm_fill: bool = False,
                                     force_all_quotes: bool = False) -> list[dict]:
    """Fill omitted quotes via bounded LLM passes, then explicit no-location defaults.

    Keep correct LLM location decisions. Any deterministic final fallback never
    infers a room from story context; it uses the previous-location/default-room rule.
    """
    missing = (_missing_dialogue_assignments([], paragraphs) if force_all_quotes
               else _missing_dialogue_assignments(validated["dialogue"], paragraphs))
    if not missing:
        return []
    if llm_fill:
        filled = _llm_complete_missing_quote_rows(story, title, paragraphs, missing)
        retry_rows = []
        if filled:
            source_plan = {**validated, "dialogue": [*validated["dialogue"], *filled]}
            validated.update(_validate_story_plan(source_plan, paragraphs, candidates))
        missing = _missing_dialogue_assignments(validated["dialogue"], paragraphs)
        if missing:
            print(f"[sound] quote-fill retry: {len(missing)} unresolved quote(s), one quote per call",
                  flush=True)
            retry_rows = _llm_complete_missing_quote_rows(
                story, title, paragraphs, missing, batch_size=1)
            if retry_rows:
                source_plan = {**validated, "dialogue": [*validated["dialogue"], *retry_rows]}
                validated.update(_validate_story_plan(source_plan, paragraphs, candidates))
            missing = _missing_dialogue_assignments(validated["dialogue"], paragraphs)
        print(f"[sound] quote-fill: {len(filled) + len(retry_rows)} LLM location decisions; "
              f"{len(missing)} still missing", flush=True)
        if not missing:
            return []
    deterministic = _validate_story_plan(
        _deterministic_story_plan(paragraphs, candidates), paragraphs, candidates)
    exact = {(int(row["para"]), int(row["quote_index"])): row
             for row in deterministic["dialogue"]}
    missing_keys = {(int(row["para"]), int(row["quote_index"])) for row in missing}
    validated["dialogue"] = [row for row in validated["dialogue"]
                             if (int(row.get("para", 0)), int(row.get("quote_index", 0)))
                             not in missing_keys]
    fallbacks = []
    for key in sorted(missing_keys):
        row = exact.get(key)
        if row is None:
            continue
        row = dict(row)
        row["source"] = "deterministic_missing_quote_fallback"
        validated["dialogue"].append(row)
        fallbacks.append({"para": key[0], "quote_index": key[1],
                          "quote": row["quote"], "policy": "no_location_data_default"})
    validated["dialogue"].sort(key=lambda row: (int(row["para"]), int(row["quote_index"])))
    remaining = _missing_dialogue_assignments(validated["dialogue"], paragraphs)
    if remaining:
        raise RuntimeError("could not complete exact quote coverage: "
                           + json.dumps(remaining[:8], ensure_ascii=False))
    return fallbacks


def dialogue_coverage_fallbacks_valid_record(record: dict | None) -> bool:
    """Allow only exact, explicit no-location defaults; reject invented fallbacks."""
    record = record or {}
    fallbacks = record.get("dialogue_coverage_fallbacks") or []
    if not fallbacks:
        return True
    assignments = record.get("dialogue_fx") or []
    by_key: dict[tuple[int, int], list[dict]] = {}
    for assignment in assignments:
        try:
            key = (int(assignment.get("para", 0)), int(assignment.get("quote_index", 0)))
        except (TypeError, ValueError):
            continue
        by_key.setdefault(key, []).append(assignment)
    norm = lambda s: re.sub(r"[^a-z0-9]+", "", str(s or "").casefold())
    for fallback in fallbacks:
        if fallback.get("policy") != "no_location_data_default":
            return False
        try:
            key = (int(fallback.get("para", 0)), int(fallback.get("quote_index", 0)))
        except (TypeError, ValueError):
            return False
        matched = by_key.get(key, [])
        if len(matched) != 1:
            return False
        assignment = matched[0]
        location = str(assignment.get("location") or "").strip().casefold()
        if location not in ("", "no location data"):
            return False
        preset = str(assignment.get("preset") or "").strip().lower()
        if preset not in PRESETS and preset not in {"mirror", "dread", "radio"}:
            return False
        if norm(fallback.get("quote")) != norm(assignment.get("quote")):
            return False
    return True


def dialogue_coverage_fallbacks_valid(plan: dict | None, stories: list[int]) -> bool:
    return all(dialogue_coverage_fallbacks_valid_record(
        (plan or {}).get("stories", {}).get(str(story), {})) for story in stories)


def dialogue_coverage_fallbacks(plan: dict | None, stories: list[int]) -> list[dict]:
    """List quote-location fallbacks and whether each is a validated safe default."""
    out = []
    for story in stories:
        rec = (plan or {}).get("stories", {}).get(str(story), {})
        rows = rec.get("dialogue_coverage_fallbacks") or []
        if rows:
            out.append({"story": int(story), "count": len(rows),
                        "safe_no_location_defaults": dialogue_coverage_fallbacks_valid_record(rec)})
    return out


def build_story_plan(ep: Path, story: int, force_llm: bool = False) -> dict:
    paragraphs = _story_paragraphs(ep, story)
    if not paragraphs:
        raise FileNotFoundError(f"no paragraphs for story {story:02d} in {ep}")
    candidates = _collect_candidates(paragraphs)
    title = _story_title(ep, story)
    llm_ok, llm_error, raw_plan = False, "", None
    if not force_llm:
        try:
            raw_plan = _llm_story_plan(story, title, paragraphs, candidates)
            llm_ok = True
        except Exception as exc:  # noqa: BLE001 - fall back, never block the episode
            llm_error = f"{type(exc).__name__}: {exc}"
    if not llm_ok:
        raw_plan = _deterministic_story_plan(paragraphs, candidates)
    validated = _validate_story_plan(raw_plan, paragraphs, candidates)
    quote_fallbacks = _complete_missing_quote_coverage(
        validated, paragraphs, candidates, story=story, title=title,
        llm_fill=True, force_all_quotes=True)
    if quote_fallbacks:
        llm_error = (llm_error + "; " if llm_error else "") + (
            f"filled {len(quote_fallbacks)} omitted quote(s) with explicit no-location defaults")
    record = _finalise_story(paragraphs, candidates, validated, llm_ok, llm_error,
                             title=title)
    quote_count = len(_missing_dialogue_assignments([], paragraphs))
    record["dialogue_quote_fill_ok"] = bool(quote_count == 0 or not quote_fallbacks)
    if quote_fallbacks:
        record["dialogue_coverage_fallbacks"] = quote_fallbacks
    return record


def _stories_present(ep: Path) -> list[int]:
    out = []
    for t in sorted(ep.glob("story_*_transcript.txt")):
        if "_comments_" in t.name:
            continue
        m = re.match(r"story_(\d+)_", t.name)
        if m:
            out.append(int(m.group(1)))
    return out


def build_plan(ep: Path, stories: list[int] | None = None, force: bool = False,
               dry_run: bool = False) -> dict:
    """Build or refresh the episode plan. Idempotent unless `force`."""
    ep = Path(ep)
    plan_path = ep / PLAN_NAME
    existing: dict = {}
    if plan_path.exists() and not force:
        try:
            existing = json.loads(plan_path.read_text(encoding="utf-8"))
        except Exception:
            existing = {}
    version_current = int((existing.get("generator") or {}).get("prompt_version") or 0) == PROMPT_VERSION
    plan = {
        "episode": ep.name,
        "generator": {
            "model": os.environ.get("LLM_MODEL", DRS_LLM_MODEL),
            "prompt_version": PROMPT_VERSION,
            "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        },
        "sfx_db_default": SFX_DB_DEFAULT,
        "workflow_contract": {
            "dialogue_fx": "one_llm_location_per_quote_with_full_paragraph_context",
            "dialogue_fx_boundary": "quote_marked_text_only_full_paragraph_context_no_location_data_previous_location_fallback_cross_paragraph_reverb_tail_overlay",
            "story_action_foley": "narration_driven_deterministic_one_shots_exact_word_anchors_context_variants_quotes_and_negation_skipped_one_per_paragraph",
            "dialogue_fx_normalization": "measured_0dbfs_sample_peak_after_effect_fail_closed",
            "wall_preset_policy": "only_explicit_other_side_of_wall_not_door",
            "sfx_timing": "exact_spoken_anchor_asr_word_timestamp_no_fractional_offsets",
            "sound_only_sfx_timing": "paragraph_start_when_no_spoken_word_exists",
            "ambience_selection": "llm_adaptive_story_context_with_exact_span_evidence",
            "ambience_mix": {"normalization_peak_dbfs": 0, "base_db": -11, "ducked_db_under_voice": -12, "dialoguefx_boost_db": 2, "dialoguefx_ramp_seconds": 0.08,
                             "allowed_source_directory": str(HERE.parent / "cache" / "sfx_library" / "loops" / "ambient_loop_review"), "empty_selection_is_valid": True},
            "ambience_continuity": {"fallback": "most_recent_selected_until_next_selection", "crossfade_seconds": 3, "continue_to_episode_end": True},
            "ambience_filtering": {"all_ambience_lowpass_hz": 12000, "indoor_lowpass_hz": 6500, "indoor_rain_lowpass_hz": 2500},
            "music_mix": {"normalization_peak_dbfs": 0, "base_db": -13, "ducked_db_under_voice": -14},
            "audio_layers": {"contract_version": 2, "normalize_peak_dbfs": 0, "voice_db": 0,
                             "one_shot_sfx_db": -9, "one_shot_sfx_ducked_db": -10,
                             "ambience_db": -11, "ambience_ducked_db": -12,
                             "ambience_dialoguefx_boost_db": 2, "ambience_dialoguefx_ramp_seconds": 0.08,
                             "music_db": -13, "music_ducked_db": -14,
                             "normalize_in_final_render_only": True, "source_wavs_modified": False,
                             "expression_tag_instruction_tts_routes_to_voice_layer": True},
            "one_shot_source_directory": str(HERE.parent / "cache" / "sfx_library" / "torrent-grab-retry" / "Ghosthack x Boom Library - Sound FX & Foley Bundle"),
            "ambience_source_directory": str(HERE.parent / "cache" / "sfx_library" / "loops" / "ambient_loop_review"),
            "unavailable_cue_policy": "omit and audit; never generate or substitute unapproved assets",
            "final_render_immutable": True,
        },
        "stories": dict(existing.get("stories") or {}),
    }
    wanted = stories or _stories_present(ep)
    changed = (plan["sfx_db_default"] != existing.get("sfx_db_default")
               or plan["workflow_contract"] != existing.get("workflow_contract"))
    # Mix-contract migration is metadata-only: preserve the existing LLM plan
    # and prompts while updating unfinished episodes to the exact current gains.
    for story_record in plan["stories"].values():
        for bed in story_record.get("ambience", []):
            for key, value in (("level_db", AMBIENCE_DB_DEFAULT),
                               ("final_layer_db", -11),
                               ("duck_db_under_voice", -12),
                               ("dialoguefx_boost_db", 2),
                               ("dialoguefx_ramp_seconds", 0.08),
                               ("normalization_peak_dbfs", 0)):
                if bed.get(key) != value:
                    bed[key] = value
                    changed = True
            if "normalization_lufs" in bed:
                bed.pop("normalization_lufs", None)
                changed = True
        for cue in story_record.get("sfx", []):
            if cue.get("level_db") != SFX_DB_DEFAULT:
                cue["level_db"] = SFX_DB_DEFAULT
                changed = True
            if cue.get("final_layer_db") != -9:
                cue["final_layer_db"] = -9
                changed = True
            if cue.get("duck_db_under_voice") != -10:
                cue["duck_db_under_voice"] = -10
                changed = True
    for story in wanted:
        key = str(story)
        paragraphs = _story_paragraphs(ep, story)
        if not paragraphs:
            continue
        sha = _sha16("\n\n".join(paragraphs))
        prev = plan["stories"].get(key)
        if (prev and version_current and not force and prev.get("text_sha256_16") == sha
                and (prev.get("llm", {}).get("ok") or prev.get("dialogue_quote_fill_ok")
                     or dialogue_coverage_fallbacks_valid_record(prev))
                and prev.get("meta_spans") is not None
                and dialogue_coverage_fallbacks_valid_record(prev)):
            print(f"[sound] story {story:02d}: plan current ({sha})", flush=True)
            continue
        print(f"[sound] story {story:02d}: planning ({len(paragraphs)} paragraphs)...",
              flush=True)
        record = build_story_plan(ep, story)
        record["generator"] = "deterministic" if not record["llm"]["ok"] else "llm"
        plan["stories"][key] = record
        changed = True
        print(f"[sound] story {story:02d}: ambience={len(record['ambience'])} "
              f"sfx={len(record['sfx'])} meta={len(record['meta_spans'])} "
              f"dialogue_fx={len(record['dialogue_fx'])} "
              f"llm={'ok' if record['llm']['ok'] else 'FALLBACK ' + record['llm']['error']}",
              flush=True)
    if dry_run:
        print(json.dumps(plan, indent=2))
        return plan
    if not changed and plan_path.exists():
        print(f"[sound] plan current; no rewrite ({plan_path.name})", flush=True)
        return plan
    tmp = plan_path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(plan, indent=2), encoding="utf-8")
    tmp.replace(plan_path)
    print(f"[sound] wrote {plan_path}", flush=True)
    return plan


def _repair_textual_asterisk_meta(plan: dict) -> list[dict]:
    """Repair historical LLM plans that stripped italicized speech as a sound."""
    repairs: list[dict] = []
    removed_meta: dict[str, dict[str, set[int]]] = {}
    for story_id, story in (plan.get("stories") or {}).items():
        for span in story.get("meta_spans", []):
            if span.get("decision") != "sound":
                continue
            if not _force_keep_textual_asterisk(span, span.get("prompt")):
                continue
            previous_prompt = str(span.get("prompt") or "").strip().casefold()
            paragraphs = {int(p) for p in (span.get("paragraphs") or []) if str(p).isdigit()}
            repairs.append({"story": str(story_id), "raw": span.get("raw"),
                            "paragraphs": sorted(paragraphs),
                            "previous_prompt": previous_prompt,
                            "rule": "preserve_asterisk_emphasis_or_spoken_text"})
            removed_meta.setdefault(str(story_id), {}).setdefault(previous_prompt, set()).update(paragraphs)
            span["decision"] = "keep"
            span["prompt"] = None
            span["beat_seconds"] = None
            span["source"] = "deterministic-emphasis-guard"
    for story_id, prompt_paras in removed_meta.items():
        story = (plan.get("stories") or {}).get(story_id) or {}
        kept = []
        for cue in story.get("sfx", []):
            cue_prompt = str(cue.get("prompt") or "").strip().casefold()
            try:
                para = int(cue.get("para") or 0)
            except (TypeError, ValueError):
                para = 0
            invalid_meta_prompt = (cue.get("source") == "meta"
                                   and cue_prompt in {"emphasis", "vocalisation"}
                                   and para in prompt_paras.get(cue_prompt, set()))
            if not invalid_meta_prompt:
                kept.append(cue)
        story["sfx"] = kept
    if repairs:
        plan.setdefault("meta_emphasis_repairs", []).extend(repairs)
    return repairs


def load_plan(ep: Path) -> dict | None:
    """Load the persisted plan and safely repair obvious emphasis-as-sound errors."""
    path = Path(ep) / PLAN_NAME
    try:
        plan = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    repairs = _repair_textual_asterisk_meta(plan)
    if repairs:
        backup = path.with_suffix(path.suffix + ".pre_emphasis_guard.bak")
        if not backup.exists():
            backup.write_bytes(path.read_bytes())
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(plan, indent=2), encoding="utf-8")
        tmp.replace(path)
        print(f"[sound] repaired {len(repairs)} italicized-text meta classification(s); "
              f"source backup: {backup.name}", flush=True)
    return plan


def strip_set_for(plan: dict | None, story: int) -> set[str]:
    """RAW span strings approved as SOUND for one story (removed from speech)."""
    if not plan:
        return set()
    s = (plan.get("stories") or {}).get(str(story)) or {}
    return {m["raw"] for m in s.get("meta_spans", [])
            if m.get("decision") == "sound" and m.get("raw")}


def meta_beats_for(plan: dict | None, story: int) -> dict[str, dict]:
    """raw -> {"prompt", "beat_seconds"} for sound spans (silence + cue)."""
    if not plan:
        return {}
    s = (plan.get("stories") or {}).get(str(story)) or {}
    out = {}
    for m in s.get("meta_spans", []):
        if m.get("decision") == "sound" and m.get("raw"):
            out[m["raw"]] = {"prompt": m.get("prompt"),
                             "beat_seconds": m.get("beat_seconds") or 1.4}
    return out


def dialogue_quotes_for(plan: dict | None, story: int, para_index: int) -> list[dict]:
    """Per-quoted-passage FX assignments; unmatched quotes use the dry/default path."""
    if not plan:
        return []
    s = (plan.get("stories") or {}).get(str(story)) or {}
    return [{"quote_index": d.get("quote_index"),
             "quote": d.get("quote"), "preset": d.get("preset"),
             "intensity": d.get("intensity")}
            for d in s.get("dialogue_fx", [])
            if int(d.get("para") or 0) == para_index and d.get("quote")]


def dialogue_fx_for(plan: dict | None, story: int, para_index: int) -> dict | None:
    """Legacy paragraph-level fallback, or None (room default)."""
    if not plan:
        return None
    s = (plan.get("stories") or {}).get(str(story)) or {}
    for d in s.get("dialogue_fx", []):
        if int(d.get("para") or 0) == para_index and not d.get("quote"):
            return {"preset": d.get("preset"), "intensity": d.get("intensity")}
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description="Build the episode sound design plan")
    ap.add_argument("--episode", required=True)
    ap.add_argument("--story", type=int, action="append", default=None,
                    help="only (re)plan this story number; repeatable")
    ap.add_argument("--force", action="store_true", help="re-plan even if current")
    ap.add_argument("--dry-run", action="store_true", help="print, do not write")
    args = ap.parse_args()
    ep = Path(args.episode)
    if not ep.is_dir():
        raise SystemExit(f"no such episode directory: {ep}")
    build_plan(ep, stories=args.story, force=args.force, dry_run=args.dry_run)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
