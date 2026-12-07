"""Regression coverage for transition prompt leakage."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent))
import make_episode_packaging as packaging


def test_prompt_echo_falls_back_to_grounded_part_transition():
    previous = {"author": "Finnzyy", "title": "The TDC Experiment [Pt1/2]"}
    next_story = {"author": "Finnzyy", "title": "The TDC Experiment [Pt2/2]"}
    old = packaging.local_llm
    packaging.local_llm = lambda prompt, **kwargs: (
        "Task Profile: write a varied transition. Goal: mention the author. "
        "Constraints: return only dialogue. Plan: introduce part 2 next."
    )
    try:
        text = packaging.build_transitions([previous, next_story], ["summary 1", "summary 2"])[0]
    finally:
        packaging.local_llm = old

    assert "Task Profile" not in text
    assert "same author" in text.casefold()
    assert "part 2" in text.casefold()
    assert "u/Finnzyy" in text
    assert "what happens next" in text.casefold()


def test_valid_part_transition_is_preserved():
    previous = {"author": "Finnzyy", "title": "The TDC Experiment [Pt1/2]"}
    next_story = {"author": "Finnzyy", "title": "The TDC Experiment [Pt2/2]"}
    valid = "This next story is part 2 from the same author, u/Finnzyy. Let's find out what happens next."
    old = packaging.local_llm
    packaging.local_llm = lambda prompt, **kwargs: valid
    try:
        text = packaging.build_transitions([previous, next_story], ["summary 1", "summary 2"])[0]
    finally:
        packaging.local_llm = old
    assert text == valid
