"""Bounded, auditable, fail-closed self-repair primitives for DRS.

This module never edits Python source, episode prose, published media, or
credentials. It only reconciles deterministic style-row splits and provides an
allowlisted retry budget/incident journal for the episode supervisor.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
import time
from typing import Any

_STYLE_FAILURES = (
    "no ordered style record",
    "missing sentence-style record",
    "stale sentence-style record",
    "stale sentence-style paragraph",
    "sentence-style text mismatch",
    "sentence order/text mismatch",
    "style manifest coverage mismatch",
    "style manifest source hash mismatch",
    "style manifest sentence alignment mismatch",
    "style manifest text classification failed",
    "style manifest schema/prompt version mismatch",
    "sentence-style rows do not exactly match",
    "sentence-style manifest",
)
_TRANSIENT_TTS_FAILURES = (
    "timed out", "timeout", "connection reset", "connection aborted",
    "temporarily unavailable", "http 500", "http 502", "http 503",
    "http 504", "status code 500", "status code 502", "status code 503",
    "status code 504", "bad gateway", "service unavailable", "gateway timeout",
    "returned error: 500", "returned error: 502", "returned error: 503", "returned error: 504",
    "failed to connect", "connection refused", "operation timed out",
)
_ACTIONS = frozenset({
    "chuckles", "giggles", "crying", "whimpers", "groans", "sighs",
    "gasps", "whispers", "shouts", "singing", "stutters", "clears throat",
    "coughs", "yawns", "burps", "grunts", "scoffs", "snorts",
})
_ACTION_RE = re.compile(r"\(([^()]+)\)\s*")
_SECRET_RE = re.compile(
    r"(?i)(\b(?:api[_ -]?key|access[_ -]?token|refresh[_ -]?token|"
    r"client[_ -]?secret|password|passwd|secret|authorization|bearer)\b\s*[:=]\s*)"
    r"(?:bearer\s+)?[^\s,;]+"
    r"|([?&](?:key|token|access_token|client_secret)=)[^&\s]+"
    r"|\b(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|"
    r"hf_[A-Za-z0-9]{20,})\b")
_TARGET_RE = re.compile(
    r"\b(?:in\s+)?(?P<segment>(?:story_\d{2}(?:_comments)?|intro|outro|"
    r"transition_\d{2}|personal_thought_\d{2}))(?:\s+paragraph\s+|/)(?P<paragraph>\d+)\b",
    re.I,
)


_MAX_RUNTIME_REPAIRS_PER_STAGE = 6
_COOLDOWN_SECONDS = 1800


def _skip_tts_regen() -> bool:
    """DRS_SKIP_TTS_REGEN=1: accept existing segment audio even when its style
    receipt looks stale, so a finished episode is never re-voiced."""
    return os.environ.get("DRS_SKIP_TTS_REGEN", "").strip().lower() in {"1", "true", "yes", "on"}


def _style_repair_disabled() -> bool:
    """DRS_SKIP_STYLE_VERIFY=1 turns self-repair into a no-op for style records."""
    return os.environ.get("DRS_SKIP_STYLE_VERIFY", "").strip().lower() in {"1", "true", "yes", "on"}


def _normal_key(text: str) -> str:
    import tts_sentence_utils

    text = _ACTION_RE.sub(
        lambda match: "" if match.group(1).strip().casefold() in _ACTIONS else match.group(0),
        str(text),
    )
    normalized, _ = tts_sentence_utils.normalize_tts_text(text)
    return normalized.strip().strip('"\'“”‘’')


def _normal_tokens(text: str) -> list[str]:
    normalized = _normal_key(text).casefold().replace("’", "'")
    return re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)*", normalized)


def _row_for_runtime_sentence(row: dict[str, Any], sentence: str,
                              source_row_index: int) -> dict[str, Any]:
    mapped = deepcopy(row)
    mapped["_source_row_index"] = source_row_index
    action = str(mapped.get("action") or "").strip().casefold()
    if action and f"({action})" not in sentence.casefold():
        mapped["action"] = None
        mapped["action_timing"] = None
        mapped["action_instruction"] = None
    return mapped


def _merge_punctuation_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Attach detached punctuation rows to the preceding source sentence."""
    merged_rows: list[dict[str, Any]] = []
    for row in rows:
        text = str(row.get("text") or "")
        if not _normal_tokens(text) and merged_rows:
            merged_rows[-1]["text"] = str(merged_rows[-1].get("text") or "").rstrip() + text.strip()
        else:
            merged_rows.append(deepcopy(row))
    return merged_rows


