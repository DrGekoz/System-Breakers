from pathlib import Path
from unittest.mock import patch
import importlib

import sfx_plan_repair


def test_planner_defaults_to_zero_ambience_and_only_enables_explicitly(monkeypatch):
    monkeypatch.delenv("DRS_AMBIENCE_ENABLED", raising=False)
    import sound_design_planner
    importlib.reload(sound_design_planner)
    assert sound_design_planner.MAX_AMBIENCE_PER_STORY == 0

    monkeypatch.setenv("DRS_AMBIENCE_ENABLED", "1")
    importlib.reload(sound_design_planner)
    assert sound_design_planner.MAX_AMBIENCE_PER_STORY == 8

    monkeypatch.delenv("DRS_AMBIENCE_ENABLED", raising=False)
    importlib.reload(sound_design_planner)
    assert sound_design_planner.MAX_AMBIENCE_PER_STORY == 0


def test_sanitize_omits_all_ambience_beds_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("DRS_AMBIENCE_ENABLED", raising=False)
    plan = {
        "episode": 30,
        "stories": {
            "1": {
                "sfx": [],
                "ambience": [{"prompt": "quiet apartment room tone"}],
            }
        },
    }
    repaired, audit = sfx_plan_repair.sanitize(plan, [], Path(tmp_path))
    assert repaired["stories"]["1"]["ambience"] == []
    assert audit["summary"]["ambience_kept"] == 0
    assert any(row.get("reason") == "ambience_disabled_by_production_policy" for row in audit["omitted"])


def test_sanitize_rejects_horse_snort_as_human_laughter(tmp_path):
    plan = {
        "episode": 30,
        "stories": {
            "1": {
                "sfx": [{"para": 1, "prompt": "laughter", "anchor": "laugh"}],
                "ambience": [],
            }
        },
    }
    timeline = [{
        "kind": "story_card", "story": 1, "para_start": 1, "para_end": 1,
        "audio": "001.wav", "word_timings": [{"word": "laugh", "start": 0.4}],
    }]
    horse_snort = Path("Ghosthack-MFW_Horse_Vocal Snort 01.wav")
    with patch.object(sfx_plan_repair.sfx_mix, "_resolve_sound", return_value={
        "path": str(horse_snort), "source": "torrent", "prompt": "laughter",
    }), patch.object(sfx_plan_repair.sfx_mix, "_approved_path_for_kind", return_value=True):
        repaired, audit = sfx_plan_repair.sanitize(plan, timeline, Path(tmp_path))
    assert repaired["stories"]["1"]["sfx"] == []
    assert any(row.get("reason") == "semantic_filename_mismatch" for row in audit["omitted"])
