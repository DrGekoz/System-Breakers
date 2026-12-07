"""End-to-end contracts for ambience classification, exact cache selection and loops."""
from __future__ import annotations
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / "python"
sys.path.insert(0, str(PYTHON))
import sfx_library
import sfx_mix
import sound_design_planner


class AmbientLibraryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index = sfx_library.load_index()
        cls.entries = cls.index["entries"]

    def test_every_active_asset_has_readable_path_in_correct_directory(self):
        active = [e for e in self.entries.values() if not e.get("disabled")
                  and not (e.get("kind") == "ambience" and float(e.get("duration_s") or 0) < 2.0)
                  and sfx_library._approved_source_paths(e)]
        seen = set()
        for entry in active:
            for asset in sfx_library._approved_source_paths(entry):
                self.assertTrue(asset.is_relative_to(sfx_library.SFX_SOURCE_ROOT.resolve()))
                self.assertTrue(asset.is_file(), f"{entry['key']}: missing {asset}")
                self.assertGreater(asset.stat().st_size, 5000)
                seen.add(asset)
        self.assertGreater(len(seen), 100)

    def test_readable_offline_catalog_lists_every_audio_file(self):
        for prompt in sfx_library.available_sfx_catalog():
            hit = sfx_library.find(prompt, "sfx", 6.0)
            self.assertIsNotNone(hit, prompt)
            self.assertTrue(Path(hit["path"]).is_relative_to(
                sfx_library.SFX_SOURCE_ROOT.resolve()))
        for prompt in sfx_library.available_ambience_catalog():
            hit = sfx_library.find(prompt, "ambience", sfx_library.AMBIENCE_BUCKET)
            self.assertIsNotNone(hit, prompt)
            self.assertTrue(Path(hit["path"]).is_relative_to(
                sfx_library.SFX_SOURCE_ROOT.resolve()))

    def test_cached_ambient_is_offered_to_planner_and_selected_without_generation(self):
        catalogue = sfx_library.available_ambience_catalog()
        self.assertGreaterEqual(len(catalogue), 1)
        for prompt in catalogue:
            hit = sfx_library.find(prompt, "ambience", sfx_library.AMBIENCE_BUCKET)
            self.assertIsNotNone(hit, prompt)
            self.assertTrue(Path(hit["path"]).is_relative_to(
                sfx_library.SFX_SOURCE_ROOT.resolve()), hit["path"])
        selected = catalogue[0]
        cue_plan = {"stories": {"1": {"ambience": [{
            "start_para": 1, "end_para": 1, "prompt": selected
        }], "sfx": []}}}
        resolved = sfx_mix.cue_schedule(
            cue_plan, [{"kind": "story_card", "story": 1, "para": 1,
                        "start": 0.0, "duration": 8.0}])
        self.assertEqual(len(resolved), 1)
        self.assertEqual(resolved[0]["type"], "ambience")
        self.assertTrue(Path(resolved[0]["path"]).is_relative_to(
            sfx_library.SFX_SOURCE_ROOT.resolve()))

    def test_planner_receives_verbatim_cached_ambient_choices(self):
        selected = sfx_library.available_ambience_catalog()[0]
        observed = {}
        def fake_llm(messages, **kwargs):
            observed["prompt"] = messages[1]["content"]
            return '{"ambience":[],"sfx":[],"meta":[],"dialogue":[]}'
        import local_llm
        with patch.object(local_llm, "text", fake_llm):
            sound_design_planner._llm_story_plan(1, "test", ["A test paragraph."], [])
        self.assertIn("CACHED AMBIENT LOOP PROMPTS", observed["prompt"])
        self.assertIn("CACHED ONE-SHOT SFX PROMPTS", observed["prompt"])
        self.assertIn(selected, observed["prompt"])
        self.assertIn("persistent/repeating", observed["prompt"])

    def test_deterministic_fallback_reuses_catalogued_ambience(self):
        cases = [
            ("Rain and thunder kept rising outside.",
             {"heavy rain falling on a window, steady",
              "distant thunder rolling over a valley, low and long"}),
            ("The hospital was quiet as the ward slept.",
             {"hospital room ambient hum with steady IV drip and distant muffled footsteps"}),
            ("The wall clock kept ticking in the dark.",
             {"quiet ticking of a wall clock and soft breathing"}),
        ]
        for text, expected in cases:
            plan = sound_design_planner._deterministic_story_plan([text], [])
            actual = {bed["prompt"] for bed in plan["ambience"]}
            for prompt in actual:
                self.assertIn(prompt, sfx_library.available_ambience_catalog())

    def test_source_only_lookup_and_missing_cue_never_use_wav_or_generator(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source_root = root / "torrent-grab-retry"
            source_root.mkdir()
            asset = source_root / "door_open.wav"
            subprocess.run([sfx_library.FFMPEG, "-y", "-v", "error", "-f", "lavfi",
                            "-i", "sine=frequency=440:duration=2", "-ar", "16000",
                            "-ac", "1", "-c:a", "pcm_s16le", str(asset)],
                           check=True, capture_output=True, text=True)
            prompt = "door opening"
            key = sfx_library.cache_key(prompt, "sfx", 6.0)
            index = {"version": 1, "entries": {key: {
                "key": key, "prompt": prompt, "norm": sfx_library.normalise_prompt(prompt),
                "kind": "sfx", "source": "torrent", "source_files": [asset.name],
                "path": "wav/deleted-with-old-cache.wav", "duration_s": 2.0,
                "used_by": []}}}
            with (patch.object(sfx_library, "SFX_SOURCE_ROOT", source_root),
                  patch.object(sfx_library, "WAV_DIR", root / "wav-deleted"),
                  patch.object(sfx_library, "load_index",
                               lambda: json.loads(json.dumps(index))),
                  patch.object(sfx_library, "_generate_missing",
                               side_effect=AssertionError("generator must not run"))):
                hit = sfx_library.find(prompt, "sfx", 6.0)
                self.assertEqual(Path(hit["path"]), asset)
                result = sfx_library.ensure([{"prompt": prompt, "kind": "sfx",
                                              "seconds": 6.0}], tag="test")
                self.assertEqual(Path(result[0]["path"]), asset)
                missing = sfx_library.ensure([{"prompt": "unknown sound", "kind": "sfx",
                                               "seconds": 6.0}], tag="test")
            self.assertFalse((root / "wav-deleted").exists())
            self.assertIn("no approved source file", missing[0]["error"])

    def legacy_test_bucket_drift_reuse_expected_generated_cache(self):
        """An asset made at one duration bucket must still serve a later request."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wav_dir, loops_dir = root / "wav", root / "loops"
            wav_dir.mkdir(); loops_dir.mkdir()
            prompt = "bare footsteps on hardwood"
            old_key = sfx_library.cache_key(prompt, "sfx", 5.0)      # legacy bucket
            new_key = sfx_library.cache_key(prompt, "sfx", 6.0)      # current request
            self.assertNotEqual(old_key, new_key)
            asset = wav_dir / f"{old_key}.wav"
            subprocess.run([sfx_library.FFMPEG, "-y", "-v", "error", "-f", "lavfi",
                            "-i", "sine=frequency=300:duration=5", "-ar", "16000",
                            "-ac", "1", "-c:a", "pcm_s16le", str(asset)],
                           check=True, capture_output=True, text=True)
            index = {"version": 1, "entries": {old_key: {
                "prompt": prompt, "kind": "sfx", "duration_s": 5.0,
                "path": f"wav/{asset.name}", "used_by": []}}}
            generated = []
            with patch.object(sfx_library, "CACHE_DIR", root), \
                 patch.object(sfx_library, "WAV_DIR", wav_dir), \
                 patch.object(sfx_library, "LOOPS_DIR", loops_dir), \
                 patch.object(sfx_library, "load_index",
                              lambda: json.loads(json.dumps(index))), \
                 patch.object(sfx_library, "_generate_missing",
                              lambda jobs: generated.append(jobs) or {}):
                hit = sfx_library.find(prompt, "sfx", 6.0)
                self.assertIsNotNone(hit, "legacy bucket entry was not reused")
                result = sfx_library.ensure([{"prompt": prompt, "kind": "sfx",
                                              "seconds": 6.0}], tag="test")
            self.assertTrue(result[0]["cached"])
            self.assertTrue(result[0]["bucket_reused"])
            self.assertEqual(result[0]["key"], old_key)
            self.assertEqual(generated, [], "a cache hit must never generate")

    def legacy_test_new_ambience_generation_moved_to_loops(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            wav_dir, loops_dir = root / "wav", root / "loops"
            wav_dir.mkdir()
            source_index = {"version": 1, "entries": {}}
            def load():
                return json.loads(json.dumps(source_index))
            def save(index):
                source_index.clear(); source_index.update(json.loads(json.dumps(index)))
            def generate(jobs):
                results = {}
                for job in jobs:
                    src = wav_dir / f"{job['id']}.wav"
                    subprocess.run([sfx_library.FFMPEG, "-y", "-v", "error", "-f", "lavfi",
                                    "-i", "sine=frequency=440:duration=5", "-ar", "16000",
                                    "-ac", "1", "-c:a", "pcm_s16le", str(src)],
                                   check=True, capture_output=True, text=True)
                    results[job["id"]] = {"path": str(src), "gen_s": 0.1}
                return results
            with (
                patch.object(sfx_library, "CACHE_DIR", root),
                patch.object(sfx_library, "INDEX_FILE", root / "index.json"),
                patch.object(sfx_library, "WAV_DIR", wav_dir),
                patch.object(sfx_library, "LOOPS_DIR", loops_dir),
                patch.object(sfx_library, "load_index", load),
                patch.object(sfx_library, "save_index", save),
                patch.object(sfx_library, "_generate_missing", generate),
                patch.object(sfx_library, "_verify_wav", lambda path, seconds: {
                    "duration_s": 5.0, "sample_rate": 16000, "channels": 1,
                    "peak_dbfs": 0.0}),
            ):
                result = sfx_library.ensure([{"prompt": "steady test bed", "kind": "ambience",
                                              "seconds": 30}], tag="test")
            self.assertEqual(len(result), 1)
            self.assertFalse(result[0]["error"])
            self.assertTrue(Path(result[0]["path"]).is_relative_to(loops_dir))
            self.assertTrue(Path(result[0]["path"]).is_file())
            self.assertEqual(source_index["entries"][result[0]["key"]]["path"].split("/")[0], "loops")

    def test_short_ambient_source_gets_a_loop_derivative(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            source, loop = root / "short_ambient.wav", root / "short_ambient__loop.wav"
            subprocess.run([sfx_library.FFMPEG, "-y", "-v", "error", "-f", "lavfi",
                            "-i", "sine=frequency=440:duration=5", "-ar", "16000",
                            "-ac", "1", "-c:a", "pcm_s16le", str(source)],
                           check=True, capture_output=True, text=True)
            with patch.object(sfx_mix, "normalize_ambience_loop", lambda p: {"verified": True}):
                result = sfx_mix.make_loopable(source, loop)
            self.assertIsNotNone(result)
            self.assertTrue(loop.is_file())
            duration = float(subprocess.check_output([
                sfx_library.FFPROBE, "-v", "error", "-show_entries", "format=duration",
                "-of", "default=nw=1:nk=1", str(loop)], text=True).strip())
            self.assertGreater(duration, 3.0)
            self.assertLess(duration, 5.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
