import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "shorts"))
import related_video_bridge as bridge


class RelatedVideoBridgeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.ep = self.root / "episodes" / "episode_900"
        self.shorts = self.root / "shorts"
        self.shorts.mkdir()
        self.hermes_python = self.root / "hermes" / "python.exe"
        self.hermes_python.parent.mkdir(parents=True)
        self.hermes_python.write_bytes(b"fake")
        (self.root / "python").mkdir()
        (self.root / "python" / "hermes_related_video_runner.py").write_text("# fake runner for path validation", encoding="utf-8")
        self.parent_id = "Parent12345"
        self.short_id = "Short123456"
        self.card = {"card_id": "ep900_story_1", "title": "Exact Short Title"}
        self.ep.mkdir(parents=True)
        (self.shorts / "work" / self.card["card_id"]).mkdir(parents=True)
        self._json(self.ep / "youtube_upload_result.json", {
            "video_id": self.parent_id, "title": "The Full DRS Episode", "title_verified": True
        })
        self._json(self.shorts / "work" / self.card["card_id"] / "upload_result.json", {
            "card_id": self.card["card_id"], "video_id": self.short_id,
            "title": self.card["title"], "episode_video_id": self.parent_id,
            "uploaded": True, "verified": True, "related_video_link_eligible": True,
            "related_video_link_status": "pending",
        })
        self._json(self.shorts / "uploaded_registry.json", {"uploaded": [{
            "card_id": self.card["card_id"], "video_id": self.short_id,
            "episode_video_id": self.parent_id,
        }]})
        (self.shorts / "UPLOAD_LEDGER.md").write_text(
            "# Ledger\n\ncard_id | short_title | short_url | parent_episode_url | upload_status | studio_related_done\n"
            f"{self.card['card_id']} | Exact Short Title | https://youtu.be/{self.short_id} | "
            f"https://youtu.be/{self.parent_id} | uploaded | NO\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def _json(path, obj):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(obj), encoding="utf-8")

    def _success_runner(self, command, label):
        run_dir = Path(command[-1])
        self._json(run_dir / "result.json", {
            "schema": "drs.related_video_result.v1", "status": "complete",
            "parent_video_id": self.parent_id,
            "outcomes": [{"card_id": self.card["card_id"], "status": "linked",
                          "short_video_id": self.short_id, "parent_video_id": self.parent_id,
                          "verified": True, "evidence": "Studio reload showed The Full DRS Episode with parent ID Parent12345."}],
        })

    def test_calls_hidden_hermes_runner_then_marks_exact_short_receipts(self):
        called = []
        def run(command, label):
            called.append((command, label))
            self._success_runner(command, label)
        result = bridge.run_for_episode(self.ep, [self.card], self.shorts, self.hermes_python, run)
        self.assertEqual(result["status"], "complete")
        self.assertEqual(result["verified"], 1)
        self.assertEqual(called[0][1], "shorts-related-video-hermes")
        self.assertEqual(str(called[0][0][0]), str(self.hermes_python))
        self.assertEqual(str(called[0][0][1]), str(self.root / "python" / "hermes_related_video_runner.py"))
        receipt = json.loads((self.shorts / "work" / self.card["card_id"] / "upload_result.json").read_text())
        self.assertTrue(receipt["related_video_link_verified"])
        self.assertEqual(receipt["related_video_parent_id"], self.parent_id)
        self.assertEqual(receipt["related_video_link_evidence"], "Studio reload showed The Full DRS Episode with parent ID Parent12345.")
        registry = json.loads((self.shorts / "uploaded_registry.json").read_text())
        self.assertEqual(registry["uploaded"][0]["related_video_link_status"], "linked")
        self.assertIn(" | YES", (self.shorts / "UPLOAD_LEDGER.md").read_text())

    def test_excludes_historical_uploads_without_eligibility_marker(self):
        path = self.shorts / "work" / self.card["card_id"] / "upload_result.json"
        value = json.loads(path.read_text())
        value["related_video_link_eligible"] = False
        path.write_text(json.dumps(value), encoding="utf-8")
        def should_not_run(*_args):
            self.fail("Legacy Short must not start the CUA workflow")
        result = bridge.run_for_episode(self.ep, [self.card], self.shorts, self.hermes_python, should_not_run)
        self.assertEqual(result["status"], "no_new_eligible_shorts")
        self.assertIn(" | NO", (self.shorts / "UPLOAD_LEDGER.md").read_text())

    def test_disabled_flag_does_not_start_cua(self):
        def should_not_run(*_args):
            self.fail("Disabled workflow must not start CUA")
        result = bridge.run_for_episode(self.ep, [self.card], self.shorts, self.hermes_python, should_not_run, enabled=False)
        self.assertEqual(result["status"], "disabled")

    def test_rejects_short_for_wrong_parent(self):
        path = self.shorts / "work" / self.card["card_id"] / "upload_result.json"
        value = json.loads(path.read_text())
        value["episode_video_id"] = "Wrong123456"
        path.write_text(json.dumps(value), encoding="utf-8")
        with self.assertRaisesRegex(RuntimeError, "different parent"):
            bridge.run_for_episode(self.ep, [self.card], self.shorts, self.hermes_python, self._success_runner)

    def test_runner_failure_leaves_local_link_receipts_unmodified(self):
        def interrupted(_command, _label):
            raise RuntimeError("Hermes stopped before writing its verified result")
        with self.assertRaisesRegex(RuntimeError, "stopped"):
            bridge.run_for_episode(self.ep, [self.card], self.shorts, self.hermes_python, interrupted)
        receipt = json.loads((self.shorts / "work" / self.card["card_id"] / "upload_result.json").read_text())
        self.assertFalse(receipt.get("related_video_link_verified", False))
        result = bridge.run_for_episode(self.ep, [self.card], self.shorts, self.hermes_python,
                                        self._success_runner)
        self.assertEqual(result["status"], "complete")
        self.assertTrue(json.loads((self.shorts / "work" / self.card["card_id"] / "upload_result.json").read_text())
                        ["related_video_link_verified"])


if __name__ == "__main__":
    unittest.main()
