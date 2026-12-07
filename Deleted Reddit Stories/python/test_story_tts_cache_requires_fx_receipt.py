"""Do not reuse story audio when the required dialogue-FX audit is absent."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import master_episode_pipeline as pipeline


def test_story_audio_cache_requires_fx_receipt_when_sound_design_enabled(tmp_path, monkeypatch):
    monkeypatch.delenv("DRS_DIALOGUE_FX", raising=False)
    monkeypatch.delenv("DRS_SOUND_DESIGN", raising=False)
    (tmp_path / "sound_design.json").write_text(
        '{"stories":{"1":{"dialogue_fx":[{"para":1,"quote":"hello"}]}}}',
        encoding="utf-8")
    assert not pipeline._story_dialogue_fx_receipt_ready(tmp_path, "story_01")
    audit = tmp_path / "tts_paragraphs" / "story_01" / "dialogue_fx_audit.json"
    audit.parent.mkdir(parents=True)
    audit.write_text("{}", encoding="utf-8")
    assert pipeline._story_dialogue_fx_receipt_ready(tmp_path, "story_01")


def test_story_without_planned_fx_keeps_audio_cache_reusable(tmp_path, monkeypatch):
    monkeypatch.delenv("DRS_DIALOGUE_FX", raising=False)
    monkeypatch.delenv("DRS_SOUND_DESIGN", raising=False)
    (tmp_path / "sound_design.json").write_text(
        '{"stories":{"2":{"dialogue_fx":[]}}}', encoding="utf-8")
    assert pipeline._story_dialogue_fx_receipt_ready(tmp_path, "story_02")


def test_non_story_or_feature_off_audio_cache_does_not_require_fx_receipt(tmp_path, monkeypatch):
    assert pipeline._story_dialogue_fx_receipt_ready(tmp_path, "intro")
    monkeypatch.setenv("DRS_SOUND_DESIGN", "0")
    assert pipeline._story_dialogue_fx_receipt_ready(tmp_path, "story_01")
