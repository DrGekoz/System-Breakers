from __future__ import annotations

from pathlib import Path
from unittest.mock import patch
import os
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import run_episode
import master_episode_pipeline as master


def test_segment_stage_does_not_repeat_narrative_preparation():
    captured = {}
    segment = "intro=episodes/episode_028/intro_transcript.txt,episodes/episode_028/intro_authoritative.wav"

    def fake_run(command, label):
        captured["command"] = list(command)
        captured["label"] = label

    with patch.object(run_episode, "_segments", return_value=[segment]), \
         patch.object(run_episode, "run", side_effect=fake_run), \
         patch.dict(os.environ, {"DRS_BACKGROUND_PLAN": "0"}):
        run_episode.stage_segments(Path("episodes/episode_028"))

    command = captured["command"]
    assert captured["label"] == "segments"
    assert "--prepare-assets" not in command
    assert "--segment" in command
    assert segment in command
    assert "--assemble" in command


def test_prepared_narrative_audio_reuses_its_own_receipt_without_current_profile_replan():
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        ep = Path(td)
        transcript = ep / "intro_transcript.txt"
        audio = ep / "intro_authoritative.wav"
        transcript.write_text("Prepared intro text.", encoding="utf-8")
        audio.write_bytes(b"x" * 20_000)
        with patch.object(master, "_canonicalize_transcript_file", return_value=False), \
             patch("narrative_tts_reuse.is_prepared_narrative_segment", return_value=True), \
             patch("narrative_tts_reuse.validate_prepared_narrative_tts", return_value=(True, "valid")), \
             patch.object(master, "tts_style_segment_fingerprint", side_effect=AssertionError("must not compare prepared audio to the current profile")), \
             patch.object(master, "paragraph_merged_tts", side_effect=AssertionError("must not call Higgs synthesis")):
            assert master.ensure_segment_audio(ep, {"name": "intro", "transcript": transcript,
                                                    "audio": audio}, force=False) is True
