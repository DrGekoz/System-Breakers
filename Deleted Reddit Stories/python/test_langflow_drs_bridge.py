import unittest
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

from langflow_drs_bridge import (
    build_runner_environment,
    eligible_queue_numbers,
    parse_request,
)

SYSTEM_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(SYSTEM_ROOT))
import youtube_reauth
import announce_discord


class LangflowDrsBridgeTests(unittest.TestCase):
    def test_parse_request_accepts_only_known_actions_and_boolean_confirmation(self):
        request = parse_request('{"action":"resume_current","confirm":true}')
        self.assertEqual(request["action"], "resume_current")
        self.assertIs(request["confirm"], True)
        with self.assertRaises(ValueError):
            parse_request('{"action":"run_shell","command":"whoami"}')

    def test_production_actions_refuse_to_start_without_explicit_confirmation(self):
        from langflow_drs_bridge import handle_request
        result = handle_request('{"action":"resume_current"}')
        self.assertEqual(result["status"], "confirmation_required")
        self.assertEqual(result["required_input"], {"action": "resume_current", "confirm": True})

    def test_resume_queue_candidates_exclude_published_but_keep_partial_builds(self):
        eligible = eligible_queue_numbers(
            [24, 25, 26, 27],
            {24: "building", 25: "published", 26: "queued", 27: "building"},
            {24: True, 25: True, 26: False, 27: False},
            {24: False, 25: True, 26: False, 27: False},
        )
        self.assertEqual(eligible, [24, 26])

    def test_runner_environment_enables_user_requested_upload_and_shorts_gates(self):
        env = build_runner_environment({"KEEP_ME": "yes"}, episode_count=3)
        self.assertEqual(env["KEEP_ME"], "yes")
        self.assertEqual(env["DRS_AUTO_QUEUE"], "1")
        self.assertEqual(env["DRS_AUTO_COUNT"], "3")
        self.assertEqual(env["DRS_AUTO_SHORTS"], "1")
        self.assertEqual(env["DRS_ALLOW_UPLOAD"], "1")
        self.assertEqual(env["DRS_SYNCTOON_EFFECT_BACKEND"], "ffmpeg_cache")
    def test_hermes_announcement_requires_exact_target_and_message_id(self):
        seen = {}
        def fake_run(command, **kwargs):
            seen["command"] = command
            seen["input"] = kwargs["input"]
            return SimpleNamespace(
                returncode=0,
                stdout='{"success":true,"chat_id":"123456789012345678","message_id":"998877665544332211"}',
                stderr="",
            )
        result = announce_discord._send_with_hermes("123456789012345678", "announcement", run=fake_run)
        self.assertEqual(result["message_id"], "998877665544332211")
        self.assertEqual(result["channel_id"], "123456789012345678")
        self.assertIn("discord:123456789012345678", seen["command"][-1])
        self.assertEqual(seen["input"], "announcement")
        with self.assertRaises(ValueError):
            announce_discord._send_with_hermes("not-a-channel", "announcement", run=fake_run)

    def test_file_based_oauth_callback_is_consumed_and_not_left_behind(self):
        with tempfile.TemporaryDirectory() as directory:
            callback_file = Path(directory) / "callback.txt"
            callback_file.write_text("http://localhost/?code=private-code&scope=x", encoding="utf-8")
            callback = youtube_reauth._read_code(callback_file)
            self.assertEqual(callback, "http://localhost/?code=private-code&scope=x")
            self.assertFalse(callback_file.exists())


if __name__ == "__main__":
    unittest.main()
