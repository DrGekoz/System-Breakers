"""Sentence-level DRS style/instruction planning and synthesis helpers.

Style directions are textual delivery guidance, not physical vocal actions.
The module is intentionally LLM-provider agnostic; callers use the project's
configured Gemma 4 Uncensored client and pass its JSON result for validation.
"""
from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
PROMPT_VERSION = 8
STYLE_MANIFEST = "tts_style_manifest.json"
ACTION_STYLE_LEAK_RE = re.compile(r"\b(?:cough|snort|whisper|shout|sing|cry|laugh|giggle|chuckle|sigh|gasp|whimper|groan|stutter|yawn|burp|grunt|scoff)\w*\b|clear(?:s|ed|ing)?\s+(?:the\s+)?throat", re.I)
ACCENT_IDENTITY_LEAK_RE = re.compile(
    r"\b(?:accent|dialect|nationality|language|imitat\w*|voice identity|different voice|"
    r"british|american|australian|irish|scottish|welsh|english|french|german|spanish|italian|"
    r"canadian|indian|south african|new zealand|southern|boston|texan|cockney|received pronunciation)\b",
    re.I)

ACTION_ALLOWLIST = frozenset({
    "chuckles", "giggles", "crying", "whimpers", "groans", "sighs", "gasps",
    "whispers", "shouts", "singing", "stutters", "clears throat", "coughs",
    "yawns", "burps", "grunts", "scoffs",
})
ACTION_TO_INSTRUCTION = {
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
ACTION_DEFAULT_TIMING = {
    "chuckles": "before", "giggles": "before", "crying": "during",
    "whimpers": "before", "groans": "before", "sighs": "before",
    "gasps": "before", "whispers": "during", "shouts": "during",
    "singing": "during", "stutters": "before", "clears throat": "before",
    "coughs": "before", "yawns": "before", "burps": "before",
    "grunts": "before", "scoffs": "before",
}

# A generated style is allowed to describe only how the existing words are
# delivered. It must not add or remove spoken content or impersonate another voice.
STYLE_SYSTEM = "You are a sentence-level vocal delivery director. Return one very simple emotional delivery cue for each exact source sentence. Use only a few plain words, such as calm, worried, sad, angry, surprised, or suspenseful. Never describe pitch, contour, cadence, timing, or how to end the sentence. Never rewrite, add, or remove spoken words. Never include physical vocal actions, SFX, accent, dialect, nationality, language, or identity directions in style. Clone identity and accent come only from the reference WAV. Keep explicit physical actions separate and use only an approved action when the source states it. Return JSON only with one row per exact sentence."
STYLE_SYSTEM += " JSON schema: {\"version\":1,\"sentences\":[{\"index\":1,\"text\":\"exact sentence\",\"style\":\"one or two simple emotion words\",\"action\":null}]}"



def prompt_for(paragraph: str, *, segment: str, episode_type: str,
               story_context: str = "", action_context: str = "") -> str:
    return (f"Segment kind: {segment}\nEpisode type: {episode_type}\n"
            f"Paragraph context: {paragraph}\n"
            f"Additional story context: {story_context}" + chr(10) +
            f"Validated action-tagged version for timing only: {action_context or '(none)'}" + chr(10) +
            "Split the paragraph into its exact ordered sentences and provide one very simple emotional cue per sentence, using only a few plain words. "
            "Use ordinary emotion words only, such as calm, worried, sad, angry, surprised, or suspenseful. "
            "Do not describe pitch, contour, cadence, timing, emphasis, or sentence endings. "
            "The action field is null unless the source explicitly states a physical vocal action. "
            "Use only one of these 17 approved action names when explicit: " + ", ".join(sorted(ACTION_ALLOWLIST)) + ". "
            "Action object format: {tag: approved_name, timing: before|during|after, instruction: source-faithful direction}. "
            "Approved tag/instruction pairs: " + json.dumps(ACTION_TO_INSTRUCTION, ensure_ascii=False, sort_keys=True) + ". "
            "Never put accent, dialect, nationality, language, identity, or imitation directions in style or action instructions. "
            "The action field is null unless the validated action-tagged version above contains an approved action cue for that sentence. Never infer or invent physical actions from source wording or mood; action tagging has already been separately validated. "
            "For dialogue spoken while coughing, use timing=during and instruction 'Speak the line while coughing.' Do not put physical actions in style; never infer actions from emotion. Return JSON only.")


def split_sentences(text: str) -> list[str]:
    import tts_sentence_utils
    return [s for s in tts_sentence_utils.split_tts_sentences(text) if s.strip()]


def validate_plan(paragraph: str, data: dict[str, Any], action_context: str = "") -> list[dict[str, Any]]:
    expected = split_sentences(paragraph)
    if data.get("version") != SCHEMA_VERSION:
        raise ValueError("unsupported style manifest version")
    rows = data.get("sentences")
    if not isinstance(rows, list) or len(rows) != len(expected):
        raise ValueError("style plan must contain exactly one row per source sentence")
    sidecar_tags = {m.group(1).strip().lower() for m in re.finditer(r"\(([^()]+)\)", action_context or "")
                    if m.group(1).strip().lower() in ACTION_ALLOWLIST}
    result = []
    for index, (sentence, row) in enumerate(zip(expected, rows), 1):
        if not isinstance(row, dict) or row.get("index") != index or row.get("text") != sentence:
            raise ValueError(f"sentence {index} text/order mismatch")
        # Keep punctuation-only source fragments in the exact source sequence;
        # neutral metadata prevents an unusable model row from poisoning alignment.
        if not re.search(r"[A-Za-z0-9]", sentence):
            row = {"index": index, "text": sentence,
                   "style": "Neutral, brief delivery", "action": None}
        style = row.get("style")
        if not isinstance(style, str) or not style.strip() or len(style) > 240 or "\n" in style:
            raise ValueError(f"sentence {index} style must be 1-240 characters on one line")
        style = style.strip()
        if ACTION_STYLE_LEAK_RE.search(style):
            raise ValueError(f"sentence {index} style contains a physical voice-action; keep it in action annotation")
        if ACCENT_IDENTITY_LEAK_RE.search(style) or re.search(r"\b(?:sound effect|SFX)\b", style, re.I):
            raise ValueError(f"sentence {index} style violates voice/action/style boundary")
        raw_action = row.get("action")
        action = action_timing = action_instruction = None
        if raw_action is not None:
            if not isinstance(raw_action, dict):
                raise ValueError("action must be null or object")
            action = str(raw_action.get("tag", "")).strip().lower()
            action_timing = str(raw_action.get("timing", "")).strip().lower()
            action_instruction = str(raw_action.get("instruction", "")).strip()
            if action not in ACTION_ALLOWLIST:
                raise ValueError(f"sentence {index} has unsupported physical action")
            if action_timing not in {"before", "during", "after"}:
                raise ValueError("invalid physical-action timing")
            if not action_instruction or len(action_instruction) > 180:
                raise ValueError("invalid physical-action instruction")
            if (ACCENT_IDENTITY_LEAK_RE.search(action_instruction)
                    or re.search(r"\b(?:sound effect|SFX)\b", action_instruction, re.I)):
                raise ValueError("physical-action instruction violates the no-accent/identity rule")
            if (action_timing == ACTION_DEFAULT_TIMING[action]
                    and action_instruction != ACTION_TO_INSTRUCTION[action]):
                raise ValueError(f"sentence {index} action instruction does not match the approved pair")
            if action == "coughs" and action_timing == "during":
                if action_instruction != "Speak the line while coughing.":
                    raise ValueError("coughing during dialogue must say to speak while coughing")
            elif action_timing == "during" and action_timing != ACTION_DEFAULT_TIMING[action]:
                action_root = action.split()[0]
                if (not re.search(action_root, action_instruction, re.I)
                        or not re.search(r"\bwhile\b", action_instruction, re.I)
                        or not re.search(r"\b(?:speak|speaking|say|saying|line)\b", action_instruction, re.I)):
                    raise ValueError("during-action instruction does not preserve overlap with speech")
            elif action_timing == "after" and not re.search(r"\b(?:after|then)\b", action_instruction, re.I):
                raise ValueError("after-action instruction does not preserve its timing")
            roots = {"coughs": r"cough", "chuckles": r"chuckl", "giggles": r"giggl", "crying": r"cry|cries|cried|crying", "whimpers": r"whimper", "groans": r"groan", "sighs": r"sigh", "gasps": r"gasp", "whispers": r"whisper", "shouts": r"shout", "singing": r"sing", "stutters": r"stutter", "clears throat": r"clear.{0,12}throat", "yawns": r"yawn", "burps": r"burp", "grunts": r"grunt", "scoffs": r"scoff"}
            pattern = roots[action]
            if not re.search(pattern, sentence, re.I):
                neighbours = expected[max(0, index-2):min(len(expected), index+1)]
                attribution = r"\b(?:said|says|asked|asks|replied|replies|shouted|shouts|whispered|whispers|called|calls|muttered|mutters|cried|cries|gasped|gasps|groaned|groans)\b"
                nearby_source_action = any(re.search(pattern, part, re.I) and re.search(attribution, part, re.I) for part in neighbours)
                quoted_line = bool(re.search(r'["“”‘’]', paragraph))
                if not (quoted_line and nearby_source_action) and action not in sidecar_tags:
                    raise ValueError(f"action {action} not grounded in sentence, adjacent dialogue attribution, or validated sidecar")
        result.append({"index": index, "text": sentence, "style": style,
                       "style_instruction": style, "action": action,
                       "action_timing": action_timing,
                       "action_instruction": action_instruction})
    return result


def _discard_unstated_actions(paragraph: str, rows: list[dict[str, Any]], action_context: str = "") -> list[dict[str, Any]]:
    """Normalize row coverage and keep physical actions owned by validated sidecars."""
    expected = split_sentences(paragraph)
    used: set[int] = set()
    normalized = []
    for index, sentence in enumerate(expected, 1):
        source_index = next((i for i, candidate in enumerate(rows)
                             if i not in used and isinstance(candidate, dict)
                             and candidate.get("text") == sentence), None)
        if source_index is None and index - 1 < len(rows) and index - 1 not in used:
            source_index = index - 1
        row = dict(rows[source_index]) if source_index is not None and isinstance(rows[source_index], dict) else {}
        if source_index is not None:
            used.add(source_index)
        style = str(row.get("style") or row.get("style_instruction") or "").strip()
        if (not style or len(style) > 240 or "\n" in style
                or ACTION_STYLE_LEAK_RE.search(style)
                or ACCENT_IDENTITY_LEAK_RE.search(style)
                or re.search(r"\b(?:sound effect|SFX)\b", style, re.I)):
            style = "Use a natural, clear delivery."
        row.update({"index": index, "text": sentence, "style": style})
        # Physical actions come only from the validated voice-action sidecar.
        # Gemma's style pass cannot author, move, or omit action cues.
        row["action"] = None
        row["action_timing"] = None
        row["action_instruction"] = None
        normalized.append(row)
    return normalized


def _style_plan_response_format(sentence_count: int) -> dict[str, Any]:
    """Constrain decoding to the DRS plan shape; semantic alignment stays validated below."""
    action_schema = {
        "anyOf": [
            {"type": "null"},
            {"type": "object", "additionalProperties": False,
             "properties": {
                 "tag": {"type": "string", "enum": sorted(ACTION_ALLOWLIST)},
                 "timing": {"type": "string", "enum": ["before", "during", "after"]},
                 "instruction": {"type": "string"},
             }, "required": ["tag", "timing", "instruction"]},
        ]
    }
    sentence_schema = {
        "type": "object", "additionalProperties": False,
        "properties": {
            "index": {"type": "integer"},
            "text": {"type": "string"},
            "style": {"type": "string", "maxLength": 240},
            "action": action_schema,
        },
        "required": ["index", "text", "style", "action"],
    }
    schema = {
        "type": "object", "additionalProperties": False,
        "properties": {
            "version": {"type": "integer", "enum": [SCHEMA_VERSION]},
            "sentences": {"type": "array", "items": sentence_schema,
                          "minItems": sentence_count, "maxItems": sentence_count},
        },
        "required": ["version", "sentences"],
    }
    return {"type": "json_schema", "json_schema": {
        "name": "drs_tts_style_plan", "strict": True, "schema": schema}}


def _decode_validate_plan(raw: Any, paragraph: str,
                          action_context: str) -> list[dict[str, Any]]:
    if isinstance(raw, dict):
        data = raw
    else:
        reply = str(raw).strip()
        if reply.startswith("```json"):
            reply = reply[7:]
        elif reply.startswith("```"):
            reply = reply[3:]
        if reply.endswith("```"):
            reply = reply[:-3]
        data = json.loads(reply.strip())
    if not isinstance(data, dict):
        raise ValueError("style plan JSON root must be an object")
    data["sentences"] = _discard_unstated_actions(
        paragraph, data.get("sentences") or [], action_context)
    return validate_plan(paragraph, data, action_context=action_context)


def generate_plan(paragraph: str, *, segment: str, episode_type: str,
                  story_context: str = "", action_context: str = "") -> list[dict[str, Any]]:
    """Request JSON from the configured DRS Gemma model; fail closed on any error."""

    import urllib.request
    from drs_llm_config import configure_drs_llm, verify_loaded_model
    config=configure_drs_llm()
    model=verify_loaded_model()["model"]
    from drs_system_prompts import messages_for_llm
    envelope={"system":STYLE_SYSTEM,"user":prompt_for(paragraph,segment=segment,episode_type=episode_type,story_context=story_context,action_context=action_context)}
    payload={"model":model,"messages":messages_for_llm(envelope),"temperature":0.2,"max_tokens":1200,"response_format":_style_plan_response_format(len(split_sentences(paragraph)))}
    request=urllib.request.Request(config["completion_url"],data=json.dumps(payload).encode("utf-8"),headers={"Content-Type":"application/json"},method="POST")
    try:
        with urllib.request.urlopen(request,timeout=420) as response:
            body=json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:800]
        raise RuntimeError(f"LLM style planner HTTP {exc.code}: {detail}") from exc
    try:
        raw=body["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        def _shape(value):
            if isinstance(value, dict):
                return {key: _shape(item) for key, item in value.items()}
            if isinstance(value, list):
                return [_shape(item) for item in value[:3]]
            if isinstance(value, str):
                return f"<string:{len(value)} chars>"
            return type(value).__name__
        error_detail = body.get("error") if isinstance(body, dict) else None
        if isinstance(error_detail, dict):
            error_detail = {key: str(error_detail.get(key, ""))[:300]
                            for key in ("code", "type", "message")
                            if error_detail.get(key) is not None}
        elif error_detail is not None:
            error_detail = str(error_detail)[:300]
        raise ValueError(
            "LLM style planner response missing choices[0].message.content; "
            f"response shape={_shape(body)}; error={error_detail!r}"
        ) from exc
    try:
        return _decode_validate_plan(raw, paragraph, action_context)
    except (ValueError, TypeError, AttributeError) as first_error:
        # Retry once with the source sentence boundaries made explicit. Gemma can
        # otherwise omit rows when a paragraph is dense or contains dialogue.
        expected = split_sentences(paragraph)
        repair_user = (
            prompt_for(paragraph, segment=segment, episode_type=episode_type,
                       story_context=story_context, action_context=action_context)
            + "\nExact source sentence list (return one row per item, same order):\n"
            + json.dumps(expected, ensure_ascii=False)
            + "\nReturn exactly " + str(len(expected))
            + " sentence rows. Copy each text value exactly from this list."
        )
        repair_envelope={"system":STYLE_SYSTEM,"user":repair_user}
        payload["messages"]=messages_for_llm(repair_envelope)
        payload["max_tokens"]=max(1600, min(4000, len(expected)*220))
        request=urllib.request.Request(config["completion_url"],data=json.dumps(payload).encode("utf-8"),headers={"Content-Type":"application/json"},method="POST")
        try:
            with urllib.request.urlopen(request,timeout=420) as response:
                retry_body=json.loads(response.read().decode("utf-8"))
            retry_raw=retry_body["choices"][0]["message"]["content"]
            if isinstance(retry_raw,dict): retry_data=retry_raw
            else:
                retry_text=str(retry_raw).strip()
                if retry_text.startswith("```json"): retry_text=retry_text[7:]
                elif retry_text.startswith("```"): retry_text=retry_text[3:]
                if retry_text.endswith("```"): retry_text=retry_text[:-3]
                retry_data=json.loads(retry_text.strip())
            retry_data["sentences"] = _discard_unstated_actions(paragraph, retry_data.get("sentences") or [], action_context)
            return validate_plan(paragraph,retry_data,action_context=action_context)
        except Exception as retry_error:
            raise ValueError(
                f"style plan invalid after one sentence-aligned retry: {first_error}; retry={retry_error}"
            ) from retry_error


def build_manifest_record(*, segment: str, paragraph_index: int, paragraph: str,
                          rows: list[dict[str, Any]], paragraph_context: str,
                          episode_type: str, model: str) -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION, "prompt_version": PROMPT_VERSION,
        "segment": segment, "paragraph_index": paragraph_index,
        "paragraph_sha256": hashlib.sha256(paragraph.encode("utf-8")).hexdigest(),
        "context_sha256": hashlib.sha256(paragraph_context.encode("utf-8")).hexdigest(),
        "episode_type": episode_type, "model": model,
        "sentences": rows,
        "merge_policy": "synthesize sentence clips sequentially; concatenate in source order into paragraph WAV",
    }


def save_manifest(path: Path, *, episode: str, episode_type: str,
                  model: str, records: list[dict[str, Any]]) -> None:
    data = {"schema_version": SCHEMA_VERSION, "prompt_version": PROMPT_VERSION,
            "episode": episode, "episode_type": episode_type, "model": model,
            "sentence_count": sum(len(r["sentences"]) for r in records),
            "paragraph_count": len(records), "records": records}
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
