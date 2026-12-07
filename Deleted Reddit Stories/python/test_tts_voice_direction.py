import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

import tts_client


class TTSVoiceDirectionTests(unittest.TestCase):
    def _synthesize_and_capture(self, text, instruction=None):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        voice = root / "voice.wav"
        voice.write_bytes(b"test reference")
        output = root / "out.wav"
        captured = {}

        def fake_run(command, **kwargs):
            captured["command"] = list(command)
            with wave.open(str(output), "wb") as wav:
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(24000)
                wav.writeframes(b"\x01\x00" * 12000)
            return subprocess.CompletedProcess(command, 0, "", "")

        with mock.patch.object(tts_client, "_curl_executable", return_value="curl"), \
             mock.patch.object(tts_client.subprocess, "run", side_effect=fake_run), \
             mock.patch.object(tts_client, "NORMALIZE_ENABLED", True), \
             mock.patch("audio_normalization.normalize_peak_0db", return_value={"verified": True, "output_peak_dbfs": 0.0}), \
             mock.patch.object(tts_client, "SPEED_ENABLED", False):
            tts_client.synthesize(text, output, voice=voice, emotion_style="story", instruction=instruction, force=True)
        return captured["command"]

    def test_action_instruction_uses_test_b_short_method(self):
        for tag, direction in tts_client.VOICE_ACTION_INSTRUCTIONS.items():
            with self.subTest(tag=tag):
                self.assertEqual(tts_client._instruction_for_text(f"({tag}) Spoken line."), direction)

    def test_rejected_tags_and_ordinary_parentheses_do_not_enable_direction(self):
        for text in ("(laughs) Spoken line.", "(sobs) Spoken line.",
                     "(sniffs) Spoken line.", "I said (my brother) was outside."):
            with self.subTest(text=text):
                self.assertFalse(tts_client._has_voice_action_tag(text))
                self.assertIsNone(tts_client._instruction_for_text(text))

    def test_multiple_action_cues_use_one_matching_direction(self):
        self.assertEqual(
            tts_client._instruction_for_text("(chuckles) First. (whispers) Second."),
            tts_client.VOICE_ACTION_INSTRUCTIONS["chuckles"])

    def test_tagged_tts_uses_matching_voice_direction(self):
        command = self._synthesize_and_capture("(whispers) My chest tightened. I stared at the floor.")
        expected = tts_client.VOICE_ACTION_INSTRUCTIONS["whispers"]
        self.assertTrue(any(arg == "instruction=" + expected for arg in command))

    def test_removed_action_is_rejected(self):
        self.assertNotIn("snorts", tts_client.VOICE_ACTION_INSTRUCTIONS)
        with self.assertRaisesRegex(ValueError, "unapproved DRS Higgs action tag"):
            self._synthesize_and_capture("(snorts) My chest tightened.")

    def test_rejected_but_documented_tag_fails_closed(self):
        with self.assertRaisesRegex(ValueError, "unapproved DRS Higgs action tag: \\(laughs\\)"):
            self._synthesize_and_capture("(laughs) My chest tightened. I stared at the floor.")

    def test_plain_prose_keeps_clone_only_mode(self):
        command = self._synthesize_and_capture("The old house was quiet. (My brother) waited outside.")
        self.assertFalse(any(arg.startswith("instruction=") for arg in command))

    def test_explicit_direction_can_be_requested_without_tags(self):
        command = self._synthesize_and_capture("The door opened.", instruction="Deliver this as a quiet whisper.")
        self.assertTrue(any(arg == "instruction=Deliver this as a quiet whisper." for arg in command))
        self.assertNotIn("emotion=1", command)

    def test_test_b_parentheses_and_short_instruction(self):
        command = self._synthesize_and_capture("(whispers) Stay quiet.")
        self.assertTrue(any(arg == "instruction=Whisper the line." for arg in command))

    def test_square_bracket_action_rejected(self):
        with self.assertRaises(ValueError):
            self._synthesize_and_capture("[whispers] Stay quiet.")




if __name__ == "__main__":
    unittest.main()