def map_style_rows(runtime_sentences: list[str], style_rows: list[dict[str, Any]],
                   start_row: int = 0,
                   cursor_state: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Map exact spoken-word spans to validated ordered style rows.

    Quote-aware planning and dialogue-FX splitting can divide one source sentence
    across multiple runtime chunks or even multiple FX parts. A mutable cursor
    carries unconsumed words across calls. Punctuation is ignored for alignment;
    word order and every source word remain mandatory. A style row can never be
    skipped, reordered, or guessed.
    """
    runtime = [str(sentence) for sentence in runtime_sentences]
    rows = _merge_punctuation_rows(list(style_rows))
    if not runtime or not rows or not all(isinstance(row, dict) for row in rows):
        raise ValueError("cannot align runtime sentence: empty or malformed style rows")
    row_tokens = [_normal_tokens(str(row.get("text") or "")) for row in rows]
    if cursor_state is None:
        state: dict[str, Any] = {"index": int(start_row), "pending_tokens": []}
    else:
        state = cursor_state
        state.setdefault("index", int(start_row))
        state.setdefault("pending_tokens", [])
    index = int(state.get("index", 0))
    pending = list(state.get("pending_tokens") or [])
    if index < 0 or index > len(rows):
        raise ValueError(f"style row cursor is out of range: {index}")
    mapped: list[dict[str, Any]] = []
    for sentence_index, sentence in enumerate(runtime, 1):
        tokens = _normal_tokens(sentence)
        if not tokens:
            if not mapped:
                raise ValueError(f"runtime punctuation fragment {sentence_index} has no preceding sentence")
            mapped.append(_row_for_runtime_sentence(
                rows[int(mapped[-1]["_source_row_index"])], sentence,
                int(mapped[-1]["_source_row_index"])))
            continue
        if index >= len(rows):
            raise ValueError(f"no style row remains for runtime sentence {sentence_index}: {sentence[:100]!r}")
        left = list(tokens)
        cursor = index
        offset = len(pending)
        consumed: list[int] = []
        while left:
            if cursor >= len(rows):
                raise ValueError(f"no style row remains for runtime sentence {sentence_index}: {sentence[:100]!r}")
            available = row_tokens[cursor][offset:]
            if not available:
                cursor += 1
                offset = 0
                continue
            take = min(len(left), len(available))
            if left[:take] != available[:take]:
                expected_text = str(rows[cursor].get("text") or "")[:120]
                raise ValueError(
                    f"cannot align runtime sentence {sentence_index} {sentence[:100]!r} "
                    f"to ordered style row {cursor + 1} {expected_text!r}"
                )
            left = left[take:]
            if cursor not in consumed:
                consumed.append(cursor)
            offset += take
            if offset == len(row_tokens[cursor]):
                cursor += 1
                offset = 0
        if not consumed:
            raise ValueError(f"runtime sentence {sentence_index} consumed no source style words")
        source_index = consumed[0]
        combined_row = deepcopy(rows[source_index])
        style_values = []
        for row_index in consumed:
            style = str(rows[row_index].get("style_instruction") or rows[row_index].get("style") or "").strip()
            if style and style not in style_values:
                style_values.append(style)
        if style_values:
            combined_row["style_instruction"] = "; ".join(style_values)
        combined_row["text"] = " ".join(str(rows[row_index].get("text") or "").strip() for row_index in consumed)
        mapped.append(_row_for_runtime_sentence(combined_row, sentence, source_index))
        index = cursor
        pending = row_tokens[cursor][:offset] if offset else []
    state["index"] = index
    state["pending_tokens"] = pending
    if cursor_state is not None:
        cursor_state.update(state)
    return mapped


def finish_style_alignment(cursor_state: dict[str, Any],
                           style_rows: list[dict[str, Any]]) -> None:
    """Fail if any source style words/rows were omitted from the TTS parts."""
    rows = _merge_punctuation_rows(list(style_rows))
    index = int(cursor_state.get("index", 0))
    pending = list(cursor_state.get("pending_tokens") or [])
    if pending:
        raise ValueError(f"incomplete source style row {index + 1}: {len(pending)} words mapped")
    if index != len(rows):
        raise ValueError(f"TTS consumed {index}/{len(rows)} ordered style rows")


def collapse_style_units(runtime_sentences: list[str],
                         mapped_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rejoin runtime fragments that share one source sentence/style row."""
    if len(runtime_sentences) != len(mapped_rows):
        raise ValueError("runtime sentence/style-row count mismatch")
    units: list[dict[str, Any]] = []
    for sentence, mapped_row in zip(runtime_sentences, mapped_rows):
        row = deepcopy(mapped_row)
        source_index = row.pop("_source_row_index", None)
        if source_index is None:
            raise ValueError("aligned style row lacks its source-row index")
        if units and units[-1]["source_row_index"] == source_index:
            if _normal_tokens(sentence):
                units[-1]["text"] = (units[-1]["text"] + " " + sentence).strip()
            else:
                units[-1]["text"] = units[-1]["text"].rstrip() + sentence.strip()
            for key in ("action", "action_timing", "action_instruction"):
                if row.get(key) and not units[-1]["row"].get(key):
                    units[-1]["row"][key] = row[key]
            continue
        units.append({"source_row_index": source_index, "text": sentence,
                      "row": row})
    return units


def classify_failure(error_text: str, stage: str) -> str | None:
    """Return a narrowly allowlisted safe-recovery class, otherwise None."""
    stage = str(stage).casefold()
    text = str(error_text).casefold()
    # Match hard stops before any positive signatures in multiline tracebacks.
    if any(marker in text for marker in ("refusing to kill a shared service",
            "external service is listening", "do not start a second gpu pipeline",
            "not owned by this run", "in use by an unrelated pid", "missing required files",
            "gpu remains busy", "syntaxerror:", "modulenotfounderror:")):
        return None
    if stage in {"segments", "prepare", "sound"} and any(pattern in text for pattern in _STYLE_FAILURES):
        return "style_manifest"
    if stage == "segments" and any(pattern in text for pattern in (
            "background_plan.json is missing", "background plan preflight failed")):
        return "background_plan"
    if stage in {"segments", "prepare"} and any(pattern in text for pattern in (
            "higgstts-2 timed out", "higgs startup failed", "tts engine unreachable",
            "curl exit 7", "curl exit 28", "curl exit 52", "curl exit 56")):
        return "transient_tts"
    if stage in {"segments", "prepare"} and any(pattern in text for pattern in _TRANSIENT_TTS_FAILURES):
        return "transient_tts"
    if stage in {"scrape", "package", "sound", "thumbnail"} and any(
            pattern in text for pattern in _TRANSIENT_TTS_FAILURES):
        return "transient_stage"
    if stage in {"segments", "prepare", "sfx-timeline", "thumbnail", "sound", "package"} and any(
            pattern in text for pattern in ("[winerror 32]", "[winerror 33]", "sharing violation")):
        return "file_contention"
    return None


def extract_style_target(error_text: str) -> tuple[str, int] | None:
    match = _TARGET_RE.search(str(error_text))
    if not match:
        return None
    return match.group("segment").casefold(), int(match.group("paragraph"))


def _atomic_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
        os.replace(temp_name, path)
    finally:
        try:
            os.unlink(temp_name)
        except FileNotFoundError:
            pass


def claim_repair_attempt(episode_dir: Path, stage: str, segment: str,
                         category: str, max_attempts: int = 1,
                         cooldown_seconds: int | None = None) -> bool:
    """Persist a bounded retry budget that survives a queue child restart."""
    path = Path(episode_dir) / "self_repair" / "repair_journal.json"
    try:
        journal = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(journal, dict):
            journal = {}
    except (OSError, ValueError):
        journal = {}
    key = "|".join((str(stage), str(segment), str(category)))
    current = journal.get(key) or {}
    if not isinstance(current, dict):
        current = {}
    try:
        attempts = max(0, int(current.get("attempts") or 0))
    except (ValueError, TypeError):
        attempts = max_attempts
    if cooldown_seconds is not None and "last_attempt_utc" in current:
        try:
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(current["last_attempt_utc"])).total_seconds()
            if age >= cooldown_seconds:
                attempts = 0
        except (ValueError, TypeError):
            pass
    if attempts >= max_attempts:
        return False
    journal[key] = {
        "attempts": attempts + 1,
        "last_attempt_utc": datetime.now(timezone.utc).isoformat(),
        "max_attempts": max_attempts,
    }
    _atomic_json(path, journal)
    return True


