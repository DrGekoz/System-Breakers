from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import narrative_tts_reuse as reuse
import tts_client
import tts_sentence_utils as tsu
import tts_style_instructions as style_contract


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def put(path: Path, data: bytes = b"verified-audio" * 1200) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def make_prepared(ep: Path, segment: str, transcript_text: str = "A quiet room.") -> dict:
    transcript = ep / f"{segment}_transcript.txt"
    transcript.write_text(transcript_text, encoding="utf-8")
    spoken, _ = tsu.normalize_tts_text(transcript_text)
    transcript.with_name(transcript.stem + "_spoken.txt").write_text(spoken, encoding="utf-8")

    if segment.startswith("transition_"):
        transcript = ep / "transitions" / f"{segment}_transcript.txt"
        transcript.parent.mkdir(parents=True, exist_ok=True)
        transcript.write_text(transcript_text, encoding="utf-8")
        transcript.with_name(transcript.stem + "_spoken.txt").write_text(spoken, encoding="utf-8")
        audio = ep / "transitions" / f"{segment}_authoritative.wav"
    else:
        audio = ep / f"{segment}_authoritative.wav"

    paragraph_dir = audio.parent / f"{audio.stem}_styled_paragraphs"
    paragraph_audio = put(paragraph_dir / "p0001.wav")
    segment_audio = put(audio)

    voice = str((ep / "old-voice-ref.wav").resolve())
    profile = {
        "engine_family": tts_client.EXPECTED_ENGINE_PREFIX,
        "delivery": "default",
        "cfg_scale": 3.5,
        "emotion": False,
        "style_source": "validated sentence instruction",
        "voice": voice,
        "voice_size": 12345,
        "voice_mtime_ns": 987654321,
        "accent_or_dialect_instruction": False,
    }
    fingerprint = "fixture-generation-fingerprint"
    sentence = tsu.split_tts_sentences(spoken)[0]
    sentence_record = {
        "index": 1,
        "text": sentence,
        "style": "Warm, clear delivery.",
        "style_instruction": "Warm, clear delivery.",
        "action": None,
        "action_timing": None,
        "action_instruction": None,
    }
    sentence_fingerprint = reuse.sentence_cache_fingerprint(sentence_record, profile)
    assert sentence_fingerprint
    sentence_audio = put(paragraph_dir / "p0001_styled_sentences" /
                         f"s0001_{sentence_fingerprint[:20]}.wav")
    sentence_record.update({
        "tts_cache_fingerprint": sentence_fingerprint,
        "tts_cache_path": str(sentence_audio.resolve()),
        "tts_cache_sha256": sha(sentence_audio),
    })
    row = {
        "schema_version": 1,
        "prompt_version": style_contract.PROMPT_VERSION,
        "segment": segment,
        "paragraph_index": 1,
        "paragraph_sha256": hashlib.sha256(spoken.strip().encode("utf-8")).hexdigest(),
        "sentences": [sentence_record],
        "merged_paragraph_audio": {
            "path": str(paragraph_audio.resolve()),
            "sha256": sha(paragraph_audio),
            "status": "verified",
        },
        "tts_profile": profile,
        "merged_segment_audio": {
            "path": str(segment_audio.resolve()),
            "sha256": sha(segment_audio),
            "normalized_0dbfs": True,
        },
    }
    manifest_path = ep / "tts_style_manifest.json"
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["records"].append(row)
    else:
        manifest = {
            "schema_version": style_contract.SCHEMA_VERSION,
            "prompt_version": style_contract.PROMPT_VERSION,
            "records": [row],
        }
    manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

    (ep / "tts_style_receipts").mkdir(exist_ok=True)
    style_receipt = {
        "fingerprint": fingerprint,
        "audio_sha256": sha(segment_audio),
        "rendered_audio": str(segment_audio.resolve()),
        "tts_profile": profile,
        "normalization": {
            "verified": True,
            "output": str(segment_audio.resolve()),
            "output_peak_dbfs": 0.0,
        },
    }
    (ep / "tts_style_receipts" / f"{segment}.json").write_text(
        json.dumps(style_receipt), encoding="utf-8")
    tts_receipt = {
        "fingerprint": fingerprint,
        "text_sha256": hashlib.sha256(spoken.strip().encode("utf-8")).hexdigest(),
        "voice": voice,
        "tts_profile": profile,
        "normalization": {
            "verified": True,
            "output": str(segment_audio.resolve()),
            "output_peak_dbfs": 0.0,
        },
    }
    segment_audio.with_suffix(".tts.json").write_text(json.dumps(tts_receipt), encoding="utf-8")
    return {"name": segment, "transcript": transcript, "audio": segment_audio}


