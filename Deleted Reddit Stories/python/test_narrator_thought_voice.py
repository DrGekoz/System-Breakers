import unittest
from unittest import mock

import master_episode_pipeline as pipeline


class NarratorThoughtVoiceTests(unittest.TestCase):
    def test_accepts_restrained_horror_host_aside(self):
        text = "The way she mentions the locked door makes the whole story feel colder than before."
        clean, problem = pipeline._validate_narrator_thought(text)
        self.assertIsNone(problem)
        self.assertEqual(clean, text)

    def test_rejects_direct_reader_address(self):
        _, problem = pipeline._validate_narrator_thought(
            "You can hear how scared she was when she describes the locked door in detail."
        )
        self.assertEqual(problem, "direct second-person address")

    def test_rejects_multiple_sentences(self):
        _, problem = pipeline._validate_narrator_thought(
            "That detail makes the hallway feel colder than before. The silence afterward says plenty."
        )
        self.assertEqual(problem, "expected one spoken sentence")

    def test_rejects_question_form(self):
        _, problem = pipeline._validate_narrator_thought(
            "The way she describes that night leaves the entire room feeling colder than before?"
        )
        self.assertEqual(problem, "question form")

    def test_rejects_assistant_language(self):
        _, problem = pipeline._validate_narrator_thought(
            "Thanks for sharing this painful story, and I hope this helps you feel less alone."
        )
        self.assertIsNotNone(problem)

    def test_retries_invalid_generation_then_returns_valid(self):
        valid = "The way he describes that hallway makes the whole thing feel worse than before."
        with mock.patch.object(pipeline, "local_llm", side_effect=[
            "I understand, and I'm here for you if you need someone to talk to.", valid
        ]) as llm:
            thought = pipeline.generate_narrator_thought("He described the hallway.", "c123")
        self.assertEqual(thought, valid)
        self.assertEqual(llm.call_count, 2)
        self.assertEqual(llm.call_args.kwargs.get("task"), "narrator_thought")

    def test_omits_thought_after_two_invalid_generations(self):
        with mock.patch.object(pipeline, "local_llm", return_value="Let me know if you need any help with this.") as llm:
            thought = pipeline.generate_narrator_thought("A difficult comment.", "c456")
        self.assertEqual(thought, "")
        self.assertEqual(llm.call_count, 2)

    def test_local_llm_sends_adaptive_system_and_user_messages(self):
        with mock.patch.object(pipeline, "_local_llm_text", return_value="OK") as adapter:
            result = pipeline.local_llm(
                "User prompt", temperature=0.25, task="narrator_thought", story_kind="confession")
        self.assertEqual(result, "OK")
        messages = adapter.call_args.args[0]
        self.assertEqual(messages[0]["role"], "system")
        self.assertIn("human host", messages[0]["content"])
        self.assertIn("compassionate nuance", messages[0]["content"])
        self.assertEqual(messages[1], {"role": "user", "content": "User prompt"})

    def test_local_llm_custom_system_is_composed_with_task_profile(self):
        with mock.patch.object(pipeline, "_local_llm_text", return_value="OK") as adapter:
            pipeline.local_llm("User prompt", system="Custom hard constraint", task="title_generation")
        system = adapter.call_args.args[0][0]["content"]
        self.assertIn("Custom hard constraint", system)
        self.assertIn("title candidates", system)


if __name__ == "__main__":
    unittest.main()
