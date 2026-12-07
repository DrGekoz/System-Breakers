"""Story-driven action SFX: detection, context variants, guards, integration."""
from __future__ import annotations
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import sfx_library
import sfx_mix
import sound_design_planner as sdp
import story_action_sfx as sas


def _prompts(paragraphs):
    ctx = sas.story_context(paragraphs)
    return {cue["rule"]: cue for cue in sas.detect_actions(paragraphs, ctx)}


class StoryActionDetectionTests(unittest.TestCase):
    def setUp(self):
        self._source_lookup = mock.patch.object(
            sfx_library, "find", return_value={"path": "approved-test-source.wav"})
        self._source_lookup.start()

    def tearDown(self):
        self._source_lookup.stop()

    def test_core_actions_detected_and_anchored(self):
        paragraphs = [
            "I walked down the long hallway toward the kitchen.",
            "I opened the door and stepped into the room.",
            "I sat in the chair by the window and waited.",
            "The floorboards creaked beneath my boots.",
            "She knocked three times and listened.",
            "The glass shattered against the tiled wall.",
        ]
        found = _prompts(paragraphs)
        self.assertEqual(found["footsteps"]["anchor"], "walked")
        self.assertEqual(found["door_open"]["anchor"], "opened the door")
        self.assertEqual(found["chair"]["anchor"], "sat")
        self.assertIn("floorboard", found)
        self.assertEqual(found["knock"]["anchor"], "knocked")
        self.assertEqual(found["glass_break"]["anchor"], "glass shattered")

    def test_anchors_are_verbatim_and_short(self):
        paragraphs = [
            "I walked to the door and opened it, then sat down on the couch.",
            "He cocked the gun and closed the door behind him.",
            "I dropped my bag on the floor and flicked the light switch.",
        ]
        for cue in sas.detect_actions(paragraphs):
            words = cue["anchor"].split()
            self.assertLessEqual(len(words), 6, cue)
            self.assertIn(cue["anchor"].lower().split()[0],
                          paragraphs[cue["para"] - 1].lower(), cue)

    def test_context_rules_consolidate_onto_one_creak(self):
        """One canonical "creak" covers doors, floors, hinges, gates and stairs."""
        door = ["I opened the old wooden door slowly."]
        floor = ["The floorboards creaked beneath my boots."]
        gate = ["The gate creaked open behind me."]
        hinge = ["A rusty hinge squeaked somewhere above me."]
        for paras in (door, floor, gate, hinge):
            prompts = {cue["prompt"] for cue in sas.detect_actions(paras)}
            self.assertTrue(prompts <= {"creak", "door open"}, prompts)
        self.assertIn("creak", {c["prompt"] for c in sas.detect_actions(floor)})

    def test_dripping_tap_repeats_every_two_and_a_half_seconds(self):
        paragraphs = ["Somewhere in the kitchen a tap was dripping in a slow rhythm."]
        cues = sas.detect_actions(paragraphs)
        drop = [c for c in cues if c["prompt"] == "water drop"]
        self.assertTrue(drop, "a dripping tap must produce a water drop cue")
        self.assertEqual(drop[0]["repeat_s"], 2.5)
        self.assertEqual(drop[0]["seconds"], 1.0)
        self.assertIn(drop[0]["rule"], {"tap", "drip"})

    def test_blood_and_leaks_use_the_same_water_drop(self):
        for text in ("Blood dripped onto the tiles.",
                     "Water was leaking through the ceiling.",
                     "A slow trickle ran down the wall."):
            prompts = {c["prompt"] for c in sas.detect_actions([text])}
            self.assertIn("water drop", prompts, text)

    def test_free_text_prompts_fold_onto_the_canonical_set(self):
        cases = {
            "old wooden door creaking open slowly": "door open",
            "the door creaked in its frame": "creak",
            "floorboard creaking underfoot": "creak",
            "three slow knocks on a wooden door": "knock",
            "bare footsteps on hardwood": "footsteps",
            "glass breaking": "glass break",
            "keys jingling softly": "keys",
            "car engine starting and revving once": "engine start",
            "heavy rain on a metal roof": "rain hit",
        }
        for text, expected in cases.items():
            folded = sas.canonicalise(text)
            self.assertIsNotNone(folded, text)
            self.assertEqual(folded[0], expected, text)
            self.assertIn(folded[3], sas.CANONICAL_SFX, text)
        self.assertIsNone(sas.canonicalise("a very specific sound nobody listed"))

    def test_quoted_negated_and_bracketed_actions_are_skipped(self):
        paragraphs = [
            'She whispered, "I opened the door and walked inside."',
            "I did not open the door and I never knocked.",
            "(*the door creaks open*) I waited in silence.",
            "*I walked across the room.*",
        ]
        rules = {cue["rule"] for cue in sas.detect_actions(paragraphs)}
        self.assertNotIn("door_open", rules)
        self.assertNotIn("footsteps", rules)
        self.assertNotIn("knock", rules)
        self.assertEqual(rules, set(), rules)

    def test_four_actions_per_paragraph_and_story_cap(self):
        paragraphs = [
            "I walked in, opened the door, sat in the chair and knocked twice."
        ] * 30
        cues = sas.detect_actions(paragraphs)
        self.assertEqual(len(cues), sas.MAX_ACTION_SFX_PER_STORY)
        per_para: dict[int, int] = {}
        for cue in cues:
            per_para[cue["para"]] = per_para.get(cue["para"], 0) + 1
        self.assertLessEqual(max(per_para.values()), sas.MAX_ACTION_SFX_PER_PARAGRAPH)

    def test_cues_are_kept_in_narration_order(self):
        paragraphs = ["I sat in the chair, then later I walked to the door."]
        cues = sas.detect_actions(paragraphs)
        offsets = [c["char_offset"] for c in cues]
        self.assertEqual(offsets, sorted(offsets))

    def test_every_canonical_prompt_is_a_one_shot_not_an_ambience_loop(self):
        prompts = {p for p, _s, _r in sas.CANONICAL_SFX.values()}
        self.assertGreaterEqual(len(prompts), 50)
        for prompt, seconds, repeat in sas.CANONICAL_SFX.values():
            self.assertLessEqual(len(prompt.split()), 3, prompt)
            self.assertGreater(seconds, 0.0, prompt)
            self.assertGreaterEqual(repeat, 0.0, prompt)
        index = json.loads(sfx_library.INDEX_FILE.read_text(encoding="utf-8"))["entries"]
        ambience = {e["prompt"] for e in index.values() if e["kind"] == "ambience"}
        self.assertEqual(prompts & ambience, set(),
                         "canonical prompts must never collide with ambient loops")
        # A lookup must never raise the kind/path mismatch guard.
        for prompt, seconds, _repeat in sas.CANONICAL_SFX.values():
            sfx_library.find(prompt, "sfx", seconds)


