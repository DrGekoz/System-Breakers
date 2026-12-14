import io
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

import breeze_tts_server as breeze


class _PCMResponse:
    headers = {"X-Sample-Rate": "24000"}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return b"\x01\x00" * 1200


class BreezeDirectionModeTests(unittest.TestCase):
    def test_instruction_is_forwarded_and_clone_mode_stays_default(self):
        captured = []

        def encode(fields, files):
            captured.append(dict(fields))
            return b"multipart", "multipart/form-data; boundary=test"

        with tempfile.NamedTemporaryFile(suffix=".wav") as ref, \
             mock.patch.object(breeze, "_encode_multipart", side_effect=encode), \
             mock.patch.object(breeze.urllib.request, "urlopen", return_value=_PCMResponse()):
            directed = breeze.breeze_generate(
                "(laughs) That's funny.", ref.name, "reference words",
                cfg_scale=2.0, seed=42, base="http://127.0.0.1:8768",
                voice_id="cached-voice", instruction="Perform the cue distinctly.",
            )
            clone_only = breeze.breeze_generate(
                "Plain words.", ref.name, "reference words",
                cfg_scale=1.0, seed=42, base="http://127.0.0.1:8768",
                voice_id="cached-voice",
            )

        self.assertEqual(captured[0]["instruction"], "Perform the cue distinctly.")
        self.assertNotIn("instruction", captured[1])
        for result in (directed, clone_only):
            with wave.open(io.BytesIO(result), "rb") as wav:
                self.assertEqual(wav.getframerate(), 24000)
                self.assertEqual(wav.getnchannels(), 1)
                self.assertGreater(wav.getnframes(), 0)


if __name__ == "__main__":
    unittest.main()