def redact(text: str) -> str:
    return _SECRET_RE.sub(lambda match: (match.group(1) or match.group(2) or "") + "[REDACTED]", str(text))


def write_incident(episode_dir: Path, stage: str, segment: str,
                   error: BaseException | str, category: str | None,
                   action: str, status: str, detail: str = "") -> Path:
    """Append a sanitized, auditable repair incident without changing sources."""
    directory = Path(episode_dir) / "self_repair"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "incidents.jsonl"
    error_text = redact(str(error))[:6000]
    signature = hashlib.sha256(
        "\0".join((str(stage), str(segment), str(category or ""), error_text)).encode("utf-8")
    ).hexdigest()
    record = {
        "schema_version": 1,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "stage": str(stage),
        "segment": str(segment),
        "category": category,
        "action": str(action),
        "status": str(status),
        "error": error_text,
        "detail": redact(str(detail))[:2000],
        "signature": signature,
        "source_mutation": False,
        "published_media_mutation": False,
    }
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(record, ensure_ascii=False) + "\n")
    return path


def _failure_text(error: BaseException) -> str:
    output = getattr(error, "output", None)
    return str(error) + ("\n" + str(output) if output else "")


def run_with_recovery(episode_dir: Path, stage: str, run_stage,
                     repair_style=None, sleep_fn=None,
                     max_repairs_per_stage: int = _MAX_RUNTIME_REPAIRS_PER_STAGE,
                     *, repair_background=None, recycle_tts=None):
    """Resume after allowlisted failures without changing source or verification gates."""
    prior = []
    seen = {}
    wait = sleep_fn or time.sleep

    def incident(segment, error, category, action, status, detail=""):
        try:
            path = write_incident(episode_dir, stage, segment, error, category, action, status, detail)
            return str(path)
        except OSError as exc:
            print(f"[SELF-REPAIR] could not write incident journal: {exc}", flush=True)
            return "incident journal unavailable"

    while True:
        try:
            result = run_stage()
        except Exception as error:
            evidence = _failure_text(error)
            category = classify_failure(evidence, stage)
            target = extract_style_target(evidence) if category == "style_manifest" else None
            segment = target[0] if target else "__stage__"
            key = f"{target[0]}:paragraph_{target[1]}" if target else "__stage__"
            budget = 1 if category in {"style_manifest", "background_plan"} else 2
            if not category or len(prior) >= max_repairs_per_stage or seen.get((category, key), 0) >= budget:
                reason = "no safe automatic repair" if not category else "bounded recovery attempts exhausted"
                status = "unclassified_stop" if not category else "stage_repair_cap_reached"
                path = incident(segment, evidence, category, reason, status)
                print(f"[BLOCKED] {stage}: {reason}; resume files kept; {path}", flush=True)
                raise
            if not claim_repair_attempt(episode_dir, stage, key, category, budget,
                                        cooldown_seconds=_COOLDOWN_SECONDS):
                path = incident(segment, evidence, category, "retry cooldown active", "repair_budget_exhausted")
                print(f"[BLOCKED] {stage}: recovery budget used recently; resume files kept; {path}", flush=True)
                raise
            attempt = seen.get((category, key), 0) + 1
            seen[category, key] = attempt
            print(f"[SELF-REPAIR] {stage}: {category}, {key}; attempt {attempt}/{budget}", flush=True)
            action = "retry the same stage from verified artifacts"
            try:
                if category == "style_manifest" and repair_style is not None:
                    if _style_repair_disabled():
                        # Joe's rule: never restyle to satisfy the gate. Keep the
                        # existing classifications (gaps already filled neutral)
                        # and let the stage retry from verified artifacts.
                        detail = "style restyling disabled (DRS_SKIP_STYLE_VERIFY=1); existing classifications kept"
                    else:
                        detail = str(repair_style(target) or "style records reconciled")
                elif category == "background_plan" and repair_background is not None:
                    detail = str(repair_background() or "background plan repaired")
                elif category in {"style_manifest", "background_plan"}:
                    raise RuntimeError(f"no repair callback for {category}")
                else:
                    if category == "transient_tts" and recycle_tts is not None:
                        # Take down only the stack owned by this DRS session.
                        # Restart is demand-driven by the normal stage entry.
                        recycle_tts()
                    delay = (8, 25)[attempt - 1]
                    wait(delay)
                    detail = f"waited {delay}s, preserving existing artifacts"
            except Exception as repair_error:
                path = incident(segment, evidence, category, action, "repair_failed", _failure_text(repair_error))
                print(f"[BLOCKED] {stage}: repair failed; resume files kept; {path}", flush=True)
                raise RuntimeError(f"{stage} self-repair failed ({category}): {repair_error}") from repair_error
            prior.append((segment, evidence, category, action, detail))
            incident(segment, evidence, category, action, "retrying", detail)
            continue
        for segment, evidence, category, action, detail in prior:
            incident(segment, evidence, category, action, "recovered", detail)
        if prior:
            print(f"[SELF-REPAIR] {stage} recovered and passed after {len(prior)} repair attempt(s)", flush=True)
        return result
