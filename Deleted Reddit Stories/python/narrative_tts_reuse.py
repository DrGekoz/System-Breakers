"""Fail-closed reuse checks for separately prepared DRS narrative TTS."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Iterable

import tts_client
import tts_sentence_utils as tsu
import tts_style_instructions as style_contract


def is_prepared_narrative_segment(name: str) -> bool:
    name = str(name)
    return (name in {"intro", "outro"}
            or name.startswith("transition_")
            or name.startswith("personal_thought_"))


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def sentence_cache_fingerprint(sentence_record: dict, profile: dict) -> str | None:
    """Recreate the exact cache key using the voice stat recorded at synthesis."""
    from master_episode_pipeline import _sanitize_tts_sentence, _style_cache_families, _breeze_style_safety_fallback
    source_sentence = str(sentence_record.get("text") or "")
    # Dedicated narrative segments are expected to be action-free. If an action
    # cue exists, do not guess where the old synthesis placed it.
    if not source_sentence or sentence_record.get("action"):
        return None
    sentence = sentence_record.get("tts_cache_runtime_text", source_sentence)
    if not isinstance(sentence, str) or sentence not in {source_sentence, _sanitize_tts_sentence(source_sentence)}:
        return None
    style = _breeze_style_safety_fallback(str(sentence_record.get("style_instruction") or sentence_record.get("style") or ""))
    action_instruction = str(sentence_record.get("action_instruction") or "").strip()
    tag_instruction = tts_client._instruction_for_text(sentence)
    direction = action_instruction or tag_instruction
    if direction and style:
        direction = f"{direction} {style}"
    elif not direction:
        direction = style
    try:
        voice = Path(str(profile["voice"]))
        voice_path = str(voice.resolve())
        voice_size = int(profile["voice_size"])
        voice_mtime_ns = int(profile["voice_mtime_ns"])
        engine_family = str(sentence_record.get("tts_cache_engine_family", profile["engine_family"]))
        if engine_family not in _style_cache_families():
            return None
    except (KeyError, TypeError, ValueError, OSError):
        return None
    payload = json.dumps({
        "sentence": sentence,
        "source_sentence": str(sentence_record.get("text") or ""),
        "action": sentence_record.get("action"),
        "action_timing": sentence_record.get("action_timing"),
        "action_instruction": action_instruction if tag_instruction else "",
        "style_instruction": style,
        "combined_instruction": direction,
        "voice": voice_path,
        "voice_size": voice_size,
        "voice_mtime_ns": voice_mtime_ns,
        "profile": {"delivery": "default", "cfg_scale": 3.5,
                    "emotion": False, "engine_family": engine_family},
    }, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _same_path(value: object, path: Path) -> bool:
    if not isinstance(value, str) or not value.strip():
        return False
    try:
        return Path(value).resolve() == path.resolve()
    except (OSError, ValueError):
        return False


def validate_prepared_narrative_tts(
    episode_dir: Path | str,
    segment: str,
    transcript: Path | str,
    audio: Path | str,
) -> tuple[bool, str]:
    """Validate existing prepared speech without comparing it to today's voice.

    These segments are synthesized in the dedicated narrative-preparation phase.
    Reuse is tied to exact spoken text, the original generation profile, and
    cryptographic receipts for the final segment, paragraph WAVs, and sentence
    WAVs. A later default-voice change must not make the main TTS batch regenerate
    a previously completed intro/outro/transition.
    """
    ep = Path(episode_dir)
    transcript = Path(transcript)
    audio = Path(audio)
    if not is_prepared_narrative_segment(segment):
        return False, "not a separately prepared narrative segment"
    if not transcript.is_file() or not transcript.read_text(encoding="utf-8").strip():
        return False, "transcript missing or empty"
    if not audio.is_file() or audio.stat().st_size < 10000:
        return False, "authoritative audio missing or too small"

    from tts_style_stage import paragraphs_for, sdp
    try:
        paragraphs = [(index, paragraph) for index, paragraph in enumerate(
            paragraphs_for(ep, segment, transcript, sdp.load_plan(ep), cache_only=True), 1) if paragraph]
    except (OSError, ValueError, TypeError, KeyError) as exc:
        return False, f"prepared spoken-text plan unavailable: {exc}"
    if not paragraphs:
        return False, "prepared spoken-text plan is empty"
    spoken = "\n\n".join(paragraph for _, paragraph in paragraphs)
    spoken_path = transcript.with_name(transcript.stem + "_spoken.txt")
    if spoken_path.is_file() and spoken_path.read_text(encoding="utf-8").strip() != spoken:
        return False, "spoken transcript differs from the approved narration plan"

    tts_receipt_path = audio.with_suffix(".tts.json")
    style_receipt_path = ep / "tts_style_receipts" / f"{segment}.json"
    manifest_path = ep / "tts_style_manifest.json"
    for required in (tts_receipt_path, style_receipt_path, manifest_path):
        if not required.is_file():
            return False, f"required receipt missing: {required.name}"
    try:
        tts_receipt = json.loads(tts_receipt_path.read_text(encoding="utf-8"))
        style_receipt = json.loads(style_receipt_path.read_text(encoding="utf-8"))
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return False, f"receipt/manifest JSON is unreadable: {exc}"
    if not all(isinstance(obj, dict) for obj in (tts_receipt, style_receipt, manifest)):
        return False, "receipt/manifest JSON has an invalid structure"

    if manifest.get("schema_version") != style_contract.SCHEMA_VERSION:
        return False, "style manifest schema is stale"
    text_sha = hashlib.sha256(spoken.strip().encode("utf-8")).hexdigest()
    if tts_receipt.get("text_sha256") != text_sha:
        return False, "TTS receipt is for different spoken text"
    profile = tts_receipt.get("tts_profile")
    if not isinstance(profile, dict):
        return False, "TTS profile receipt is missing"
    if not _same_path(tts_receipt.get("voice"), Path(str(profile.get("voice", "")))):
        return False, "TTS receipt voice path disagrees with its profile"
    try:
        profile_valid = (bool(str(profile.get("engine_family") or "").strip())
            and profile.get("delivery") == "default"
            and float(profile.get("cfg_scale", -1)) == 3.5
            and profile.get("emotion") is False
            and profile.get("style_source") == "validated sentence instruction"
            and profile.get("accent_or_dialect_instruction") is False
            and bool(profile.get("voice"))
            and int(profile.get("voice_size", 0)) > 0
            and int(profile.get("voice_mtime_ns", 0)) > 0)
    except (TypeError, ValueError):
        profile_valid = False
    if not profile_valid:
        return False, "stored TTS profile does not match the approved styled-narrative contract"
    if style_receipt.get("tts_profile") != profile:
        return False, "style and TTS receipts disagree on the generation profile"
    fingerprint = tts_receipt.get("fingerprint")
    if not fingerprint or style_receipt.get("fingerprint") != fingerprint:
        return False, "style and TTS receipts disagree on the prepared style fingerprint"

    audio_sha = _sha(audio)
    if style_receipt.get("audio_sha256") != audio_sha:
        return False, "authoritative audio checksum does not match its style receipt"
    if not _same_path(style_receipt.get("rendered_audio"), audio):
        return False, "style receipt names a different authoritative audio file"
    for receipt, key in ((tts_receipt, "normalization"), (style_receipt, "normalization")):
        normalization = receipt.get(key) or {}
        try:
            peak_dbfs = float(normalization.get("output_peak_dbfs", -999))
        except (AttributeError, TypeError, ValueError):
            return False, "normalization receipt is malformed"
        if (not isinstance(normalization, dict) or normalization.get("verified") is not True
                or not _same_path(normalization.get("output"), audio)
                or abs(peak_dbfs) > 0.1):
            return False, "normalization receipt is missing, stale, or not verified at 0 dBFS"

    manifest_records = manifest.get("records")
    if not isinstance(manifest_records, list):
        return False, "style manifest records are missing or malformed"
    records = [row for row in manifest_records
               if isinstance(row, dict) and row.get("segment") == segment]
    try:
        by_index = {int(row.get("paragraph_index", 0)): row for row in records}
    except (TypeError, ValueError):
        return False, "style manifest paragraph index is malformed"
    if len(records) != len(by_index) or set(by_index) != {index for index, _ in paragraphs}:
        return False, "style manifest does not exactly cover the prepared paragraphs"

    for index, paragraph in paragraphs:
        row = by_index[index]
        if row.get("paragraph_sha256") != hashlib.sha256(paragraph.encode("utf-8")).hexdigest():
            return False, f"style manifest source hash is stale for paragraph {index}"
        sentences = row.get("sentences") or []
        if (not isinstance(sentences, list) or not all(isinstance(item, dict) for item in sentences)
                or [item.get("text") for item in sentences] != tsu.split_tts_sentences(paragraph)):
            return False, f"style sentence rows are stale for paragraph {index}"
        if any(not str(item.get("style_instruction") or item.get("style") or "").strip()
               for item in sentences):
            return False, f"style instruction is missing for paragraph {index}"
        paragraph_audio = row.get("merged_paragraph_audio") or {}
        if not isinstance(paragraph_audio, dict):
            return False, f"styled paragraph receipt is malformed for paragraph {index}"
        paragraph_path = Path(str(paragraph_audio.get("path", "")))
        if (not paragraph_path.is_file()
                or paragraph_audio.get("status") not in {"verified", "paragraph_merged"}
                or paragraph_audio.get("sha256") != _sha(paragraph_path)):
            return False, f"styled paragraph audio is absent or corrupt for paragraph {index}"
        if row.get("tts_profile") != profile:
            return False, f"paragraph TTS profile disagrees for paragraph {index}"
        for sentence_index, item in enumerate(sentences, 1):
            sentence_path = Path(str(item.get("tts_cache_path", "")))
            sentence_sha = item.get("tts_cache_sha256")
            expected_fingerprint = sentence_cache_fingerprint(item, profile)
            recorded_fingerprint = str(item.get("tts_cache_fingerprint") or "")
            if (expected_fingerprint is None or expected_fingerprint != recorded_fingerprint
                    or not sentence_path.stem.endswith(recorded_fingerprint[:20])):
                return False, (f"styled sentence cache fingerprint is stale for "
                               f"paragraph {index}, sentence {sentence_index}")
            if (not sentence_path.is_file() or not sentence_sha
                    or sentence_sha != _sha(sentence_path)):
                return False, (f"styled sentence cache is absent or corrupt for "
                               f"paragraph {index}, sentence {sentence_index}")

        segment_audio = row.get("merged_segment_audio") or {}
        if not isinstance(segment_audio, dict):
            return False, "manifest segment audio receipt is malformed"
        if (not _same_path(segment_audio.get("path"), audio)
                or segment_audio.get("sha256") != audio_sha
                or segment_audio.get("normalized_0dbfs") is not True):
            return False, f"manifest does not verify the prepared segment audio for paragraph {index}"

    return True, "verified prepared styled TTS and all paragraph/sentence artifacts"


def select_tts_work(
    episode_dir: Path | str,
    segments: Iterable[dict],
    *,
    force: bool = False,
    require_prepared: bool = False,
) -> tuple[list[dict], list[str]]:
    """Keep prepared narratives out of main TTS; leave unfinished comments in."""
    ep = Path(episode_dir)
    work = []
    reused = []
    for segment in segments:
        name = str(segment["name"])
        if is_prepared_narrative_segment(name) and not force:
            transcript_path = Path(segment["transcript"])
            audio_path = Path(segment["audio"])
            ready, reason = validate_prepared_narrative_tts(
                ep, name, transcript_path, audio_path)
            if ready:
                reused.append(name)
                continue
            if require_prepared and not audio_path.is_file() and not (segment.get("title_audio_verified") or segment.get("resume_recovery")):
                raise RuntimeError(
                    f"prepared narrative {name} is incomplete; main TTS will not regenerate it: {reason}")
            if require_prepared and audio_path.is_file() and not (segment.get("resume_recovery") or segment.get("title_audio_verified")):
                raise RuntimeError(
                    f"prepared narrative {name} exists but lacks trusted preparation receipts; refusing silent reuse")
            # Recovery is allowed only when the caller explicitly marks the segment.
        work.append(segment)
    return work, reused