class PreparedNarrativeReuseTests(unittest.TestCase):
    def test_prepared_intro_outro_transitions_are_excluded_comments_remain(self):
        with tempfile.TemporaryDirectory() as temp:
            ep = Path(temp)
            segments = [
                make_prepared(ep, "intro"),
                make_prepared(ep, "outro"),
                make_prepared(ep, "transition_01"),
                {"name": "story_01_comments", "transcript": ep / "comments.txt", "audio": ep / "comments.wav"},
            ]
            work, reused = reuse.select_tts_work(ep, segments, require_prepared=True)
            self.assertEqual(reused, ["intro", "outro", "transition_01"])
            self.assertEqual([item["name"] for item in work], ["story_01_comments"])

    def test_voice_change_does_not_invalidate_completed_prepared_tts(self):
        with tempfile.TemporaryDirectory() as temp:
            ep = Path(temp)
            segment = make_prepared(ep, "intro")
            ready, reason = reuse.validate_prepared_narrative_tts(
                ep, "intro", segment["transcript"], segment["audio"])
            self.assertTrue(ready, reason)

    def test_text_change_fails_closed_and_never_reuses_old_audio(self):
        with tempfile.TemporaryDirectory() as temp:
            ep = Path(temp)
            segment = make_prepared(ep, "intro")
            segment["transcript"].write_text("A different room.", encoding="utf-8")
            spoken, _ = tsu.normalize_tts_text("A different room.")
            segment["transcript"].with_name(segment["transcript"].stem + "_spoken.txt").write_text(spoken, encoding="utf-8")
            ready, reason = reuse.validate_prepared_narrative_tts(
                ep, "intro", segment["transcript"], segment["audio"])
            self.assertFalse(ready)
            self.assertIn("different spoken text", reason)
            with self.assertRaisesRegex(RuntimeError, "lacks trusted preparation receipts"):
                reuse.select_tts_work(ep, [segment], require_prepared=True)

    def test_corrupt_cached_sentence_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            ep = Path(temp)
            segment = make_prepared(ep, "outro")
            manifest_path = ep / "tts_style_manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            cache = Path(manifest["records"][0]["sentences"][0]["tts_cache_path"])
            cache.write_bytes(b"corrupted cache")
            ready, reason = reuse.validate_prepared_narrative_tts(
                ep, "outro", segment["transcript"], segment["audio"])
            self.assertFalse(ready)
            self.assertIn("sentence cache", reason)

    def test_style_change_invalidates_sentence_cache_fingerprint(self):
        with tempfile.TemporaryDirectory() as temp:
            ep = Path(temp)
            segment = make_prepared(ep, "intro")
            manifest_path = ep / "tts_style_manifest.json"
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            manifest["records"][0]["sentences"][0]["style_instruction"] = "Different style."
            manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
            ready, reason = reuse.validate_prepared_narrative_tts(
                ep, "intro", segment["transcript"], segment["audio"])
            self.assertFalse(ready)
            self.assertIn("fingerprint is stale", reason)

    def test_explicit_force_allows_prepared_narrative_into_worklist(self):
        with tempfile.TemporaryDirectory() as temp:
            ep = Path(temp)
            segment = make_prepared(ep, "intro")
            work, reused = reuse.select_tts_work(ep, [segment], force=True, require_prepared=True)
            self.assertEqual([item["name"] for item in work], ["intro"])
            self.assertEqual(reused, [])

    def test_missing_prepared_narrative_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp:
            ep = Path(temp)
            missing = {"name": "transition_01", "transcript": ep / "transitions/transition_01_transcript.txt",
                       "audio": ep / "transitions/transition_01_authoritative.wav"}
            with self.assertRaisesRegex(RuntimeError, "main TTS will not regenerate"):
                reuse.select_tts_work(ep, [missing], require_prepared=True)

    def test_verified_prepared_text_wins_over_changed_config_text(self):
        import prepare_narrative_assets
        with tempfile.TemporaryDirectory() as temp:
            ep = Path(temp)
            segment = make_prepared(ep, "intro", "A quiet room.")
            records = prepare_narrative_assets.write_transcripts(
                ep, {"intro": "New config wording."})
            self.assertEqual(segment["transcript"].read_text(encoding="utf-8"), "A quiet room.")
            self.assertEqual(records[0]["text"], "A quiet room.")


if __name__ == "__main__":
    unittest.main()
