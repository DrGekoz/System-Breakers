#!/usr/bin/env python
"""After author-SFX planning/cache generation, select sparse voice actions per paragraph.

Writes TTS-only sidecars. Story transcripts, captions and image/text cards remain
untouched. The sound stage calls this only AFTER sound_stage.py resolves every
bracketed author sound cue through the SFX cache/generator.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

PROJ = Path(__file__).resolve().parents[1]
PYDIR = PROJ / "python"
SB_ROOT = PROJ.parent
for p in (str(PYDIR), str(SB_ROOT)):
    if p not in sys.path:
        sys.path.insert(0, p)
from drs_llm_config import configure_drs_llm
configure_drs_llm()
from voice_action_contract import (MANIFEST_SCHEMA_VERSION,
                                   PROMPT_SCHEMA_VERSION as ACTION_PROMPT_VERSION,
                                   STAGE_SEQUENCE)

import sound_design_planner as sdp  # noqa: E402
import sound_meta  # noqa: E402
import sfx_library  # noqa: E402
from tts_sentence_utils import normalize_tts_text, split_tts_paragraphs  # noqa: E402

# The 17 Joe-verified actions remain separate from generated per-sentence style.
# Keep this dictionary exactly synchronized with python/tts_client.py.
VOICE_ACTION_INSTRUCTIONS = {
    "chuckles": "Chuckle naturally, then speak the line.",
    "giggles": "Giggle naturally, then speak the line.",
    "crying": "Cry naturally while speaking the line.",
    "whimpers": "Whimper, then speak the line fearfully.",
    "groans": "Groan, then speak the line with effort.",
    "sighs": "Sigh, then speak the line.",
    "gasps": "Gasp, then speak the line in surprise.",
    "whispers": "Whisper the line.",
    "shouts": "Shout the line urgently.",
    "singing": "Sing the line melodically.",
    "stutters": "Stutter at the start, then speak the line.",
    "clears throat": "Clear your throat, then speak the line.",
    "coughs": "Cough, then speak the line.",
    "yawns": "Yawn, then speak the line.",
    "burps": "Burp, then speak the line.",
    "grunts": "Grunt, then speak the line with effort.",
    "scoffs": "Scoff, then speak the line dismissively.",
}
VOICE_ACTIONS = set(VOICE_ACTION_INSTRUCTIONS)
TAG_RE = re.compile(r"\(([^()]+)\)\s?")

def _assert_parenthesized_action_tags(text: str) -> None:
    """Hard gate: supported voice-action names may never use square brackets."""
    for action in VOICE_ACTIONS:
        if re.search(r"\[\s*" + re.escape(action) + r"\s*\]", str(text or ""), re.I):
            raise ValueError(f"voice action must use rounded parentheses, not square brackets: [{action}]")


SYSTEM = """Place sparse, natural Higgs TTS vocal-event tags in one paragraph for a cloned narrator.
This is NOT emotion labeling. Use only these sound-tested parenthesized action tags:
(chuckles), (giggles), (crying), (whimpers), (groans), (sighs), (gasps), (whispers),
(shouts), (singing), (stutters), (clears throat), (coughs), (yawns), (burps), (grunts),
(scoffs).
Never use square brackets for vocal actions or expressions; expression tags MUST use rounded parentheses exactly as shown. The action marker belongs in generated audio text only and must never appear in visible transcript/card/caption text.
Never imitate a different voice or alter the reference voice identity/accent. Never add foreign-accent or dialect instructions to style. For physical actions, use the short approved Higgs TTS instruction and align timing to the source: when the line is spoken while coughing, the instruction must describe speaking while coughing, not coughing before the line.
Never use any other action tag, even if it appears in the wider Higgs TTS vocabulary. Never add abstract emotion labels as action tags. Never rewrite, remove, reorder, or paraphrase source words.
DENSITY GATE: first decide whether the paragraph contains a CONCRETE, STATED vocal action
(the narrator or a character literally sighs, laughs, gasps, whispers, shouts, yawns,
stutters, coughs, grunts, scoffs, cries, or chuckles). If it does not, return
{"tags":[]}. Do not tag a paragraph merely because its mood is tense, eerie, sad, or
suspenseful. Mood is not a vocal action. Roughly two of every three paragraphs should be
untagged. EXPLICIT-ACTION PRIORITY: __EXPLICIT_ACTIONS__
When this list is non-empty, include every listed action at its exact sentence-opening anchor.
These are concrete actions the story explicitly states, not moods. Do not tag negated, hypothetical,
or merely discussed actions. If there are no explicit actions, add a maximum of one optional tag
only when the paragraph clearly supports one of the allowed actions. Most paragraphs should have
zero tags. Return JSON only: {\"tags\":[{\"tag\":\"chuckles\",\"before\":\"exact opening words\"}]}
Rules: only these tag names: __VOCAB__. `before` must be 2-5 exact consecutive words that open
a sentence or quoted line (not the final sentence, which can truncate TTS). At most one tag per
sentence. No other text."""


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _json_from_reply(raw: str) -> dict:
    s = str(raw or "").strip()
    if s.startswith("```"):
        s = s.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    m = re.search(r"\{.*\}", s, re.S)
    if not m:
        print("[voice-actions] no JSON object; safely skipping optional tags", flush=True)
        return {"tags": []}
    candidate = m.group(0)
    try:
        data = json.loads(candidate)
        return data if isinstance(data, dict) else {"tags": []}
    except (json.JSONDecodeError, TypeError) as first_error:
        # Small q1_0 replies occasionally contain an invalid backslash escape.
        # Repair only the JSON structure; tag placement still passes the exact
        # sentence-start and source-text-preservation validators below.
        try:
            from json_repair import repair_json
            data = repair_json(candidate, return_objects=True)
            if isinstance(data, dict):
                return data
        except Exception as repair_error:  # noqa: BLE001
            print(f"[voice-actions] JSON repair failed: {repair_error}", flush=True)
        print(f"[voice-actions] invalid JSON ({first_error}); safely skipping optional tags: "
              f"{candidate[:180]!r}", flush=True)
        return {"tags": []}


_EXPLICIT_ACTION_RULES = (
    (re.compile(r"\b(?:chuckl(?:e|es|ed|ing)|titter(?:s|ed|ing)?|snicker(?:s|ed|ing)?)\b", re.I), "chuckles"),
    (re.compile(r"\b(?:giggl(?:e|es|ed|ing))\b", re.I), "giggles"),
    (re.compile(r"\b(?:laugh(?:s|ed|ing)?)\b", re.I), "laughs"),
    (re.compile(r"\b(?:whisper(?:s|ed|ing)?)\b", re.I), "whispers"),
    (re.compile(r"\b(?:yell(?:s|ed|ing)?|holler(?:s|ed|ing)?)\b", re.I), "shouts"),
    (re.compile(r"\b(?:shout(?:s|ed|ing)?)\b", re.I), "shouts"),
    (re.compile(r"\b(?:scream(?:s|ed|ing)?|shriek(?:s|ed|ing)?)\b", re.I), "screams"),
    (re.compile(r"\b(?:cough(?:s|ed|ing)?)\b", re.I), "coughs"),
    (re.compile(r"\b(?:sniffle?(?:s|d|ing)?)\b", re.I), "sniffs"),
    (re.compile(r"\b(?:gasp(?:s|ed|ing)?)\b", re.I), "gasps"),
    (re.compile(r"\b(?:cry(?:ing)?|tearful)\b", re.I), "crying"),
    (re.compile(r"\b(?:sob(?:s|bed|bing)?)\b", re.I), "sobs"),
    (re.compile(r"\b(?:whimper(?:s|ed|ing)?)\b", re.I), "whimpers"),
    (re.compile(r"\b(?:breath(?:ing)?\s+heavily|pant(?:s|ed|ing)?)\b", re.I), "breathing heavily"),
    (re.compile(r"\b(?:inhale(?:s|d|ing)?|draws?\s+breath)\b", re.I), "inhales"),
    (re.compile(r"\b(?:exhale(?:s|d|ing)?|breathes?\s+out)\b", re.I), "exhales"),
    (re.compile(r"\b(?:groan(?:s|ed|ing)?|moan(?:s|ed|ing)?)\b", re.I), "groans"),
    (re.compile(r"\b(?:grunt(?:s|ed|ing)?)\b", re.I), "grunts"),
    (re.compile(r"\b(?:mutter(?:s|ed|ing)?|mumble(?:s|d|ing)?)\b", re.I), "whispers"),
    (re.compile(r"\b(?:yawn(?:s|ed|ing)?)\b", re.I), "yawns"),
    (re.compile(r"\b(?:cleared|clears|clearing)\s+(?:his|her|their|my|the)\s+throat\b", re.I), "clears throat"),
)
_EXPLICIT_NEGATION = re.compile(
    r"\b(?:never|not|didn't|did not|doesn't|does not|don't|do not|won't|will not|"
    r"wouldn't|would not|can't|cannot|couldn't|could not|shouldn't|should not)"
    r"(?:\s+\w+){0,2}\s*$", re.I)
_EXPLICIT_MODAL = re.compile(r"\b(?:would|might|may|should)\s*$", re.I)


def _explicit_action_candidates(text: str) -> list[dict]:
    """Return safe, non-final sentence anchors for plainly stated vocal actions."""
    import breeze_emotion
    spans = breeze_emotion._sentence_spans(text)
    if len(spans) < 2:
        return []  # TTS is known to truncate when an expressive cue leads the final sentence.
    _starts, quote_starts, _ = breeze_emotion._legal_offsets(text, spans)
    candidates, used_spans = [], set()
    for span_index, (start, end) in enumerate(spans[:-1]):
        sentence = text[start:end]
        hits = []
        for pattern, tag in _EXPLICIT_ACTION_RULES:
            for match in pattern.finditer(sentence):
                prefix = sentence[:match.start()]
                if _EXPLICIT_NEGATION.search(prefix) and not re.search(
                        r"\b(?:couldn't|could not|can't|cannot)\s+(?:stop|help)\s+(?:myself\s+)?$",
                        prefix, re.I):
                    continue
                if _EXPLICIT_MODAL.search(prefix) or re.search(
                        r"\b(?:going|about)\s+to\s*$", prefix, re.I):
                    continue
                hits.append((match.start(), tag))
        if not hits:
            continue
        _cue_pos, tag = min(hits, key=lambda item: item[0])
        quote_positions = [q for q in quote_starts if start <= q < end and q <= start + _cue_pos]
        anchor_pos = quote_positions[0] if quote_positions else start
        tail = text[anchor_pos:end]
        tokens = list(re.finditer(r"[A-Za-z0-9]+(?:['’][A-Za-z0-9]+)*", tail))
        if len(tokens) < 2:
            continue
        before = tail[:tokens[min(4, len(tokens) - 1)].end()]
        row = {"tag": tag, "before": before}
        if tag not in VOICE_ACTIONS or span_index in used_spans:
            continue
        applied = breeze_emotion._apply_plan(text, [row], allowed=VOICE_ACTIONS)
        if not applied or TAG_RE.sub("", applied) != text:
            continue
        candidates.append(row)
        used_spans.add(span_index)
        if len(candidates) >= 1:
            break
    return candidates


def _voice_action_prompt(source_text: str, user_text: str | None = None) -> tuple[dict, list[dict]]:
    from drs_system_prompts import build_prompt
    explicit = _explicit_action_candidates(source_text)
    vocab = ", ".join(sorted(VOICE_ACTIONS))
    stage_system = SYSTEM.replace("__VOCAB__", vocab).replace(
        "__EXPLICIT_ACTIONS__", json.dumps(explicit, ensure_ascii=False))
    envelope = build_prompt("voice_actions", user_text if user_text is not None else source_text,
                            extra_system=stage_system)
    return envelope, explicit


# Stated-vocal-action verbs gate. The 4B quantized model over-tags
# (96-98% of paragraphs, sighs 74%) because per-paragraph calls have
# no density budget, so prompt-level sparsity language cannot fix it.
# Only paragraphs that literally state a vocal action (sigh, laugh,
# gasp, whisper, ...) are eligible for LLM tagging; everything else
# is deterministically untagged. Negated/discussed actions
# ("The sigh did not come again") are excluded. This keeps the
# intended sparse ~30-45% density (ep26: 30%, ep27: 46%) without
# trusting the model's judgment on mood-only paragraphs.
_STATED_ACTION_RE = re.compile(
    r"\b(?:sigh(?:s|ed|ing)?|laugh(?:s|ed|ing)?|gasp(?:s|ed|ing)?|"
    r"whisper(?:s|ed|ing)?|shout(?:s|ed|ing)?|yawn(?:s|ed|ing)?|"
    r"stutter(?:s|ed|ing)?|cough(?:s|ed|ing)?|grunt(?:s|ed|ing)?|"
    r"scoff(?:s|ed|ing)?|cry(?:s|ed|ing)?|"
    r"chuckle(?:s|ed|ing)?|giggle(?:s|ed|ing)?|whimper(?:s|ed|ing)?|"
    r"sing(?:s|ed|ing)?|burp(?:s|ed|ing)?|"
    r"clear(?:s|ed|ing)?\s+(?:his|her|the|my|your)\s+throat)\b",
    re.IGNORECASE)
_STATED_ACTION_NEGATED_RE = re.compile(
    r"\b(?:did\s+not|does(?:n'?t|es\s+not)|never|no|without|not|"
    r"if\s+(?:he|she|I|they)|(?:almost|nearly|about\s+to)\s+"
    r")[\w\s,]{0,40}?\b(?:sigh|laugh|gasp|whisper|shout|yawn|"
    r"stutter|cough|grunt|scoff|cry|chuckle|giggle|whimper|"
    r"sing|burp)\w*\b",
    re.IGNORECASE)


def _has_stated_action(text: str) -> bool:
    """True only when the paragraph states a concrete vocal action."""
    if not _STATED_ACTION_RE.search(text):
        return False
    return not _STATED_ACTION_NEGATED_RE.search(text)


def _voice_action_system_hash(source_text: str) -> str:
    envelope, _ = _voice_action_prompt(source_text)
    return _sha(envelope["system"])


PROMPT_SCHEMA_VERSION = ACTION_PROMPT_VERSION


def _valid_action_rows(text: str, rows: list) -> list[dict]:
    import breeze_emotion
    valid = []
    for row in rows[:1]:
        if not isinstance(row, dict):
            continue
        tag = str(row.get("tag", "")).strip().strip("()").lower()
        before = str(row.get("before", "")).strip()
        if tag not in VOICE_ACTIONS or not before:
            continue
        if any(item["tag"] == tag and item["before"] == before for item in valid):
            continue
        applied = breeze_emotion._apply_plan(text, [ {"tag": tag, "before": before} ], allowed=VOICE_ACTIONS)
        if applied and TAG_RE.sub("", applied) == text:
            valid.append({"tag": tag, "before": before})
    return valid


def choose_actions(text: str) -> list[dict]:
    """Ask DRS Gemma 4 for sparse tags; explicitly stated safe actions are mandatory.

    Eligibility is gated on a stated concrete vocal action in the paragraph
    (see _has_stated_action): the 4B model over-tags mood-only paragraphs,
    so paragraphs without a stated action are deterministically untagged.
    """
    if not text.strip() or not _has_stated_action(text):
        return []
    from local_llm import text as llm_text
    from drs_system_prompts import messages_for_llm
    user = text
    envelope, explicit = _voice_action_prompt(text, user)
    model_rows = []
    for attempt in range(2 if explicit else 1):
        envelope["user"] = user
        raw = llm_text(messages_for_llm(envelope),
                       max_tokens=400, temperature=0.15, timeout=420)
        data = _json_from_reply(raw)
        rows = data.get("tags", []) if isinstance(data, dict) else []
        model_rows = _valid_action_rows(text, rows if isinstance(rows, list) else [])
        returned = {(r["tag"], r["before"]) for r in model_rows}
        missing = [r for r in explicit if (r["tag"], r["before"]) not in returned]
        if not missing:
            break
        if attempt == 0:
            user = (text + "\n\nThe system has identified these explicit audible actions. "
                    "Return each exact tag and anchor in the JSON; do not omit them: "
                    + json.dumps(missing, ensure_ascii=False))
            print(f"[voice-actions] retrying Gemma 4; explicit actions omitted: {missing}", flush=True)
    # The explicit-action rule is fail-safe: never lose a plainly stated vocal action
    # solely because the quantized model under-followed the instruction.
    merged = list(model_rows)
    for row in explicit:
        if not any(x["tag"] == row["tag"] and x["before"] == row["before"] for x in merged):
            merged.insert(0, row)
    merged = merged[:1]
    if not merged:
        return []
    import breeze_emotion
    tagged = breeze_emotion._apply_plan(text, merged, allowed=VOICE_ACTIONS)
    _assert_parenthesized_action_tags(tagged)
    if not tagged or tagged == text or TAG_RE.sub("", tagged) != text:
        return []
    actual = []
    for row in merged:
        if f"({row['tag']}) {row['before']}" in tagged:
            actual.append(row)
    return actual


def _prepare_paragraphs(ep: Path, story_num: int, transcript: Path, plan: dict) -> list[str]:
    paragraphs = split_tts_paragraphs(transcript.read_text(encoding="utf-8"))
    strip_set = sdp.strip_set_for(plan, story_num)
    result = []
    for para in paragraphs:
        spoken, _ = normalize_tts_text(para)
        if strip_set:
            spoken, _removed = sound_meta.strip_spans(spoken, strip_set)
            spoken, _ = normalize_tts_text(spoken)
        result.append(spoken.strip())
    return result


def _stop_breeze() -> list[int]:
    pids = sorted({pid for port in sfx_library.BREEZE_PORTS
                   for pid in sfx_library._listening_pids(port)})
    if not pids:
        return []
    print(f"[voice-actions] stopping exact Higgs TTS listener PID(s) {pids} for LLM pass", flush=True)
    for pid in pids:
        subprocess.run(["taskkill", "/F", "/PID", str(pid)],
                       capture_output=True, text=True)
    deadline = time.time() + 20
    while time.time() < deadline:
        if not any(sfx_library._listening_pids(port) for port in sfx_library.BREEZE_PORTS):
            return pids
        time.sleep(1)
    if os.environ.get("DRS_VOICE_ACTION_SKIP_BREEZE_STOP", "") in ("1", "true", "True"):
        # Escape hatch: the voice-action LLM pass runs on the
        # already-resident DRS Gemma model and loads nothing new;
        # The Higgs TTS CUDA backend only allocates on a TTS request,
        # and no TTS happens here. Some launchers start Higgs TTS in
        # Session 0 where a non-elevated shell cannot taskkill it
        # ("Access is denied") - the stop is a safety margin, not
        # a hard requirement of this stage.
        print("[voice-actions] WARNING: Higgs TTS listeners survived taskkill; "
              "continuing with DRS_VOICE_ACTION_SKIP_BREEZE_STOP=1 "
              "(no TTS is issued during the LLM pass)", flush=True)
        return pids
    raise RuntimeError("Higgs TTS listener did not stop; refusing concurrent GPU models")


def _restart_breeze() -> None:
    """Restore the TTS stack for the episode's immediately following TTS stage."""
    if not sfx_library._restart_breeze():
        raise RuntimeError("Higgs TTS did not return healthy after voice-action LLM pass")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-restart-breeze", action="store_true",
                    help="leave Higgs TTS stopped after the LLM pass; caller owns the GPU handoff")
    args = ap.parse_args()
    ep = Path(args.episode).resolve()
    plan = sdp.load_plan(ep)
    if not plan:
        raise RuntimeError(f"missing sound_design.json for {ep}; author sound effects must be resolved first")
    stories = sorted(ep.glob("story_*_transcript.txt"))
    if not stories:
        print("[voice-actions] no story transcripts; nothing to tag", flush=True)
        return 0

    jobs = []
    for transcript in stories:
        m = re.search(r"story_(\d+)_transcript", transcript.stem)
        if not m:
            continue
        story_num = int(m.group(1))
        for index, text in enumerate(_prepare_paragraphs(ep, story_num, transcript, plan), 1):
            if text:
                jobs.append((transcript.stem.replace("_transcript", ""), index, text))
    output_root = ep / "voice_actions"
    print(f"[voice-actions] {len(jobs)} post-SFX paragraph(s); one LLM call per uncached paragraph", flush=True)
    if args.dry_run:
        print(f"[voice-actions] would write TTS-only sidecars under {output_root}")
        return 0

    # The runner has Gemma loaded and Higgs TTS unloaded for this serialized
    # LLM-only stage; direct invocations use model_session below.
    ok = False
    try:
        records = []
        for name, index, text in jobs:
            target = output_root / name / f"{index:04d}.json"
            source_hash = _sha(text)
            system_hash = _voice_action_system_hash(text)
            if target.exists():
                try:
                    old = json.loads(target.read_text(encoding="utf-8"))
                    if (old.get("source_sha256") == source_hash
                            and old.get("system_prompt_sha256") == system_hash
                            and old.get("system_prompt_version") == PROMPT_SCHEMA_VERSION):
                        records.append(old)
                        print(f"[voice-actions] cache {name}/{index:04d}: {old.get('voice_actions', [])}", flush=True)
                        continue
                except Exception:
                    pass
            tags = choose_actions(text)
            rec = {"story": name, "paragraph": index, "source_sha256": source_hash,
                   "system_prompt_sha256": system_hash,
                   "system_prompt_version": PROMPT_SCHEMA_VERSION,
                   "voice_actions": tags, "tagged_text": __import__("breeze_emotion")._apply_plan(
                       text, tags, allowed=VOICE_ACTIONS) if tags else text}
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(rec, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(tmp, target)
            records.append(rec)
            print(f"[voice-actions] {name}/{index:04d}: {rec['voice_actions'] or 'none'}", flush=True)
        manifest = {"schema_version": MANIFEST_SCHEMA_VERSION,
                    "system_prompt_version": PROMPT_SCHEMA_VERSION,
                    "episode": ep.name,
                    "sequence": STAGE_SEQUENCE,
                    "post_sound_effects": True, "tag_free_visible_text": True,
                    "voice_action_policy": "at most one of 17 listening-approved tag/instruction pairs",
                    "supported_actions": sorted(VOICE_ACTIONS),
                    "instruction_map": VOICE_ACTION_INSTRUCTIONS,
                    "max_voice_actions_per_paragraph": 1,
                    "expression_scope": "tagged sentence only; siblings use clone-only synthesis",
                    "dialogue_fx_scope": "rejoin dry sentence clips then apply dialogue FX once per quote",
                    "story_count": len(stories), "paragraph_count": len(records),
                    "tagged_paragraphs": sum(bool(r.get("voice_actions")) for r in records),
                    "actions": sorted({t["tag"] for r in records for t in r.get("voice_actions", [])}),
                    "records": [{"story": r["story"], "paragraph": r["paragraph"],
                                 "source_sha256": r["source_sha256"],
                                 "system_prompt_sha256": r.get("system_prompt_sha256", ""),
                                 "system_prompt_version": r.get("system_prompt_version", PROMPT_SCHEMA_VERSION),
                                 "voice_actions": r["voice_actions"]} for r in records]}
        (ep / "voice_actions_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        engine_path = ep / "tts_engine.json"
        if engine_path.exists():
            engine_data = json.loads(engine_path.read_text(encoding="utf-8"))
            engine_data["voice_actions"] = manifest
            engine_data["delivery_profiles"] = {
                "story": {"register": "story", "cue": None, "cfg_scale": 3.5},
                "connective": {"register": "comments", "cue": "(chuckles)", "cfg_scale": 3.0}}
            engine_path.write_text(json.dumps(engine_data, indent=2), encoding="utf-8")
        ok = True
    finally:
        # The outer session manager owns the model lifecycle; no utility-local
        # listener taskkill or reload is allowed.
        pass
    if ok:
        print(f"[voice-actions] complete; TTS-only sidecars at {output_root}", flush=True)
    return 0


if __name__ == "__main__":
    from drs_runtime import model_session
    with model_session("llm"):
        raise SystemExit(main())
