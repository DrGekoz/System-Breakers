import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import story_content_gate as gate


class StoryContentGateTests(unittest.TestCase):
    def test_rejects_call_for_work_post_and_keeps_story(self):
        items = [
            {"author": "a", "title": "Looking for collaborators", "url": "https://reddit.com/r/x/comments/aa/"},
            {"author": "b", "title": "The night I got lost", "url": "https://reddit.com/r/x/comments/bb/"},
        ]
        bodies = {"aa": "I am looking for aspiring creators to work with on my channel.",
                  "bb": "I got lost in the woods and heard someone call my name."}
        replies = iter([
            '{"is_story":false,"category":"not_story","reason":"recruits collaborators","story_identity":"","part_number":null,"series_key":""}',
            '{"is_story":true,"category":"horror","reason":"first-person narrated event","story_identity":"Lost in the woods","part_number":null,"series_key":""}',
        ])
        with tempfile.TemporaryDirectory() as d, patch.object(gate, "_llm", side_effect=lambda *a, **k: next(replies)):
            survivors, report = gate.audit_items(items, bodies, Path(d) / "audit.json")
            self.assertEqual([i["title"] for i in survivors], ["The night I got lost"])
            self.assertEqual(len(report["rejected"]), 1)
            self.assertEqual(json.loads((Path(d) / "audit.json").read_text())["version"], 3)

    def test_exact_body_containment_deduplicates_composite(self):
        base = "A detailed narrated account with enough distinctive words. " * 12
        composite = base + " Then the second half of the story happened." * 12
        items = [
            {"author": "TerraForgeHR", "title": "Leaving Terraforge Part 1&2", "url": "https://reddit.com/r/a/comments/aa/"},
            {"author": "TerraForgeHR", "title": "Leaving Terraforge", "url": "https://reddit.com/r/b/comments/bb/"},
        ]
        bodies = {"aa": composite, "bb": base}
        answer = '{"is_story":true,"category":"horror","reason":"narrative events","story_identity":"Leaving Terraforge","part_number":null,"series_key":""}'
        with tempfile.TemporaryDirectory() as d, patch.object(gate, "_llm", return_value=answer):
            survivors, report = gate.audit_items(items, bodies, Path(d) / "audit.json")
            self.assertEqual(len(survivors), 1)
            self.assertEqual(survivors[0]["title"], "Leaving Terraforge Part 1&2")
            self.assertEqual(report["duplicates"][0]["relation"], "exact_containment")

    def test_missing_body_fails_closed(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaisesRegex(RuntimeError, "no source body"):
                gate.audit_items([{"title":"x", "url":"https://reddit.com/r/a/comments/aa/"}], {}, Path(d)/"audit.json")


if __name__ == "__main__":
    unittest.main(verbosity=2)
