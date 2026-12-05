"""Contract tests for the 2-3 word additive thumbnail phrase rules (2026-12-05)."""

import unittest

from thumbnail_phrase_rules import (
    MAX_WORDS,
    MIN_WORDS,
    coherent,
    coherent_title_phrase,
    derive_fallback,
    repeats_title,
    review_reason,
)


class ThumbnailPhraseRulesTests(unittest.TestCase):
    def test_word_budget_is_two_to_three(self):
        self.assertEqual((MIN_WORDS, MAX_WORDS), (2, 3))

    def test_accepts_three_word_hook(self):
        words = "Darkness had weight".split()
        self.assertTrue(coherent(words))
        self.assertEqual(review_reason(words), "")

    def test_accepts_two_word_hook(self):
        self.assertTrue(coherent("Still breathing".split()))

    def test_rejects_four_or_more_words(self):
        for phrase in ("The box was still", "I never left that room",
                       "The ones who came out were wrong"):
            with self.subTest(phrase=phrase):
                words = phrase.split()
                self.assertFalse(coherent(words))
                self.assertIn("2-3 words", review_reason(words))

    def test_rejects_single_word(self):
        self.assertFalse(coherent(["Insomnia"]))
        self.assertIn("2-3 words", review_reason(["Insomnia"]))

    def test_rejects_previous_fragment_ending_on_a_function_word(self):
        words = "Fused to the".split()
        self.assertFalse(coherent(words))
        self.assertIn("dangling", review_reason(words))

    def test_rejects_fragment_starting_on_a_joining_word(self):
        words = "To the cellar".split()
        self.assertFalse(coherent(words))
        self.assertIn("starts on a joining word", review_reason(words))

    def test_rejects_dangling_pronoun_ending(self):
        words = "Warned they".split()
        self.assertFalse(coherent(words))
        self.assertIn("pronoun", review_reason(words))

    def test_accepts_contraction_as_one_word(self):
        self.assertTrue(coherent(["Items", "shouldn’t"]))
        self.assertTrue(coherent(["Inside", "shouldn’t", "exist"]))

    def test_repeats_title_detects_a_title_repeat(self):
        title = "I Found a Hidden Room Behind the Wall"
        self.assertTrue(repeats_title(title, "Hidden Room"))
        self.assertTrue(repeats_title(title, "The Hidden Room"))

    def test_repeats_title_at_the_half_boundary(self):
        title = "I Found a Hidden Room"
        # Half of the phrase's content words are already in the title.
        self.assertTrue(repeats_title(title, "Hidden Door"))
        # One of three is below half, so the words add something new.
        self.assertFalse(repeats_title(title, "Hidden Door Creaks"))

    def test_repeats_title_ignores_function_words(self):
        self.assertTrue(repeats_title("The Hidden Room", "The Room"))
        self.assertFalse(repeats_title("The Hidden Room", "The Door"))

    def test_phrase_that_adds_new_information_passes(self):
        title = "I Found a Hidden Room Behind the Wall"
        phrase = "Still Breathing"
        self.assertFalse(repeats_title(title, phrase))
        self.assertTrue(coherent(phrase.split()))
        self.assertEqual(review_reason(phrase.split()), "")

    def test_empty_phrase_is_no_text_not_a_repeat(self):
        self.assertFalse(repeats_title("Anything At All", ""))
        self.assertFalse(repeats_title("Anything At All", "   "))

    def test_derive_fallback_uses_one_coherent_clause_and_drops_part_suffix(self):
        words, phrase = derive_fallback(
            "I'm a furniture mover. My buddy convinced me to flip a storage unit, "
            "but the items inside shouldn’t exist. [Part 5]"
        )
        self.assertEqual(words, ["inside", "shouldn’t", "exist"])
        self.assertEqual(phrase.casefold(), "inside shouldn’t exist")
        self.assertTrue(coherent(words))
        self.assertLessEqual(len(words), MAX_WORDS)

    def test_one_word_title_still_uses_whole_complete_title(self):
        self.assertTrue(coherent_title_phrase(["Insomnia"]))
        self.assertFalse(coherent_title_phrase(["The"]))
        words, phrase = derive_fallback("Insomnia")
        self.assertEqual(words, ["Insomnia"])
        self.assertEqual(phrase, "Insomnia")

    def test_short_complete_title_is_not_a_standalone_phrase(self):
        # A short title is prose, not a 2-3 word hook: it is only usable as the
        # phrase when the generator has confirmed it does not repeat the title.
        self.assertFalse(coherent_title_phrase(["The", "Brooding", "Star"]))
        self.assertTrue(coherent(["Brooding", "Star"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
