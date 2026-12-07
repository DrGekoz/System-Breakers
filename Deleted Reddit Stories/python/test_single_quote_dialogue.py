import unittest
import dialogue_fx


class TestSingleQuoteDialogue(unittest.TestCase):
    def _runs(self, text):
        return dialogue_fx.split_dialogue_runs(text)

    def test_double_and_single_quoted_dialogue(self):
        runs=dialogue_fx.split_dialogue_runs('He said, \'like this\'. Then "again".')
        self.assertEqual([x[0] for x in runs], ['narration','dialogue','narration','dialogue','narration'])
        self.assertEqual(runs[1][1], "like this")
        self.assertEqual(runs[3][1], "again")

    def test_contraction_inside_single_quoted_dialogue(self):
        runs=self._runs("He said, 'got the author's writing style like this'.")
        self.assertIn(('dialogue', "got the author's writing style like this"), runs)

    def test_narration_contractions_are_not_dialogue(self):
        runs=dialogue_fx.split_dialogue_runs("The author's writing style was familiar; it's distinct.")
        self.assertEqual(runs, [('narration', "The author's writing style was familiar; it's distinct.")])

    def test_unmatched_single_quote_stays_narration(self):
        self.assertEqual(dialogue_fx.split_dialogue_runs("He said, 'unfinished words"), [('narration', "He said, 'unfinished words")])

    def test_unattributed_embedded_quote_stays_narration(self):
        self.assertEqual(dialogue_fx.split_dialogue_runs("That author uses 'like this' in the writing style."), [('narration', "That author uses 'like this' in the writing style.")])
