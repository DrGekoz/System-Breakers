"""Level contract for the one-shot / ambience mix tracks.

Each cue must land at its own `level_db` in the built track. The played slice is
what matters: a cue trimmed to a short story beat must be normalised against the
region the listener actually hears, not against transients that were cut off.
"""
from __future__ import annotations
import json
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent / "cache" / "sfx_library"))

import sfx_mix  # noqa: E402
from ffmpeg_tools import FFMPEG  # noqa: E402

_STRICT_APPROVED_PATH = sfx_mix._approved_path_for_kind


def _tone(path: Path, spec: str) -> None:
    subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i", spec,
                    "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(path)],
                   check=True, capture_output=True, text=True)


def _peak(path: Path, start: float = 0.0, dur: float | None = None) -> float:
    args = [FFMPEG, "-hide_banner", "-nostats"]
    if start > 0:
        args += ["-ss", f"{start:.3f}"]
    args += ["-i", str(path)]
    if dur:
        args += ["-t", f"{dur:.3f}"]
    args += ["-af", "volumedetect", "-f", "null", "NUL"]
    out = subprocess.run(args, capture_output=True, text=True).stderr or ""
    return float(re.search(r"max_volume:\s*(-?\d+(?:\.\d+)?)\s*dB", out).group(1))


