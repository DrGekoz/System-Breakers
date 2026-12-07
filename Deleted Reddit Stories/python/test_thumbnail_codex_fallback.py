import importlib.util
import json
import random
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

PROJECT_PY = Path(r"F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/python")
SPEC = importlib.util.spec_from_file_location("drs_thumbnail_codex_tested", PROJECT_PY / "thumbnail_codex.py")
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


class ThumbnailFallbackTests(unittest.TestCase):
    def test_rate_limit_uses_rygel_ssh_native_and_records_route(self):
        with tempfile.TemporaryDirectory() as td:
            ep = Path(td) / "episode_test"
            ep.mkdir()
            calls = []

            def fake_run(command, **kwargs):
                calls.append(command)
                if "--check" in command:
                    return subprocess.CompletedProcess(command, 0,
                        "CLIProxyAPI local endpoint: READY\nGPT Image 2.5 Sunburst listed: True\n", "")
                if "--quality" in command and not ("--backend" in command and command[command.index("--backend") + 1] == "rygel-native"):
                    return subprocess.CompletedProcess(command, 1, "CLIProxyAPI HTTP 429: rate limit exceeded", "")
                outdir = Path(command[command.index("--outdir") + 1])
                name = command[command.index("--name") + 1]
                image_path = outdir / (name + ".png")
                pixels = random.Random(7).randbytes(1280 * 720 * 3)
                Image.frombytes("RGB", (1280, 720), pixels).save(image_path)
                receipt = {"ok": True, "path": str(image_path), "backend": "rygel-ssh-native",
                           "prior_errors": ["CLIProxyAPI HTTP 429: rate limit exceeded"],
                           "model_requested": "gpt-image-2.5-sunburst", "quality_requested": "max"}
                stdout = f"OK {image_path} (1280x720 PNG RGB)" + chr(10) + json.dumps(receipt)
                return subprocess.CompletedProcess(command, 0, stdout, "")

            analysis = {"prompt": "test prompt", "phrase": "Darkness had weight",
                        "words": ["Darkness", "had", "weight"], "phrase_reviewed": True}
            with patch.object(subprocess, "run", side_effect=fake_run):
                result = MOD._generate_sunburst(ep, ep / "thumbnail_codex.png", analysis)

            self.assertEqual(result, 0)
            record = json.loads((ep / "thumbnail_generation.json").read_text(encoding="utf-8"))
            self.assertEqual(record["backend"], "rygel-ssh-native")
            self.assertEqual(record["backend_chain"], ["cliproxyapi", "rygel-ssh-native"])
            self.assertEqual(record["image_model"], "rygel-native-codex-image")
            self.assertEqual(record["requested_model"], "gpt-image-2.5-sunburst")
            self.assertEqual(record["quality_requested"], "max")
            self.assertEqual(record["prior_errors"], ["CLIProxyAPI 429/rate-limit"])
            # Joe's hard rules (2026-12-05): the receipt has to prove the words
            # came from the one generated image and were checked against the title.
            self.assertIs(record["hard_rules"], True)
            self.assertEqual(record["title_repeat_check"], "passed")
            self.assertIs(record["text_overlay"], False)
            self.assertEqual(len(calls), 3)
            helper_call = calls[2]
            self.assertIn("--backend", helper_call)
            self.assertEqual(helper_call[helper_call.index("--backend") + 1], "rygel-native")
            self.assertTrue(MOD.canonical_thumbnail_ok(ep))


class ThumbnailPhraseGateTests(unittest.TestCase):
    def _episode(self, td):
        ep = Path(td) / "episode_test"
        ep.mkdir()
        return ep

    def test_phrase_that_repeats_the_title_is_refused(self):
        with tempfile.TemporaryDirectory() as td:
            analysis = {"phrase": "Hidden Room", "final_story_title": "The Hidden Room",
                        "phrase_reviewed": True}
            with self.assertRaises(SystemExit) as caught:
                MOD._phrase_gate(self._episode(td), analysis)
            message = str(caught.exception)
            self.assertIn("repeats the title", message)
            self.assertIn("Hidden Room", message)
            self.assertIn("The Hidden Room", message)

    def test_four_word_phrase_is_refused_under_the_new_budget(self):
        with tempfile.TemporaryDirectory() as td:
            analysis = {"phrase": "The box was still", "final_story_title": "Something Else",
                        "phrase_reviewed": True}
            with self.assertRaises(SystemExit) as caught:
                MOD._phrase_gate(self._episode(td), analysis)
            self.assertIn("2-3 words", str(caught.exception))

    def test_additive_three_word_phrase_passes_the_gate(self):
        with tempfile.TemporaryDirectory() as td:
            analysis = {"phrase": "Still Breathing", "final_story_title": "The Hidden Room",
                        "phrase_reviewed": True}
            MOD._phrase_gate(self._episode(td), analysis)
            self.assertTrue(analysis["phrase_reviewed"])


if __name__ == "__main__":
    unittest.main()
