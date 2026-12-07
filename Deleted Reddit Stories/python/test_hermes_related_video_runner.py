import tempfile
import unittest
from pathlib import Path

import hermes_related_video_runner as runner


class HermesRelatedVideoRunnerTests(unittest.TestCase):
    def test_skill_message_contains_only_the_current_short_parent_mapping(self):
        request = {
            "episode": "episode_900",
            "parent": {"video_id": "Parent90001", "title": "Episode 900", "url": "https://youtu.be/Parent90001"},
            "shorts": [{"card_id": "ep900_story_1", "video_id": "Short900001", "title": "Exact Short", "url": "https://www.youtube.com/shorts/Short900001", "parent_video_id": "Parent90001"}],
        }
        with tempfile.TemporaryDirectory() as temp:
            result = runner.build_task_message(request, Path(temp) / "result.json")
        self.assertIn("/drs-shorts-related-episode", result)
        self.assertIn("Parent90001", result)
        self.assertIn("Short900001", result)
        self.assertIn("Save/Save changes", result)
        self.assertIn("reload/reopen", result)
        self.assertNotIn("\n", result)
        self.assertNotIn("\r", result)

    def test_hermes_cli_resolution_uses_configured_launcher(self):
        with tempfile.TemporaryDirectory() as temp:
            launcher = Path(temp) / "hermes.bat"
            launcher.write_text("@echo off", encoding="utf-8")
            self.assertEqual(runner.find_hermes_cli({"DRS_HERMES_CLI": str(launcher)}), launcher)

    def test_hidden_session_sequence_connects_then_invokes_skill_and_waits_for_result(self):
        import json
        import queue
        import sys
        import tempfile
        import types
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            run_dir = root / "shorts" / "related_video_runs" / "episode_900"
            run_dir.mkdir(parents=True)
            request_path = run_dir / "request.json"
            request = {"schema": "drs.related_video_request.v1", "episode": "episode_900",
                "parent": {"video_id": "Parent90001", "title": "Episode 900", "url": "https://youtu.be/Parent90001"},
                "shorts": [{"card_id": "ep900_story_1", "video_id": "Short900001", "title": "Exact Short", "url": "https://www.youtube.com/shorts/Short900001", "parent_video_id": "Parent90001"}]}
            request_path.write_text(json.dumps(request), encoding="utf-8")

            class FakeProcess:
                def __init__(self):
                    self.alive = True
                    self.lines = queue.Queue()
                    self.writes = []

                def isalive(self):
                    return self.alive

                def read(self, _size):
                    try:
                        return self.lines.get(timeout=0.05)
                    except queue.Empty:
                        return ""

                def write(self, line):
                    self.writes.append(line)
                    if line.strip() == "/browser connect":
                        self.lines.put("Browser connected to live Chromium-family browser via CDP\r\nEndpoint: http://127.0.0.1:9222\r\n")
                    elif line.startswith("/drs-shorts-related-episode "):
                        (run_dir / "result.json").write_text(json.dumps({
                            "schema": "drs.related_video_result.v1", "status": "complete",
                            "parent_video_id": "Parent90001", "outcomes": [{
                                "card_id": "ep900_story_1", "status": "linked", "short_video_id": "Short900001",
                                "parent_video_id": "Parent90001", "verified": True,
                                "evidence": "Studio reload showed Episode 900 and Parent90001."}]}), encoding="utf-8")
                    elif line.strip() == "/exit":
                        self.alive = False

            fake = FakeProcess()

            class FakePty:
                @staticmethod
                def spawn(command, **_kwargs):
                    self.assertIn("chat", command[-1])
                    self.assertIn("--cli", command[-1])
                    self.assertIn("--skills drs-shorts-related-episode", command[-1])
                    return fake

            real_sleep = runner.time.sleep
            with (
                patch.dict(sys.modules, {"winpty": types.SimpleNamespace(PtyProcess=FakePty)}),
                patch.object(runner, "find_hermes_cli", return_value=Path("C:/fake/hermes.bat")),
                patch.object(runner, "_verify_cdp_9222"),
                patch.object(runner.time, "sleep", side_effect=lambda seconds: real_sleep(min(seconds, 0.01))),
            ):
                self.assertEqual(runner.run(request_path, run_dir, timeout=2), 0)

            self.assertEqual(fake.writes[0].strip(), "/browser connect")
            self.assertTrue(fake.writes[1].startswith("/drs-shorts-related-episode "))
            self.assertEqual(fake.writes[-1].strip(), "/exit")

    def test_missing_configured_hermes_launcher_fails_closed(self):
        with self.assertRaisesRegex(FileNotFoundError, "DRS_HERMES_CLI"):
            runner.find_hermes_cli({"DRS_HERMES_CLI": "C:/missing/hermes.bat"})


if __name__ == "__main__":
    unittest.main()