class SfxTrackLevelTests(unittest.TestCase):
    def setUp(self):
        # These synthetic WAVs are test fixtures, not production library assets.
        gate = mock.patch.object(sfx_mix, "_approved_path_for_kind", return_value=True)
        gate.start()
        self.addCleanup(gate.stop)

    def test_production_source_gate_rejects_files_outside_approved_bundle(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            approved = root / "approved" / "effect.wav"
            outside = root / "outside.wav"
            approved.parent.mkdir()
            approved.write_bytes(b"x" * 6001)
            outside.write_bytes(b"x" * 6001)
            with mock.patch.object(sfx_mix.sfx_library, "SFX_SOURCE_ROOT", approved.parent):
                self.assertTrue(_STRICT_APPROVED_PATH(approved, "sfx"))
                self.assertFalse(_STRICT_APPROVED_PATH(outside, "sfx"))

    def test_sfx_variants_are_deterministic_when_seeded(self):
        entry = {"variants": ["wav/take_a.wav", "wav/take_b.wav"]}
        first = sfx_mix.sfx_library.pick_variant(entry, seed_text="episode_028:story:3:para:5:coins")
        second = sfx_mix.sfx_library.pick_variant(entry, seed_text="episode_028:story:3:para:5:coins")
        self.assertIn(first, entry["variants"])
        self.assertEqual(first, second)

    def test_pre_roll_places_late_transient_on_anchor_and_checks_expected_offset(self):
        plan = {"stories": {"1": {"sfx": [{
            "para": 1, "prompt": "rope strain", "anchor": "rope",
            "pre_roll_s": 0.21, "seconds": 0.5, "source": "llm"}]}}}
        timeline = [{"kind": "story_card", "story": 1, "para": 1,
                     "start": 10.0, "duration": 5.0,
                     "word_timings": [{"word": "rope", "start": 1.3, "end": 1.6}]}]
        with mock.patch.object(sfx_mix.sfx_library, "find",
                                        return_value={"path": "wav/rope.wav"}):
            cues = sfx_mix.cue_schedule(plan, timeline)
        self.assertEqual(len(cues), 1)
        self.assertAlmostEqual(cues[0]["start_s"], 11.09, places=3)
        self.assertAlmostEqual(cues[0]["anchor_target_s"], 11.3, places=3)
        self.assertAlmostEqual(cues[0]["pre_roll_s"], 0.21, places=3)
        with mock.patch.object(sfx_mix, "_measure_peak", return_value=-7.0), \
             mock.patch.object(sfx_mix, "cue_onset", return_value=0.21):
            evidence = sfx_mix.analyse_hit_points(Path("unused.wav"), cues)
        self.assertTrue(evidence["ok"])
        self.assertEqual(evidence["hits"][0]["hit_offset_ms"], 0)

    def test_pre_roll_must_not_exceed_paragraph_lead_in(self):
        plan = {"stories": {"1": {"sfx": [{
            "para": 1, "prompt": "rope strain", "anchor": "rope",
            "pre_roll_s": 1.5, "source": "llm"}]}}}
        timeline = [{"kind": "story_card", "story": 1, "para": 1,
                     "start": 10.0, "duration": 5.0,
                     "word_timings": [{"word": "rope", "start": 1.3, "end": 1.6}]}]
        problems = []
        with mock.patch.object(sfx_mix.sfx_library, "find",
                                        return_value={"path": "wav/rope.wav"}):
            cues = sfx_mix.cue_schedule(plan, timeline, problems_out=problems)
        self.assertEqual(cues, [])
        self.assertEqual(problems[0]["kind"], "anchor_missing")
        self.assertIn("exceeds available paragraph lead-in", problems[0]["detail"])

    def test_trimmed_cue_is_normalised_by_its_played_slice(self):
        """Regression: a loud tail outside the beat must not steal the gain.

        The source is 1 s of about -12 dBFS followed by 3 s of about -1 dBFS;
        the story beat only plays the quiet first second, which must still land
        on the -7 dB level instead of inheriting the loud tail's gain.
        """
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "creak.wav"
            subprocess.run(
                [FFMPEG, "-y", "-v", "error",
                 "-f", "lavfi", "-i", "sine=frequency=220:duration=1:sample_rate=48000",
                 "-f", "lavfi", "-i", "sine=frequency=880:duration=3:sample_rate=48000",
                 "-filter_complex",
                 "[0:a]volume=6dB[q];[1:a]volume=17dB[l];[q][l]concat=n=2:v=0:a=1[o]",
                 "-map", "[o]", "-ac", "1", "-c:a", "pcm_s16le", str(src)],
                check=True, capture_output=True, text=True)
            played = sfx_mix._measure_peak(src, 0.0, 1.0)
            whole = sfx_mix._measure_peak(src)
            self.assertGreater(whole - played, 5.0,
                               "test fixture must have its loudest hit outside the beat")

            track = root / "track.wav"
            cues = [{"type": "sfx", "path": str(src), "prompt": "creak",
                     "start_s": 1.0, "end_s": 2.0, "level_db": -7.0}]
            sfx_mix.build_track(cues, total_s=6.0, out_path=track)
            delivered = _peak(track, 1.0, 1.0)
            self.assertAlmostEqual(
                delivered, -7.0, delta=0.6,
                msg=f"played slice landed at {delivered} dB, not the -7 dB contract")

    def test_full_length_cue_still_lands_on_its_level(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "knock.wav"
            _tone(src, "sine=frequency=300:duration=2:sample_rate=48000")
            track = root / "track.wav"
            cues = [{"type": "sfx", "path": str(src), "prompt": "knock",
                     "start_s": 1.0, "end_s": 9.0, "level_db": -7.0}]
            sfx_mix.build_track(cues, total_s=6.0, out_path=track)
            self.assertAlmostEqual(_peak(track, 1.0, 2.0), -7.0, delta=0.6)

    def test_repeating_cue_drips_at_the_story_interval(self):
        """A dripping tap is one hit every 2.5 s, not one hit and silence."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "water_drop.wav"
            # a sharp 0.05 s tick inside 3 s of silence, like a generated drop
            subprocess.run(
                [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i",
                 "sine=frequency=1200:duration=0.05:sample_rate=48000",
                 "-af", "apad=whole_dur=3", "-ac", "1", "-c:a", "pcm_s16le", str(src)],
                check=True, capture_output=True, text=True)
            track = root / "track.wav"
            cues = [{"type": "sfx", "path": str(src), "prompt": "water drop",
                     "start_s": 1.0, "end_s": 11.0, "level_db": -7.0,
                     "repeat_s": 2.5}]
            sfx_mix.build_track(cues, total_s=14.0, out_path=track)
            self.assertEqual(cues[0].get("repeated_every_s"), 2.5)
            # a hit within ~0.3 s of each 2.5 s mark that fits the window, and
            # silence in between (11.0 s is the window end, so the last drip is
            # the one at 8.5 s)
            for mark in (1.0, 3.5, 6.0, 8.5):
                self.assertGreater(_peak(track, mark, 0.3), -30.0,
                                   f"no hit at {mark}s")
            self.assertLess(_peak(track, 2.3, 0.8), -30.0,
                            "the gap between drips must stay quiet")

    def test_near_silent_window_fails_closed_instead_of_being_boosted(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            src = root / "hiss.wav"
            _tone(src, "sine=frequency=400:duration=2:sample_rate=48000")
            subprocess.run([FFMPEG, "-y", "-v", "error", "-i", str(src),
                            "-af", "volume=-70dB", "-c:a", "pcm_s16le",
                            str(root / "quiet.wav")], check=True,
                           capture_output=True, text=True)
            track = root / "track.wav"
            cues = [{"type": "sfx", "path": str(root / "quiet.wav"), "prompt": "hiss",
                     "start_s": 1.0, "end_s": 3.0, "level_db": -7.0}]
            with self.assertRaisesRegex(RuntimeError, "silent or unreadable"):
                sfx_mix.build_track(cues, total_s=6.0, out_path=track)
            self.assertFalse(track.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
