"""The assembly checklist must defer story FX audits until TTS has run."""
import json
import sys
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).parent))
import master_episode_pipeline as pipeline


def test_incomplete_story_fx_audits_defer_isolation_and_tail_failures(tmp_path):
    (tmp_path / "story_01_transcript.txt").write_text('I heard, "Get out now."', encoding="utf-8")
    (tmp_path / "sound_design.json").write_text(json.dumps({"generator": {"prompt_version": 22}, "stories": {
        "1": {"dialogue_fx": [{"para": 1, "quote_index": 1, "quote": "Get out now.", "preset": "room"}]}
    }}), encoding="utf-8")
    with patch("sound_design_planner.load_plan", return_value=json.loads((tmp_path / "sound_design.json").read_text())), \
         patch("sound_design_planner._stories_present", return_value=[1]), \
         patch("sfx_mix.collect_cues", return_value=[]):
        result = pipeline._sound_design_gate(tmp_path)
    assert result["fx_audio_ok"] is True
    assert result["tail_timeline_ok"] is True
    assert result["evidence"]["dialogue_fx_audits_complete"] is False
    assert "deferred until per-paragraph audio artifacts" in result["evidence"]["note"]