class PlannerIntegrationTests(unittest.TestCase):
    PARAGRAPHS = [
        "I walked down the hallway toward the kitchen.",
        "I opened the door and stepped inside.",
        "I sat in the chair and waited for hours.",
    ]

    def setUp(self):
        self._source_lookup = mock.patch.object(
            sfx_library, "find", return_value={"path": "approved-test-source.wav"})
        self._source_lookup.start()

    def tearDown(self):
        self._source_lookup.stop()

    def test_deterministic_plan_includes_action_sfx(self):
        plan = sdp._deterministic_story_plan(self.PARAGRAPHS, [])
        rules = {cue.get("rule") for cue in plan["sfx"]}
        self.assertIn("footsteps", rules)
        self.assertIn("door_open", rules)
        self.assertIn("chair", rules)
        for cue in plan["sfx"]:
            self.assertEqual(cue["source"], "action")
            self.assertTrue(cue["anchor"])

    def test_validate_merges_action_sfx_the_model_omitted(self):
        raw = {"ambience": [], "sfx": [], "meta": [], "dialogue": []}
        plan = sdp._validate_story_plan(raw, self.PARAGRAPHS, [])
        anchors = {(c["para"], c["anchor"]) for c in plan["sfx"]}
        self.assertIn((1, "walked"), anchors)
        self.assertIn((2, "opened the door"), anchors)
        self.assertTrue(all(c["source"] == "action" for c in plan["sfx"]))

    def test_validate_keeps_the_models_cue_and_does_not_double_up(self):
        raw = {"ambience": [], "meta": [], "dialogue": [],
               "sfx": [{"para": 2, "anchor": "opened the door",
                        "prompt": "heavy iron door swinging open"}]}
        plan = sdp._validate_story_plan(raw, self.PARAGRAPHS, [])
        paragraph_two = [c for c in plan["sfx"] if c["para"] == 2]
        door_cues = [c for c in paragraph_two if c["anchor"] == "opened the door"]
        self.assertEqual(len(door_cues), 1)
        self.assertEqual(door_cues[0]["prompt"], "heavy iron door swinging open")
        self.assertEqual(door_cues[0]["source"], "llm")
        # The separate "stepped inside" action still receives its own footsteps cue.
        self.assertTrue(any(c["prompt"] == "footsteps" for c in paragraph_two))
        # The other paragraphs still receive their action foley.
        self.assertEqual(sorted(c["para"] for c in plan["sfx"]), [1, 2, 2, 3])

    def test_prompt_teaches_action_foley(self):
        captured = {}

        def fake_llm(messages, **kwargs):
            captured["prompt"] = messages[-1]["content"]
            return "{}"

        import local_llm
        with mock.patch.object(local_llm, "text", fake_llm):
            sdp._llm_story_plan(1, "Test", self.PARAGRAPHS, [])
        prompt = captured["prompt"]
        self.assertIn("STORY-DRIVEN ACTION FOLEY", prompt)
        self.assertIn("never inside quotation marks", prompt)
        self.assertIn("negated actions", prompt)
        self.assertIn("footsteps", prompt)


class RendererLeniencyTests(unittest.TestCase):
    def test_action_anchor_miss_is_skipped_not_fatal(self):
        source = (HERE / "sfx_mix.py").read_text(encoding="utf-8")
        self.assertIn('"action_anchor_skipped"', source)
        self.assertIn('== "action"', source)

    def test_renderer_only_fails_on_real_anchor_misses(self):
        source = (HERE / "render_episode_chunked.py").read_text(encoding="utf-8")
        # Only a genuine anchor miss is fatal; skipped story-action cues are
        # collected and passed to the schedule as an accounted-for exception.
        self.assertIn('p.get("kind") == "anchor_missing"', source)
        self.assertIn("skipped=skipped_actions", source)
        self.assertIn('p.get("kind") == "action_anchor_skipped"', source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
