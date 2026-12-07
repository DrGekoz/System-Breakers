"""Regression contracts for one-GPU stage classification."""
from __future__ import annotations
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import gpu_lock
import run_episode


class GpuStageContracts(unittest.TestCase):
    def test_llm_and_tts_stages_are_disjoint(self):
        lm = gpu_lock.stages_needing("lm")
        breeze = gpu_lock.stages_needing("breeze")
        self.assertTrue({"scrape", "package", "thumbnail"} <= lm)
        self.assertTrue({"prepare", "segments"} <= breeze)
        self.assertIn("sound", lm)
        self.assertNotIn("sound", breeze)
        self.assertFalse(lm & breeze)
        self.assertEqual(gpu_lock.kind_for("prepare"), "breeze")

    def test_ambiguous_stage_fails_closed(self):
        with patch.object(gpu_lock, "kind_for", return_value="mixed"):
            with self.assertRaisesRegex(RuntimeError, "mixes LLM and TTS"):
                run_episode._gpu("ambiguous-stage")


if __name__ == "__main__":
    unittest.main(verbosity=2)
