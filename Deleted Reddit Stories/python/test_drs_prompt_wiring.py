import unittest
from unittest import mock

import background_planner
import make_episode_packaging
import make_episode_title
import plan_story_backgrounds
import story_content_gate
import tts_safety_filter


class DRSSystemPromptWiringTests(unittest.TestCase):
    def _capture(self, module, call):
        with mock.patch.object(module, "_local_llm_text", return_value="ok") as send:
            call()
        messages = send.call_args.args[0]
        self.assertEqual(messages[0]["role"], "system")
        self.assertEqual(messages[1]["role"], "user")
        return messages[0]["content"]

    def test_packaging_and_title_wrappers_select_their_own_profiles(self):
        packaging = self._capture(make_episode_packaging,
                                  lambda: make_episode_packaging.local_llm("draft copy"))
        title = self._capture(make_episode_title,
                              lambda: make_episode_title.local_llm("draft title"))
        self.assertIn("packaging", packaging.lower())
        self.assertIn("title", title.lower())
        self.assertNotEqual(packaging, title)

    def test_background_wrappers_select_visual_profiles(self):
        planner = self._capture(background_planner,
                                lambda: background_planner._local_llm("visual plan"))
        story_backgrounds = self._capture(
            plan_story_backgrounds,
            lambda: plan_story_backgrounds._local_llm("scene briefs"),
        )
        self.assertIn("background", planner.lower())
        self.assertIn("visual", story_backgrounds.lower())
        self.assertNotEqual(planner, story_backgrounds)

    def test_story_gate_adds_fail_closed_system_prompt(self):
        with mock.patch("local_llm.text", return_value='{"eligible":true}') as send:
            story_content_gate._llm([{"role": "user", "content": "audit this"}])
        messages = send.call_args.args[0]
        self.assertEqual(messages[0]["role"], "system")
        self.assertIn("Fail closed", messages[0]["content"])
        self.assertEqual(messages[1]["content"], "audit this")
    def test_tts_safety_rewrite_keeps_its_specialized_system_profile(self):
        with mock.patch.object(tts_safety_filter, "_local_llm_text", return_value="There was a spirit.") as send:
            result = tts_safety_filter._lm_rewrite(
                "There was a ghost.", "ghost", ["spirit"], "apparition")
        self.assertEqual(result[0], "There was a spirit.")
        messages = send.call_args.args[0]
        self.assertEqual(messages[0]["role"], "system")
        self.assertIn("word-substitution editor", messages[0]["content"])
        self.assertIn("SENTENCE: There was a ghost.", messages[1]["content"])


if __name__ == "__main__":
    unittest.main()
