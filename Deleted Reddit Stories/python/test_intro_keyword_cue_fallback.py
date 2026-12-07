"""Intro keyword cue selection when the configured words no longer match."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import render_synctoon_video_background as intro_renderer


def _write_alignment(ep: Path, words):
    path = ep / "whisper.alignment.json"
    path.write_text(json.dumps({"words": [
        {"word": word, "start": 0.5 + i, "end": 0.8 + i} for i, word in enumerate(words)
    ]}), encoding="utf-8")
    return path


def _write_config(ep: Path, keywords):
    (ep / "narrative_config.json").write_text(
        json.dumps({"intro_keyword_cues": {"keywords": keywords}}), encoding="utf-8")


class IntroKeywordCueSelectionTests(unittest.TestCase):
    def test_missing_config_falls_back_to_spoken_hook_words(self):
        with tempfile.TemporaryDirectory() as td:
            ep = Path(td)
            _write_config(ep, [])
            words = ["welcome", "back", "unsettling", "journey", "disturbing",
                     "grim", "shocking", "stories"]
            alignment = _write_alignment(ep, words)
            timing = json.loads(intro_renderer._align_intro_keyword_cues(
                ep, alignment).read_text(encoding="utf-8"))
        self.assertEqual([c["text"] for c in timing["cues"]],
                         ["UNSETTLING", "DISTURBING", "GRIM", "SHOCKING"])
        self.assertEqual(timing["sound_effects"]["cue_count"], 4)
        self.assertEqual(timing["sound_effects"]["event_count"], 8)

    def test_configured_words_win_when_still_spoken(self):
        with tempfile.TemporaryDirectory() as td:
            ep = Path(td)
            configured = ["terror", "bloodshed", "trapped", "revenge"]
            _write_config(ep, configured)
            alignment = _write_alignment(ep, ["we", *configured, "tonight"])
            timing = json.loads(intro_renderer._align_intro_keyword_cues(
                ep, alignment).read_text(encoding="utf-8"))
        self.assertEqual([c["text"] for c in timing["cues"]],
                         [w.upper() for w in configured])

    def test_fewer_than_four_spoken_candidates_still_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            ep = Path(td)
            _write_config(ep, [])
            alignment = _write_alignment(ep, ["welcome", "back", "unsettling", "tonight"])
            with self.assertRaises(RuntimeError):
                intro_renderer._align_intro_keyword_cues(ep, alignment)


if __name__ == "__main__":
    unittest.main()
