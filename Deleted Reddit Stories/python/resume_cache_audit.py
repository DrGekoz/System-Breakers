"""Programmatic-only DRS resume cache validation. Never starts or calls an LLM/TTS server."""
from __future__ import annotations
import hashlib, json, os, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SYS = ROOT.parent
SYNCTOON = SYS / "synctoon" / "core"
for p in (str(ROOT / "python"), str(SYS), str(SYNCTOON), str(ROOT / "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)
# Synctoon has a package named `utils`; keep its core path ahead of the DRS tools
# directory, which may expose an unrelated top-level `utils` module.
if str(SYNCTOON) in sys.path:
    sys.path.remove(str(SYNCTOON))
sys.path.insert(0, str(SYNCTOON))


def _read(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None


def _package_current(ep: Path, extended_outro: bool, confession: bool) -> tuple[bool, str]:
    import make_episode_packaging as packaging
    cfg_path, titles_path = ep / "narrative_config.json", ep / "titles.json"
    cfg, titles = _read(cfg_path), _read(titles_path)
    if not isinstance(cfg, dict) or not isinstance(titles, dict):
        return False, "narrative packaging files missing/invalid"
    meta = _read(ep / "description_meta.json") or {}
    if not str(meta.get("title") or "").strip():
        return False, "episode title missing"
    try:
        stories = packaging.load_stories(ep)
        source_mode = str(meta.get("source_mode") or "linked-real")
        options = {
            "confession": confession,
            "subscriber_goal": 0,
            "goal_timeframe": "the end of the year",
            "extended_outro": extended_outro,
            "episode_seconds": 0.0,
            "theme": packaging.episode_theme_for(ep),
            "growth_rules_version": 1,
        }
        expected = packaging._packaging_fingerprint(stories, source_mode, options)
        if cfg.get("source_fingerprint") != expected:
            return False, "packaging source fingerprint stale"
        if titles.get("titles") != [s.get("title", "") for s in stories]:
            return False, "titles.json does not match current story sources"
    except Exception as exc:
        return False, f"packaging audit error: {type(exc).__name__}: {exc}"
    return True, "packaging/title inputs and fingerprint match"


def _prepare_current(ep: Path) -> tuple[bool, str]:
    from narrative_tts_reuse import validate_prepared_narrative_tts
    cfg = _read(ep / "narrative_config.json")
    if not isinstance(cfg, dict):
        return False, "narrative_config.json missing/invalid"
    items = [("intro", cfg.get("intro", "")), ("outro", cfg.get("outro", ""))]
    thoughts = cfg.get("personal_thoughts", cfg.get("personal_thought"))
    if isinstance(thoughts, str) and thoughts.strip():
        items.append(("personal_thought_01", thoughts))
    elif isinstance(thoughts, list):
        items.extend((f"personal_thought_{i:02d}", str(t)) for i, t in enumerate(thoughts, 1) if str(t).strip())
    for i, tr in enumerate(cfg.get("transitions", []), 1):
        text = str(tr if isinstance(tr, str) else tr.get("text", "")).strip()
        if text:
            items.append((f"transition_{i:02d}", text))
    if not items or not str(items[0][1]).strip() or not str(items[1][1]).strip():
        return False, "intro/outro source text missing"
    for stem, _ in items:
        if stem.startswith("transition_"):
            transcript = ep / "transitions" / f"{stem}_transcript.txt"
            audio = ep / "transitions" / f"{stem}_authoritative.wav"
        else:
            transcript = ep / f"{stem}_transcript.txt"
            audio = ep / f"{stem}_authoritative.wav"
        if not transcript.is_file() or not audio.is_file():
            return False, f"{stem}: transcript/audio missing"
        ok, why = validate_prepared_narrative_tts(ep, stem, transcript, audio)
        if not ok:
            return False, f"{stem}: {why}"
    return True, "all narrative TTS receipts and WAVs validate locally"


def _sound_current(ep: Path) -> tuple[bool, str]:
    try:
        import sound_design_planner as sdp
        plan = sdp.load_plan(ep)
        if not isinstance(plan, dict):
            return False, "sound_design.json missing/invalid"
        if int((plan.get("generator") or {}).get("prompt_version") or 0) != sdp.PROMPT_VERSION:
            return False, "sound-design prompt version changed"
        stories = sorted(ep.glob("story_*_transcript.txt"))
        for transcript in stories:
            m = __import__("re").search(r"story_(\d+)_transcript", transcript.stem)
            if not m:
                continue
            n = int(m.group(1)); paragraphs = sdp._story_paragraphs(ep, n)
            rec = (plan.get("stories") or {}).get(str(n))
            if not paragraphs or not isinstance(rec, dict) or rec.get("text_sha256_16") != sdp._sha16("\n\n".join(paragraphs)):
                return False, f"story {n:02d}: sound-plan source hash stale/missing"
            if not (rec.get("llm", {}).get("ok") or rec.get("dialogue_quote_fill_ok") or sdp.dialogue_coverage_fallbacks_valid_record(rec)):
                return False, f"story {n:02d}: sound-plan record incomplete"
            if rec.get("meta_spans") is None or not sdp.dialogue_coverage_fallbacks_valid_record(rec):
                return False, f"story {n:02d}: sound-plan metadata/coverage incomplete"
        # Existing voice-action sidecars are validated entirely from their source
        # hashes and prompt-version stamps; no model session is entered.
        manifest = _read(ep / "voice_actions_manifest.json")
        if not isinstance(manifest, dict):
            return False, "voice_actions_manifest.json missing/invalid"
        import tag_voice_actions as va
        expected = []
        for transcript in stories:
            m = __import__("re").search(r"story_(\d+)_transcript", transcript.stem)
            if not m:
                continue
            name = transcript.stem.removesuffix("_transcript")
            for index, text in enumerate(va._prepare_paragraphs(ep, int(m.group(1)), transcript, plan), 1):
                if text:
                    expected.append((name, index, text))
        records = {(r.get("story"), int(r.get("paragraph", 0))): r for r in manifest.get("records", []) if isinstance(r, dict)}
        for name, index, text in expected:
            row = records.get((name, index)); path = ep / "voice_actions" / name / f"{index:04d}.json"
            cached = _read(path)
            if not isinstance(row, dict) or not isinstance(cached, dict):
                return False, f"{name}/{index:04d}: voice-action cache missing"
            expected_sha = va._sha(text); prompt_sha = va._voice_action_system_hash(text)
            if (cached.get("source_sha256") != expected_sha or cached.get("system_prompt_sha256") != prompt_sha
                    or cached.get("system_prompt_version") != va.PROMPT_SCHEMA_VERSION
                    or row.get("source_sha256") != expected_sha or row.get("system_prompt_sha256") != prompt_sha):
                return False, f"{name}/{index:04d}: voice-action cache hash/version stale"
        if not os.environ.get("DRS_SKIP_STYLE_VERIFY", "").strip().lower() in {"1", "true", "yes", "on"}:
            import tts_style_stage as styles
            styles.verify_manifest(ep)
        else:
            print("[audit] style manifest verification skipped (DRS_SKIP_STYLE_VERIFY=1); "
                  "existing classifications kept, unclassified paragraphs speak neutral", flush=True)
        import background_planner as backgrounds
        names = [line.split("=", 1)[0] for line in __import__("run_episode")._segments(ep)]
        if backgrounds.enabled():
            backgrounds.verify(ep, names)
        return True, "sound, voice-action, sentence-style and background plans validate locally"
    except Exception as exc:
        return False, f"sound cache audit error: {type(exc).__name__}: {exc}"


def segment_audio_cache_status(ep: Path) -> tuple[bool, str]:
    """Check every scheduled segment WAV using local receipts/ffprobe only."""
    try:
        import run_episode
        import master_episode_pipeline as master
        import tts_client
        from tts_sentence_utils import normalize_tts_text
        from narrative_tts_reuse import is_prepared_narrative_segment, validate_prepared_narrative_tts
        segments = run_episode._segments(Path(ep).resolve())
        if not segments:
            return False, "no scheduled segments"
        style_enabled = __import__("os").environ.get("DRS_TTS_STYLE_INSTRUCTIONS", "1").casefold() not in {"0", "false", "no", "off"}
        for item in segments:
            name, transcript, audio = item.split("=", 1)[0], *item.split("=", 1)[1].split(",", 1)
            transcript, audio = Path(transcript), Path(audio)
            if not transcript.is_file() or not audio.is_file() or audio.stat().st_size < 10_000:
                return False, f"{name}: transcript/audio missing or undersized"
            text = transcript.read_text(encoding="utf-8").strip()
            spoken, _ = normalize_tts_text(text)
            if not spoken.strip():
                return False, f"{name}: normalized transcript empty"
            if is_prepared_narrative_segment(name):
                prepared_ok, why = validate_prepared_narrative_tts(Path(ep), name, transcript, audio)
                if not prepared_ok:
                    return False, f"{name}: prepared narrative receipt stale ({why})"
                tts_client.verify_clip(spoken, audio)
                continue
            if tts_client.is_synctoon_segment(name) and not style_enabled and not tts_client.profile_cache_valid(
                    audio, text, master.VOICE, tts_client.SYNCTOON_DEFAULT_CONTRACT):
                if not _skip_tts_regen():
                    return False, f"{name}: default Synctoon TTS profile receipt stale"
            if style_enabled:
                if name.startswith("title_"):
                    title_no=int(name.split("_",1)[1])
                    receipt_path=Path(ep)/"title_renders"/f"title_{title_no:02d}_norm.receipt.json"
                    receipt=_read(receipt_path) or {}
                    digest=hashlib.sha256(audio.read_bytes()).hexdigest()
                    if (receipt.get("source_sha256")!=digest
                            or not receipt.get("normalized_sha256")):
                        if not _skip_tts_regen():
                            return False, f"{name}: title normalization receipt stale"
                else:
                    if not master.styled_segment_receipt_matches(Path(ep), name, audio, master.VOICE):
                        # DRS_SKIP_TTS_REGEN=1: the audio already exists and passes
                        # verify_clip below; a stale style receipt alone must not
                        # trigger a whole-episode re-voice.
                        if not _skip_tts_regen():
                            return False, f"{name}: TTS style/audio receipt stale"
            tts_client.verify_clip(spoken, audio)
        return True, f"{len(segments)} segment WAVs validate by local hashes/profile/ffprobe"
    except Exception as exc:
        return False, f"segment audio audit error: {type(exc).__name__}: {exc}"


def synctoon_core_reuse_status(ep: Path, segment_name: str | None = None) -> tuple[bool, str]:
    """Validate reusable Synctoon analysis artifacts without launching Gemma.

    If a cache/effects receipt is absent, a transcript/audio-bound alignment,
    output_test, frame map and per-frame CSV are sufficient for a deterministic
    `--skip-core` rebuild of the current frame/effects receipts.
    """
    import csv
    import run_episode
    import tts_client
    ep = Path(ep).resolve()
    checked = 0
    try:
        for item in run_episode._segments(ep):
            name, rest = item.split("=", 1)
            if segment_name and name != segment_name:
                continue
            transcript_s, audio_s = rest.split(",", 1)
            if not tts_client.is_synctoon_segment(name):
                continue
            transcript, audio = Path(transcript_s), Path(audio_s)
            if not transcript.is_file() or not audio.is_file():
                return False, f"{name}: authoritative transcript/audio missing"
            text = transcript.read_text(encoding="utf-8").strip()
            script_hash = hashlib.sha256(transcript.read_bytes()).hexdigest()
            segment_dir = ep / "synctoon" / name
            norm_audio = segment_dir / f"{name}_audio_0db.wav"
            if not norm_audio.is_file() or norm_audio.stat().st_size < 10_000:
                return False, f"{name}: normalized Synctoon audio missing"
            audio_hash = hashlib.sha256(norm_audio.read_bytes()).hexdigest()
            output_test = _read(segment_dir / "synctoon_state" / "output_test.json")
            frame_info = _read(segment_dir / "synctoon_state" / "frameCreationInfo.json")
            alignment_manifest = _read(segment_dir / "synctoon_state" / "alignment_manifest.json")
            alignment = _read(segment_dir / "whisper.alignment.json")
            if not all(isinstance(x, dict) for x in (output_test, frame_info, alignment_manifest, alignment)):
                return False, f"{name}: reusable alignment/frame artifacts missing or invalid"
            if output_test.get("transcript", "").strip() != text or alignment.get("transcript", "").strip() != text:
                return False, f"{name}: saved LLM alignment does not match the current transcript"
            if Path(str(output_test.get("audio") or "")).resolve() != norm_audio.resolve():
                return False, f"{name}: saved analysis references different normalized audio"
            manifest_script = Path(str(alignment_manifest.get("script") or ""))
            manifest_audio = Path(str(alignment_manifest.get("audio") or ""))
            if (manifest_script.resolve() != transcript.resolve()
                    or alignment_manifest.get("script_sha256") != script_hash
                    or manifest_audio.resolve() != norm_audio.resolve()
                    or alignment_manifest.get("audio_sha256") != audio_hash):
                return False, f"{name}: alignment manifest source fingerprint is stale"
            manifest_alignment = Path(str(alignment_manifest.get("alignment") or ""))
            alignment_path = segment_dir / "whisper.alignment.json"
            if manifest_alignment.resolve() != alignment_path.resolve() or alignment_manifest.get("alignment_sha256") != hashlib.sha256(alignment_path.read_bytes()).hexdigest():
                return False, f"{name}: alignment checksum is stale"
            if not isinstance(output_test.get("words"), list) or not output_test["words"]:
                return False, f"{name}: word alignment is empty"
            frame_count = int(output_test.get("TOTAL_VIDEO_FRAMES") or 0)
            frame_keys = frame_info.get("frame_key") or {}
            if frame_count <= 0 or not isinstance(frame_keys, dict) or len(frame_keys) != frame_count:
                return False, f"{name}: frame map does not match the saved alignment"
            if set(frame_keys) != {str(i) for i in range(frame_count)}:
                return False, f"{name}: frame map keys are not a complete 0..N-1 sequence"
            csv_path = segment_dir / "synctoon_state" / "video_frames_info.csv"
            if not csv_path.is_file() or csv_path.stat().st_size < 100:
                return False, f"{name}: per-frame CSV missing"
            with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
                reader = csv.DictReader(handle)
                if not reader.fieldnames or "Frame" not in reader.fieldnames:
                    return False, f"{name}: per-frame CSV schema invalid"
                row_count = 0
                for expected, row in enumerate(reader):
                    if row.get("Frame") != str(expected):
                        return False, f"{name}: per-frame CSV sequence breaks at row {expected}"
                    row_count += 1
                    if row_count > frame_count:
                        return False, f"{name}: per-frame CSV has excess rows"
            if row_count != frame_count:
                return False, f"{name}: per-frame CSV count {row_count} != {frame_count}"
            try:
                if abs(tts_client.duration(norm_audio) - float(alignment_manifest.get("audio_duration_seconds") or 0)) > 0.25:
                    return False, f"{name}: normalized audio duration no longer matches alignment"
            except Exception as exc:
                return False, f"{name}: normalized audio probe failed ({type(exc).__name__})"
            checked += 1
        return (checked > 0, f"{checked} Synctoon core artifact sets validate locally")
    except Exception as exc:
        return False, f"Synctoon core audit failed: {type(exc).__name__}: {exc}"


def all_synctoon_core_reusable(ep: Path) -> bool:
    return synctoon_core_reuse_status(ep)[0]


def all_segment_audio_current(ep: Path) -> bool:
    return segment_audio_cache_status(Path(ep))[0]


def _skip_tts_regen() -> bool:
    """DRS_SKIP_TTS_REGEN=1: accept existing segment audio even when its style
    receipt looks stale, so a finished episode is never re-voiced."""
    return os.environ.get("DRS_SKIP_TTS_REGEN", "").strip().lower() in {"1", "true", "yes", "on"}


def stage_current(stage: str, ep: Path, *, extended_outro: bool = False, confession: bool = False) -> tuple[bool, str]:
    """Return current cache status for expensive model-backed stages using only local Python/files."""
    ep = Path(ep).resolve()
    if stage == "package":
        return _package_current(ep, extended_outro, confession)
    if stage == "prepare":
        return _prepare_current(ep)
    if stage == "sound":
        return _sound_current(ep)
    if stage == "sfx-timeline":
        receipt = _read(ep / "sfx_timeline.json")
        wav = ep / "sfx_timeline.wav"
        final = ep / f"{ep.name}_final.mp4"
        if not isinstance(receipt, dict) or not wav.is_file() or wav.stat().st_size < 5000:
            return False, "SFX timeline audio/receipt missing"
        audio = receipt.get("audio_stream") or {}
        if (receipt.get("ok") is not True or receipt.get("duration_match") is not True
                or receipt.get("matches_final_video") is not True
                or receipt.get("audio_analysis_skipped") is not True
                or receipt.get("cue_presence_verification") != "skipped_by_user_request"
                or int(receipt.get("cues_scheduled", 0)) <= 0
                or audio.get("codec_name") != "pcm_s16le"
                or int(audio.get("sample_rate") or 0) != 48000
                or int(audio.get("channels") or 0) != 2):
            return False, "SFX timeline duration/stream receipt is incomplete"
        if not final.is_file() or final.stat().st_size < 100_000:
            return False, "final video missing; cannot validate the SFX timeline against it"
        try:
            from sfx_timeline_cache import source_fingerprint
            current = source_fingerprint(ep)
        except Exception as exc:
            return False, f"SFX source fingerprint failed: {exc}"
        if not current or receipt.get("source_fingerprint") != current:
            return False, "SFX timeline source fingerprint is stale"
        return True, "standalone SFX WAV, verification receipt, and source fingerprint validate locally"
    if stage == "segments":
        state = _read(ep / "master_pipeline_state.json")
        segs = state.get("segments") if isinstance(state, dict) else None
        if not isinstance(segs, dict) or not segs:
            return False, "segment state missing"
        names = [name for name, rec in segs.items() if isinstance(rec, dict) and rec.get("status") != "skipped_empty"]
        if not names:
            return False, "no completed segments recorded"
        for name in names:
            rec = segs[name]
            if rec.get("status") != "verified":
                return False, f"{name}: state not verified"
            final = Path(rec.get("final") or "")
            if rec.get("synctoon"):
                if not final.is_file() or final.stat().st_size < 100_000:
                    return False, f"{name}: final Synctoon output missing/small"
                try:
                    import master_episode_pipeline as master
                    from synctoon_effect_cache_contract import current_effect_receipt
                    from synctoon_frame_cache_contract import adaptive_cache_receipt_current
                    from utils.geko_frame_cache import FRAME_RENDERER_VERSION
                    base_effects = ep / "synctoon" / name / f"{name}_final_remotion_effects.mp4"
                    if not current_effect_receipt(base_effects, expected_keyword_cues=4 if name == "intro" else 0):
                        return False, f"{name}: FFmpeg effects receipt stale/missing"
                    final_probe = master.probe(final)
                    streams = final_probe.get("streams") or []
                    if not any(row.get("codec_type") == "video" for row in streams) or not any(row.get("codec_type") == "audio" for row in streams):
                        return False, f"{name}: final composite lacks a valid video/audio stream"
                    cache_root = SYNCTOON / "images" / "characters" / "geko" / "frame_cache"
                    if not adaptive_cache_receipt_current(ep / "synctoon" / name, cache_root, FRAME_RENDERER_VERSION):
                        return False, f"{name}: frame-cache receipt stale/missing"
                except Exception as exc:
                    return False, f"{name}: receipt check failed: {exc}"
        final_video = ep / f"{ep.name}_final.mp4"
        if not final_video.is_file() or final_video.stat().st_size < 100_000:
            return False, f"{len(names)} segment outputs are reusable, but the final MP4 is missing; resume final assembly without regenerating segments"
        checklist = _read(ep / "critical_checklist.json")
        manifest = _read(ep / "render_manifest.json")
        state_gates = state.get("gates") if isinstance(state, dict) else {}
        verification = manifest.get("verification") if isinstance(manifest, dict) else {}
        checks = checklist.get("checks") if isinstance(checklist, dict) else {}
        if not isinstance(checks, dict) or checks.get("full_decode") is not True:
            return False, "final MP4 exists but full-decode checklist receipt is missing; resume assembly verification"
        if not isinstance(checklist, dict) or checklist.get("publishable") is not True:
            return False, "final MP4 exists but publishable checklist receipt is not current; resume assembly verification"
        if not isinstance(verification, dict) or verification.get("full_decode") is not True or verification.get("publishable") is not True:
            return False, "final MP4 exists but render-manifest verification receipt is missing; resume assembly verification"
        if not isinstance(state_gates, dict) or state_gates.get("final_verify") is not True:
            return False, "final MP4 exists but master-state final verification receipt is missing; resume assembly verification"
        return True, f"{len(names)} Synctoon outputs, receipts, final MP4, and checklist validate locally"
    return False, "no cache skip rule for stage"
