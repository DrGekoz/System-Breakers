"""story_content_gate JSON-object retry behaviour."""
import sys
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import story_content_gate as scg


PROSE = ("The user wants me to audit a provided Reddit post for narrative "
         "eligibility based on a specific set of criteria.")
GOOD = ('{"is_story": true, "category": "confession", "reason": "recounts events", '
        '"story_identity": "Night Shift", "part_number": null, "series_key": ""}')


class ClassifyJsonRetryTests(unittest.TestCase):
    def test_prose_reply_then_strict_retry_succeeds(self):
        with mock.patch.object(scg, "_llm", return_value=PROSE) as envelope, \
                mock.patch.object(scg, "_llm_strict", return_value=GOOD) as strict:
            obj = scg._classify({"title": "T", "subreddit": "s"}, "body")
        self.assertTrue(obj["is_story"])
        self.assertEqual(obj["category"], "confession")
        self.assertEqual(envelope.call_count, 1)
        self.assertEqual(strict.call_count, 1)

    def test_strict_retry_keeps_the_payload(self):
        with mock.patch.object(scg, "_llm", return_value=PROSE), \
                mock.patch.object(scg, "_llm_strict", return_value=GOOD) as strict:
            scg._classify({"title": "T", "subreddit": "s"}, "body")
        self.assertIn("TITLE:", strict.call_args[0][0])

    def test_persistent_prose_still_fails_closed(self):
        with mock.patch.object(scg, "_llm", return_value=PROSE) as envelope, \
                mock.patch.object(scg, "_llm_strict", return_value=PROSE) as strict:
            with self.assertRaises(ValueError):
                scg._classify({"title": "T", "subreddit": "s"}, "body")
        self.assertEqual(envelope.call_count, 1)
        self.assertEqual(strict.call_count, 2)

    def test_duplicate_gate_also_retries(self):
        with mock.patch.object(scg, "_llm", return_value=PROSE), \
                mock.patch.object(
                    scg, "_llm_strict",
                    return_value='{"same_narrative": false, "relation": "unrelated", '
                                 '"reason": "different events"}'):
            obj = scg._pair_same_story(
                {"item": {"title": "A", "author": "x"}, "body": "a"},
                {"item": {"title": "B", "author": "y"}, "body": "b"})
        self.assertFalse(obj["same_narrative"])
        self.assertEqual(obj["relation"], "unrelated")


if __name__ == "__main__":
    unittest.main()
