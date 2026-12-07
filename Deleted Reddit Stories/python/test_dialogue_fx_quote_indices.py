"""Regression tests for exact quote indices when blank quotes are removed."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dialogue_fx as dfx
import sound_design_planner as sdp


class DialogueFXQuoteIndexTests(unittest.TestCase):
    def test_whitespace_only_quote_is_ignored_but_later_index_is_preserved(self):
        text = 'Narration. "First spoken quote." "   " "Second quote."'
        indexed = dfx._split_dialogue_runs_indexed(text)
        dialogue = [(i, s) for kind, s, i in indexed if kind == "dialogue"]
        self.assertEqual([i for i, _ in dialogue], [1, 3])
        self.assertEqual(len([1 for kind, _ in dfx.split_dialogue_runs(text)
                              if kind == "dialogue"]), 2)

        plan = dfx.plan_paragraph(text, fx=dfx.DEFAULT_FX, quote_fx=[
            {"quote_index": 1, "quote": "First spoken quote.", "preset": "room"},
            {"quote_index": 3, "quote": "Second quote.", "preset": "hall"},
        ])
        self.assertEqual([p["quote_index"] for p in plan.parts
                          if p["kind"] == "dialogue"], [1, 3])

    def test_missing_quote_uses_neutral_room_without_index_shift(self):
        text = '"First." "   " "Third." "Fourth."'
        plan = dfx.plan_paragraph(text, fx={"preset": "dread", "intensity": 0.9}, quote_fx=[
            {"quote_index": 1, "quote": "First.", "preset": "radio", "intensity": 0.8},
            {"quote_index": 3, "quote": "Third.", "preset": "hall", "intensity": 0.7},
        ])
        quoted = [p for p in plan.parts if p["kind"] == "dialogue"]
        self.assertEqual([p["quote_index"] for p in quoted], [1, 3, 4])
        self.assertEqual([p["fx"]["preset"] for p in quoted], ["radio", "hall", "room"])
        self.assertEqual(quoted[-1]["fx"]["intensity"], 0.5)

    def test_cross_paragraph_quote_close_does_not_open_narration(self):
        paragraphs = [
            'I heard the voice say, “You should not go into the mine.',
            'It knows your name,” she whispered. I ran back to the road.'
        ]
        runs = dfx.split_story_dialogue_runs(paragraphs)
        self.assertEqual([kind for kind, _, _ in runs[0]], ["narration", "dialogue"])
        self.assertEqual([kind for kind, _, _ in runs[1]], ["dialogue", "narration"])
        self.assertIn("It knows your name", runs[1][0][1])
        self.assertIn("I ran back to the road", runs[1][1][1])
        planned = dfx.plan_paragraph(
            paragraphs[1], fx=dfx.DEFAULT_FX,
            quote_fx=[{"quote_index": 1, "quote": "It knows your name,",
                       "preset": "hall", "intensity": 0.7}],
            indexed_runs=runs[1])
        dialogue = [p for p in planned.parts if p["kind"] == "dialogue"]
        narration = [p for p in planned.parts if p["kind"] == "narration"]
        self.assertTrue(dialogue and all(p["fx"]["preset"] == "hall" for p in dialogue))
        self.assertTrue(narration and all(p["fx"] is None for p in narration))

    def test_unmatched_closing_quote_never_starts_dialogue(self):
        runs = dfx.split_story_dialogue_runs(['He left.” Then I followed him.'])
        self.assertEqual(runs[0], [("narration", "He left.” Then I followed him.", None)])

    def test_reported_silent_quote_is_not_routed_as_character_speech(self):
        paragraph = "Others gave subtle nods, a silent 'good luck'. The guard opened the door."
        runs = dfx.split_story_dialogue_runs([paragraph])[0]
        self.assertFalse(any(kind == "dialogue" for kind, _, _ in runs))

    def test_plan_phrase_recovers_dialogue_after_quote_glyphs_were_removed(self):
        text = "He doubted what he had just said No promises As if a guard arrived."
        assignments = [{"quote_index": 1, "quote": "No promises", "preset": "room"}]
        runs = dfx.indexed_runs_from_quote_assignments(text, assignments)
        self.assertIsNotNone(runs)
        dialogue = [run for run in runs if run[0] == "dialogue"]
        self.assertEqual(dialogue, [("dialogue", "No promises", 1)])
        plan = dfx.plan_paragraph(text, fx=dfx.DEFAULT_FX,
                                  quote_fx=assignments, indexed_runs=runs)
        self.assertEqual([p["text"] for p in plan.parts if p["kind"] == "dialogue"],
                         ["No promises"])

    def test_plan_phrase_requires_unique_exact_word_sequence(self):
        assignments = [{"quote_index": 1, "quote": "No promises", "preset": "room"}]
        self.assertIsNone(dfx.indexed_runs_from_quote_assignments(
            "No promises, then again: no promises.", assignments))

    def test_sound_plan_finds_quote_fragment_across_paragraph_boundary(self):
        rows = sdp._dialogue_occurrences([
            'The voice said, “Stay behind me.',
            'I will keep you safe,” she answered. I believed her.'
        ])
        self.assertEqual(rows[0], [(1, "Stay behind me.")])
        self.assertEqual(rows[1], [(1, "I will keep you safe,")])

    def test_tts_plans_cross_paragraph_quote_as_dialogue_not_narration(self):
        paragraphs = [
            'She whispered, “I can\'t get out',
            'and I can hear it,” I wrote in my journal.'
        ]
        indexed = dfx.split_story_dialogue_runs(paragraphs)
        occurrences = sdp._dialogue_occurrences(paragraphs)
        for para_num, (para, runs) in enumerate(zip(paragraphs, indexed)):
            quote_fx = [{"quote_index": idx, "quote": quote,
                         "preset": "radio", "intensity": 0.5}
                        for idx, quote in occurrences[para_num]]
            plan = dfx.plan_paragraph(para, fx=dfx.DEFAULT_FX,
                                      quote_fx=quote_fx, indexed_runs=runs)
            dialogue = [part for part in plan.parts if part["kind"] == "dialogue"]
            narration = [part for part in plan.parts if part["kind"] == "narration"]
            self.assertTrue(dialogue)
            self.assertTrue(all(part["fx"]["preset"] == "radio" for part in dialogue))
            self.assertTrue(all(part["fx"] is None for part in narration))



if __name__ == "__main__":
    unittest.main(verbosity=2)
