"""Regression tests for the DRS final-render audio-layer level contract."""
from __future__ import annotations
import json
import tempfile
import unittest
from pathlib import Path

import render_episode_chunked as renderer


class FinalAudioLayerContractTests(unittest.TestCase):
    def test_fixed_layer_targets(self):
        self.assertEqual(renderer.VOICE_LAYER_DB, 0.0)
        self.assertEqual(renderer.ONE_SHOT_LAYER_DB, -9.0)
        self.assertEqual(renderer.AMBIENCE_LAYER_DB, -11.0)
        self.assertEqual(renderer.MUSIC_DUCKED_DB, -14.0)
        self.assertEqual(float(renderer.MUSIC_DB), -13.0)
        self.assertAlmostEqual(renderer.SFX_DUCK_RATIO, 1.052632, places=6)
        self.assertAlmostEqual(renderer.AMBIENCE_DUCK_RATIO, 1.052632, places=6)
        self.assertAlmostEqual(renderer.DUCK_RATIO, 1.052632, places=6)

    def test_filter_normalizes_then_applies_each_layer_gain(self):
        graph = renderer._build_final_audio_filter(
            voice_norm_gain=12.0, music_norm_gain=6.0, total_seconds=24.0,
            sfx_norm_gain=4.0, ambience_norm_gain=10.0)
        self.assertIn("volume=12.000000dB,asplit=4", graph)  # voice -> 0 dBFS
        self.assertIn("volume=-7.000000dB", graph)  # music norm+gain 6 + base -13 = -7
        self.assertIn("volume=-5.000000dB", graph)  # SFX norm+gain 4 + layer -9 = -5
        self.assertIn("volume=-1.000000dB", graph)  # ambience norm+gain 10 + layer -11 = -1
        self.assertIn("ratio=1.052632", graph)  # 1 dB voice duck for all three beds
        self.assertIn("afade=t=in:st=0:d=5", graph)
        self.assertIn("afade=t=out:st=19.000:d=5", graph)
        self.assertIn("amix=inputs=4", graph)
        self.assertIn("sidechaincompress", graph)
        self.assertIn("alimiter=limit=0dB", graph)

    def test_two_layer_graph_omits_absent_sfx_and_ambience(self):
        graph = renderer._build_final_audio_filter(-3.0, 9.0, 12.0)
        self.assertIn("asplit=2[mc][am]", graph)
        self.assertNotIn("[sfx0]", graph)
        self.assertNotIn("[amb0]", graph)
        self.assertIn("volume=-4.000000dB", graph)  # music +9 normalizer -13

    def test_written_evidence_contains_exact_levels_and_tagged_voice_contract(self):
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            normalization = {
                "voice": {"present": True, "source_peak_dbfs": -6.0,
                          "target_peak_dbfs": 0.0, "normalization_gain_db": 6.0,
                          "applied_in_final_filter": True,
                          "includes_expression_tag_and_instruction_tts": True},
                "music": {"present": True, "source_peak_dbfs": -12.0,
                          "target_peak_dbfs": 0.0, "normalization_gain_db": 12.0,
                          "applied_in_final_filter": True},
            }
            layers = renderer._write_final_layer_evidence(work, normalization)
            self.assertEqual(layers["contract_version"], 2)
            self.assertEqual(layers["levels_db"], {
                "voice": 0.0, "one_shot": -9.0, "one_shot_ducked": -10.0,
                "ambience": -11.0, "ambience_ducked": -12.0,
                "music": -13.0, "music_ducked": -14.0})
            self.assertEqual(layers["ducking"]["target_db_under_voice"], {
                "one_shot": -10.0, "ambience": -12.0, "music": -14.0})
            self.assertTrue(layers["expression_tag_instruction_tts_routes_to_voice_layer"])
            self.assertFalse(layers["source_files_modified"])
            disk = json.loads((work / "audio_layer_levels.json").read_text(encoding="utf-8"))
            self.assertEqual(disk, layers)


if __name__ == "__main__":
    unittest.main()
