"""Regression coverage: reverb tails continue under later narration and finish."""
from __future__ import annotations
import math
import sys
import tempfile
import unittest
import wave
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import dialogue_fx_timeline as timeline

SR = 48_000


def write_tone(path: Path, seconds: float, hz: float, amplitude_fn) -> int:
    frames = round(seconds * SR)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        block = bytearray()
        for n in range(frames):
            value = max(-1.0, min(1.0, amplitude_fn(n / SR) * math.sin(2 * math.pi * hz * n / SR)))
            block.extend(int(round(value * 32767)).to_bytes(2, "little", signed=True))
        w.writeframes(block)
    return frames


def projected_amplitude(path: Path, start_s: float, duration_s: float, hz: float) -> float:
    with wave.open(str(path), "rb") as w:
        assert w.getframerate() == SR and w.getnchannels() == 1 and w.getsampwidth() == 2
        start = round(start_s * SR)
        count = round(duration_s * SR)
        w.setpos(start)
        raw = w.readframes(count)
    samples = [int.from_bytes(raw[i:i+2], "little", signed=True) / 32768.0
               for i in range(0, len(raw), 2)]
    sin_sum = cos_sum = 0.0
    for i, value in enumerate(samples):
        phase = 2 * math.pi * hz * (start + i) / SR
        sin_sum += value * math.sin(phase)
        cos_sum += value * math.cos(phase)
    return 2.0 * math.hypot(sin_sum, cos_sum) / len(samples)


class ReverbTailTimelineTests(unittest.TestCase):
    def test_tail_overlays_next_dry_narration_and_plays_past_its_end(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            quote = root / "quote_core.wav"
            narration = root / "dry_narration.wav"
            tail = root / "reverb_tail.wav"
            core = root / "core.wav"
            output = root / "story_with_tail.wav"
            write_tone(quote, 1.0, 440, lambda _t: 0.30)
            write_tone(narration, 1.0, 880, lambda _t: 0.30)
            tail_frames = write_tone(tail, 2.5, 220, lambda t: 0.16 * math.exp(-t / 2.5))
            concat = root / "core_concat.txt"
            concat.write_text(f"file '{quote.as_posix()}'\nfile '{narration.as_posix()}'\n", encoding="utf-8")
            from ffmpeg_tools import FFMPEG
            import subprocess
            subprocess.run([FFMPEG, "-y", "-v", "error", "-f", "concat", "-safe", "0",
                            "-i", str(concat), "-c", "copy", str(core)], check=True)
            result = timeline.mix_tails_over_core(
                core, [{"path": str(tail), "offset_frames": SR, "tail_frames": tail_frames,
                        "preset": "room"}], output, root / "mix_work")
            self.assertTrue(result["verified"], result)
            self.assertEqual(timeline.wav_info(output)["frames"], 3 * SR + SR // 2)
            # At 1.5s the narration (880 Hz) and prior quote's tail (220 Hz)
            # must both be present. At 2.5s narration has ended but the tail remains.
            self.assertGreater(projected_amplitude(output, 1.40, 0.20, 880), 0.10)
            self.assertGreater(projected_amplitude(output, 1.40, 0.20, 220), 0.025)
            self.assertGreater(projected_amplitude(output, 2.40, 0.20, 220), 0.015)
            self.assertLess(projected_amplitude(output, 2.40, 0.20, 880), 0.005)
            self.assertEqual(result["tail_events"][0]["overlap_with_core_frames"], SR)

    def test_tails_cross_paragraph_boundaries_without_delaying_narration(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paras = [root / f"para_{i}.wav" for i in range(1, 4)]
            for i, p in enumerate(paras):
                write_tone(p, 1.0, 440 + 220 * i, lambda _t: 0.22)
            tail = root / "tail.wav"
            tail_frames = write_tone(tail, 2.5, 220, lambda t: 0.12 * math.exp(-t / 2.5))
            result = timeline.compose_paragraphs_with_tails(
                paras, [{"path": str(tail), "offset_frames": round(0.8 * SR),
                         "tail_frames": tail_frames, "preset": "room",
                         "paragraph": 1, "part": 2}], root / "timeline")
            self.assertTrue(result["verified"], result)
            first, second, third = [timeline.wav_info(p) for p in paras]
            self.assertEqual(first["frames"], SR)
            self.assertEqual(second["frames"], SR)
            self.assertEqual(third["frames"], SR + round(0.3 * SR))
            # Tail is still audible as paragraph-2 narration starts at t=1.0s.
            self.assertGreater(projected_amplitude(paras[1], 0.10, 0.20, 660), 0.10)
            self.assertGreater(projected_amplitude(paras[1], 0.10, 0.20, 220), 0.02)
            # Final paragraph continues only until the 2.5s tail has completed.
            self.assertGreater(projected_amplitude(paras[2], 1.10, 0.15, 220), 0.005)
            self.assertEqual(result["mix"]["expected_output_frames"], round(3.3 * SR))
            # The second run must use saved speech-only cores, not duplicate tails.
            second_run = timeline.compose_paragraphs_with_tails(
                paras, [{"path": str(tail), "offset_frames": round(0.8 * SR),
                         "tail_frames": tail_frames, "preset": "room",
                         "paragraph": 1, "part": 2}], root / "timeline")
            self.assertTrue(second_run["verified"], second_run)
            self.assertEqual(timeline.wav_info(paras[2])["frames"], SR + round(0.3 * SR))

    def test_split_quote_audio_into_speech_core_and_full_tail_exactly(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            dry = root / "dry.wav"
            processed = root / "processed.wav"
            core = root / "quote_core.wav"
            tail = root / "quote_tail.wav"
            dry_frames = write_tone(dry, 1.25, 330, lambda _t: 0.2)
            fx_frames = write_tone(processed, 4.25, 330, lambda t: 0.2 if t < 1.25 else 0.1)
            result = timeline.split_processed_quote(
                processed, dry, core, tail, expected_tail_s=3.0)
            self.assertEqual(result["core_frames"], dry_frames)
            self.assertEqual(result["tail_frames"], fx_frames - dry_frames)
            self.assertEqual(timeline.wav_info(core)["frames"], dry_frames)
            self.assertEqual(timeline.wav_info(tail)["frames"], fx_frames - dry_frames)


if __name__ == "__main__":
    unittest.main(verbosity=2)
