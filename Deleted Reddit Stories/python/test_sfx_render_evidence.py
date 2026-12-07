"""Regression tests for persisted SFX track and hit-point evidence."""
from __future__ import annotations
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import render_episode_chunked as renderer


class SfxRenderEvidenceTests(unittest.TestCase):
    def test_one_shot_hit_measurements_are_persisted_for_the_gate(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            track = work / "track.wav"
            track.touch()
            shot = [{"type": "sfx", "prompt": "door slam"}]
            ambience = [{"type": "ambience", "prompt": "rain", "start_s": 0.0,
                         "end_s": 6.0, "ctx_filter": "lowpass=f=12000:p=2"}]
            reports = [
                {"ok": True, "checked": [{"prompt": "door slam"}], "missing": []},
                {"ok": True, "checked": [{"prompt": "rain"}], "missing": []},
            ]
            hits = {"ok": True, "tolerance_ms": 120, "checked": 1,
                    "off_target_count": 0, "hits": [{"prompt": "door slam"}],
                    "off_target": []}
            with patch.object(renderer.sfx_mix, "verify_track", side_effect=reports), \
                 patch.object(renderer, "duration", return_value=6.0):
                result = renderer._write_sfx_evidence(
                    work, [*shot, *ambience], shot, ambience, track, track, hits, [])
            saved = json.loads((work / "sfx_evidence.json").read_text(encoding="utf-8"))
            self.assertTrue(result["ok"])
            self.assertTrue(saved["hit_points"]["ok"])
            self.assertEqual(saved["hit_points"]["checked"], 1)
            self.assertEqual(saved["levels_db"]["one_shot"], -9.0)
            self.assertEqual(saved["levels_db"]["ambience"], -11.0)
            self.assertEqual(saved["levels_db"]["ambience_ducked"], -12.0)
            self.assertEqual(len(saved["checked"]), 2)

    def test_empty_playable_cue_set_writes_passed_empty_hit_evidence(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            saved = renderer._write_sfx_evidence(work, [], [], [], None, None, None, [])
            disk = json.loads((work / "sfx_evidence.json").read_text(encoding="utf-8"))
            self.assertTrue(saved["ok"])
            self.assertTrue(disk["hit_points"]["ok"])
            self.assertEqual(disk["hit_points"]["checked"], 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
