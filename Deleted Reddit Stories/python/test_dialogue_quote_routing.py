import re
import dialogue_fx
from dialogue_fx import split_dialogue_runs


def kinds(text): return [x[0] for x in split_dialogue_runs(text)]


def test_attributed_double_quote_is_dialogue():
    assert kinds('He said, "come here."') == ['narration','dialogue']


def test_single_quote_dialogue_with_internal_apostrophe():
    runs=split_dialogue_runs("He said, 'got the author's writing style like this'.")
    assert [x[0] for x in runs] == ['narration','dialogue','narration']
    assert "author's" in runs[1][1]


def test_quote_before_said_is_dialogue():
    runs=split_dialogue_runs("'Come here,' she said.")
    assert 'dialogue' in kinds("'Come here,' she said.")


def test_quoted_term_embedded_in_narration_is_not_dialogue():
    assert kinds("The phrase 'living unit' was strange.") == ['narration']
    assert kinds('That was "important" to her.') == ['narration']
    plan=dialogue_fx.plan_paragraph('The phrase "living unit" was strange.')
    assert plan.parts[0]["kind"] == "narration"


def test_lexical_apostrophes_never_open_quotes():
    assert kinds("The author's don't know it's O'Neil.") == ['narration']


def test_unmatched_and_inline_examples_fail_safe_to_narration():
    assert kinds("He said, 'unfinished") == ['narration']
    assert kinds("The author uses 'like this' in the text.") == ['narration']


def test_single_quote_standalone_block_and_curly_quotes():
    assert kinds("'Leave now.'") == ['dialogue']
    assert kinds("‘Leave now.’") == ['dialogue']


def test_quotes_adjacent_without_attribution_are_narration():
    assert kinds("Terms 'alpha' and 'beta' appear.") == ['narration']


def test_two_character_exchange_allows_missing_attributions_after_setup():
    runs=split_dialogue_runs('He said, "Go." "Why?" "Just do it."')
    assert [k for k,_ in runs].count("dialogue") == 3


def test_dialogue_exchange_resets_after_intervening_narration():
    runs=split_dialogue_runs('He said, "Go." She looked away. "The word go was printed."')
    assert [k for k,_ in runs].count("dialogue")==1
    assert runs[-1][0]=="narration"

    assert kinds('The word "hello" was printed.') == ['narration']

def test_nested_quoted_term_remains_inside_attributed_dialogue():
    runs=split_dialogue_runs("She said, 'The label is \"living unit\".'")
    assert 'dialogue' in [x[0] for x in runs]
