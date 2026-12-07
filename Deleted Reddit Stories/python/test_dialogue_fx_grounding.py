"""Regression tests for grounded DialogueFX and source-only action foley."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sound_design_planner as sdp


class DialogueFXGroundingTests(unittest.TestCase):
    def test_meta_candidates_have_stable_ids_for_chunked_prompt(self):
        rows = sdp._collect_candidates(["First *Creak.* then *Bang.*"])
        self.assertGreaterEqual(len(rows), 2)
        self.assertEqual([r["id"] for r in rows], list(range(1, len(rows) + 1)))

    def test_speaker_requires_explicit_attribution_to_this_quote(self):
        self.assertTrue(sdp._speaker_is_explicitly_attributed(
            "Henry", 'Inside the room, Henry said, "We should leave."',
            "We should leave."))
        self.assertTrue(sdp._speaker_is_explicitly_attributed(
            "Henry", '"We should leave," Henry replied.', "We should leave,"))
        self.assertFalse(sdp._speaker_is_explicitly_attributed(
            "Henry", 'Henry was standing nearby. "We should leave."',
            "We should leave."))
        self.assertFalse(sdp._speaker_is_explicitly_attributed(
            "he", '"We should leave," he replied.', "We should leave,"))

    def test_location_requires_exact_paragraph_evidence_and_attributed_speaker(self):
        paragraph = 'Inside the room, Henry said, "We should leave."'
        raw = {"dialogue": [{
            "para": 1, "quote_index": 1, "quote": "We should leave.",
            "location": "room", "preset": "room",
            "location_evidence": "Inside the room", "speaker": "Henry",
            "intensity": 0.6,
        }]}
        valid = sdp._validate_story_plan(raw, [paragraph], [])
        self.assertEqual(valid["dialogue"][0]["location_evidence"], "Inside the room")
        self.assertEqual(valid["dialogue"][0]["speaker"], "Henry")
        self.assertEqual(valid["dialogue"][0]["location_resolution"],
                         "location_evidence_in_paragraph")

        unsupported = {"dialogue": [{
            **raw["dialogue"][0], "location_evidence": "in the basement"
        }]}
        rejected = sdp._validate_story_plan(unsupported, [paragraph], [])
        self.assertIsNone(rejected["dialogue"][0]["location_evidence"])
        self.assertEqual(rejected["dialogue"][0]["speaker"], "Henry")
        self.assertEqual(rejected["dialogue"][0]["location_resolution"],
                         "default_room_no_prior_location")

    def test_nonexact_action_sfx_needs_strong_approved_clap_match(self):
        with mock.patch("pathlib.Path.is_file", return_value=True), \
             mock.patch("sfx_library.is_approved_source_path", return_value=True):
            self.assertTrue(sdp._action_source_is_relevant({
                "source": "torrent", "path": "approved.wav"}))
            self.assertFalse(sdp._action_source_is_relevant({
                "source": "torrent", "path": "approved.wav",
                "clap_match": {"score": 0.61, "semantic_overlap": 0.0}}))
            self.assertTrue(sdp._action_source_is_relevant({
                "source": "torrent", "path": "approved.wav",
                "clap_match": {"score": 0.66, "semantic_overlap": 0.0}}))
            self.assertTrue(sdp._action_source_is_relevant({
                "source": "torrent", "path": "approved.wav",
                "clap_match": {"score": 0.3, "semantic_overlap": 0.25}}))
            self.assertFalse(sdp._action_source_is_relevant({
                "source": "audiogen", "path": "approved.wav"}))


if __name__ == "__main__":
    unittest.main(verbosity=2)
