from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
PY = ROOT / "python"
REMOTION = ROOT.parent / "remotion-renderer"
sys.path.insert(0, str(PY))

import render_synctoon_video_background as intro_renderer
import master_episode_pipeline as master


class IntroKeywordEffectsTests(unittest.TestCase):
    def test_four_keyword_sfx_pairs_are_word_start_synced(self):
        words = ["terror", "bloodshed", "trapped", "revenge"]
        starts = [1.12, 2.84, 4.17, 6.03]
        with tempfile.TemporaryDirectory() as td:
            ep = Path(td)
            (ep / "narrative_config.json").write_text(json.dumps({
                "intro_keyword_cues": {"keywords": words}
            }), encoding="utf-8")
            alignment = ep / "whisper.alignment.json"
            alignment.write_text(json.dumps({"words": [
                {"word": word, "start": start, "end": start + 0.31}
                for word, start in zip(words, starts)
            ]}), encoding="utf-8")

            timing_path = intro_renderer._align_intro_keyword_cues(ep, alignment)
            timing = json.loads(timing_path.read_text(encoding="utf-8"))
            cues = timing["cues"]
            sfx = timing["sound_effects"]
            events = sfx["events"]

            self.assertEqual(len(cues), 4)
            self.assertEqual(sfx["cue_count"], 4)
            self.assertEqual(sfx["event_count"], 8)
            for idx, cue in enumerate(cues):
                pair = [event for event in events if event["cueIndex"] == idx]
                self.assertEqual({event["effect"] for event in pair}, {"swoosh", "boom"})
                for event in pair:
                    self.assertEqual(event["startSeconds"], starts[idx])
                    self.assertEqual(event["text"], words[idx].upper())
                self.assertEqual(next(e for e in pair if e["effect"] == "swoosh")["asset"],
                                 "reddit_ep3/whoosh.mp3")
                self.assertEqual(next(e for e in pair if e["effect"] == "boom")["asset"],
                                 "reddit_ep3/boom.wav")
                self.assertEqual(next(e for e in pair if e["effect"] == "swoosh")["volume"], 0.72)
                self.assertEqual(next(e for e in pair if e["effect"] == "boom")["volume"], 0.45)

    def test_intro_manifest_gate_requires_eight_sfx_events_and_padded_layout(self):
        with tempfile.TemporaryDirectory() as td:
            ep = Path(td) / "episode_999"
            segment = ep / "synctoon" / "intro"
            segment.mkdir(parents=True)
            alignment = ep / "whisper.alignment.json"
            alignment.write_text("{}", encoding="utf-8")
            cues = [
                {"text": f"WORD{i}", "startSeconds": i + 1.0, "endSeconds": i + 1.3}
                for i in range(4)
            ]
            events = []
            for idx, cue in enumerate(cues):
                events.extend([
                    {"cueIndex": idx, "text": cue["text"], "effect": "swoosh",
                     "startSeconds": cue["startSeconds"], "asset": "reddit_ep3/whoosh.mp3", "volume": 0.72},
                    {"cueIndex": idx, "text": cue["text"], "effect": "boom",
                     "startSeconds": cue["startSeconds"], "asset": "reddit_ep3/boom.wav", "volume": 0.45},
                ])
            timing = {
                "version": 1, "source_alignment": str(alignment), "cues": cues, "verified": True,
                "sound_effects": {"contract": "story_title_swoosh_plus_boom_per_keyword",
                                  "cue_count": 4, "event_count": 8,
                                  "swoosh_lead_seconds": 0.0, "events": events},
            }
            (ep / "intro_keyword_timing.json").write_text(json.dumps(timing), encoding="utf-8")
            output = segment / "intro_final_remotion_effects.mp4"
            output.write_bytes(b"test-render")
            assets = {
                "reddit_ep3/whoosh.mp3": str(REMOTION / "public" / "reddit_ep3" / "whoosh.mp3"),
                "reddit_ep3/boom.wav": str(REMOTION / "public" / "reddit_ep3" / "boom.wav"),
            }
            proof = {"version": 1, "verified": True,
                     "contract": "story_title_swoosh_plus_boom_per_keyword",
                     "cue_count": 4, "event_count": 8, "events": events, "assets": assets,
                     "rendered_output": str(output.resolve()), "duration_seconds": 8.0,
                     "audio_stream_count": 1,
                     "audio_streams": [{"codec_type": "audio"}]}
            (segment / "intro_keyword_audio_manifest.json").write_text(json.dumps(proof), encoding="utf-8")
            contract = {
                "version": 2, "verified": True, "intro_keyword_sfx_version": 1,
                "intro_keyword_sfx_pairs": 4,
                "intro_keyword_sfx_assets": {"swoosh": "reddit_ep3/whoosh.mp3", "boom": "reddit_ep3/boom.wav"},
                "intro_keyword_text_positions_pct": {"top": 14, "center": 50, "bottom": 86},
            }
            (ep / "title_visual_contract.json").write_text(json.dumps(contract), encoding="utf-8")

            with patch.object(master, "probe", return_value={"streams": [{"codec_type": "audio"}]}):
                self.assertTrue(master._intro_keyword_manifest_ok(ep))
                contract["intro_keyword_text_positions_pct"]["top"] = 8
                (ep / "title_visual_contract.json").write_text(json.dumps(contract), encoding="utf-8")
                self.assertFalse(master._intro_keyword_manifest_ok(ep))

    def test_intro_overlay_keeps_center_and_brings_outer_lines_inward(self):
        source = (REMOTION / "src" / "SynctoonEffects.tsx").read_text(encoding="utf-8")
        self.assertIn("const positions=['14%','50%','86%']", source)
        self.assertIn("frameTime=(seconds:number)=>Math.round(seconds*fps)/fps", source)
        self.assertIn("Audio, OffthreadVideo, Sequence", source)
        self.assertIn("keyWordSfxEvents", source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
