"""Pure logic checks for sentence-scoped DRS Higgs actions and quote FX routing."""
from __future__ import annotations
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SB = ROOT.parent
for p in (ROOT, ROOT / "python", SB):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import dialogue_fx
import tts_client
import master_episode_pipeline as pipeline


def test_only_the_tagged_sentence_gets_direction_mode():
    text = "The floor creaked. (whispers) Someone is behind the wall. I stayed still."
    pieces = pipeline._split_action_scoped_tts_text(text)
    assert len(pieces) == 3, pieces
    assert pieces[0] == "The floor creaked. "
    assert pieces[1] == "(whispers) Someone is behind the wall. "
    assert pieces[2] == "I stayed still."
    assert [bool(tts_client._instruction_for_text(p)) for p in pieces] == [False, True, False]


def test_quote_start_action_stays_dialogue_and_gets_quote_fx_plan():
    text = 'I heard a voice. (chuckles) “I know what you did. Keep quiet.”'
    indexed = dialogue_fx.split_story_dialogue_runs(
        [text], voice_action_tags=tts_client.DOCUMENTED_AUDIO_TAGS)[0]
    dialogue = [r for r in indexed if r[0] == "dialogue"]
    narration = [r for r in indexed if r[0] == "narration"]
    assert len(dialogue) == 1, indexed
    assert len(narration) == 1, indexed
    assert dialogue[0][1].startswith("(chuckles) “"), dialogue[0]
    assert tts_client._instruction_for_text(dialogue[0][1]) == tts_client.VOICE_ACTION_INSTRUCTIONS["chuckles"]
    plan = dialogue_fx.plan_paragraph(
        text,
        fx={"preset": "hall", "intensity": 0.6},
        quote_fx=[{"quote_index": 1, "quote": "I know what you did. Keep quiet.",
                   "preset": "radio", "intensity": 0.8}],
        indexed_runs=indexed,
        voice_action_tags=tts_client.DOCUMENTED_AUDIO_TAGS)
    spoken = [p for p in plan.parts if p["kind"] == "dialogue"]
    assert len(spoken) == 1, plan.parts
    assert spoken[0]["fx"]["preset"] == "radio", spoken[0]
    scoped = pipeline._split_action_scoped_tts_text(spoken[0]["text"])
    assert sum(bool(tts_client._instruction_for_text(p)) for p in scoped) == 1, scoped


def test_unapproved_parenthetical_stays_narration_and_gets_no_direction():
    text = "I heard a voice. (my brother) He said to stay quiet."
    indexed = dialogue_fx.split_story_dialogue_runs(
        [text], voice_action_tags=tts_client.DOCUMENTED_AUDIO_TAGS)[0]
    assert all(kind == "narration" for kind, _text, _idx in indexed), indexed
    assert tts_client._instruction_for_text(text) is None


if __name__ == "__main__":
    test_only_the_tagged_sentence_gets_direction_mode()
    test_quote_start_action_stays_dialogue_and_gets_quote_fx_plan()
    test_unapproved_parenthetical_stays_narration_and_gets_no_direction()
    print("PASS: sentence-scoped expression and dialogue FX routing")
