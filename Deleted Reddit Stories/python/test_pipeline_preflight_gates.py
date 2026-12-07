"""Regression gates proving scrape-only can run with Higgs stopped."""
from __future__ import annotations
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
from master_episode_pipeline import _needs_tts_engine_preflight, _source_quote_occurrences


def args(**overrides):
    values = dict(scrape_only=False, segment=None, reddit_url=None,
                  use_local_sources=False, titles_json=None, generate_prompt=None,
                  transition_summaries=None, comments=False, full=False,
                  prepare_assets=False)
    values.update(overrides)
    return SimpleNamespace(**values)


class TtsPreflightContracts(unittest.TestCase):
    def test_scrape_only_reddit_ingest_does_not_require_breeze(self):
        self.assertFalse(_needs_tts_engine_preflight(
            args(scrape_only=True, reddit_url=["https://reddit.example/post"])))

    def test_actual_tts_stages_still_require_breeze(self):
        self.assertTrue(_needs_tts_engine_preflight(args(prepare_assets=True)))
        self.assertTrue(_needs_tts_engine_preflight(args(segment=["story_01=x,y"])))

    def test_thumbnail_analysis_does_not_require_breeze(self):
        self.assertFalse(_needs_tts_engine_preflight(args()))


class QuoteGateContracts(unittest.TestCase):
    def test_whitespace_only_quotes_are_excluded_without_renumbering_following_quotes(self):
        self.assertEqual(_source_quote_occurrences('"   " "I heard you."'),
                         [(2, "I heard you.")])


if __name__ == "__main__":
    unittest.main(verbosity=2)
