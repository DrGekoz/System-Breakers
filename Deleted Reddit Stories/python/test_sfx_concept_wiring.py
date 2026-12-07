"""Regression tests for the expanded story-concept detector."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))

import sound_design_planner as planner  # noqa: E402


def test_pipeline_prompt_does_not_inherit_wrong_legacy_aliases() -> None:
    from sfx_concepts import pipeline_prompt
    assert pipeline_prompt("door open") == "door open"
    assert pipeline_prompt("glass break") == "glass break"
    assert pipeline_prompt("shower") == "shower running"
    assert pipeline_prompt("crowd murmur") == "crowd murmur"


def test_storm_synonym_triggers_thunder_once() -> None:
    cues = planner.detect_story_actions(["A storm rolled in and thunder cracked overhead."])
    thunder = [c for c in cues if c["prompt"] == "thunder"]
    assert len(thunder) == 1, cues
    assert thunder[0]["anchor"].casefold() in {"storm", "thunder"}


def test_action_and_object_synonyms_are_detected() -> None:
    cues = planner.detect_story_actions([
        "I walked across the room, then opened the door and heard glass break."])
    prompts = [c["prompt"] for c in cues]
    assert "footsteps" in prompts, cues
    assert "door open" in prompts or "door opening" in prompts, cues
    assert "glass break" in prompts or "glass breaking" in prompts, cues


def test_surface_specific_footsteps_replace_generic_walking() -> None:
    cues = planner.detect_story_actions(["I walked over the gravel road."])
    steps = [c for c in cues if "footstep" in c["prompt"]]
    assert len(steps) == 1, cues
    assert steps[0]["prompt"] == "gravel footsteps", cues
    assert steps[0]["anchor"] == "gravel", cues


def test_ambience_and_animal_context_avoid_false_positives() -> None:
    cues = planner.detect_story_actions(["She took a shower while the wind howled."])
    prompts = [c["prompt"] for c in cues]
    assert "dog barking" not in prompts, cues
    assert "shower running" in prompts, cues
    dog = planner.detect_story_actions(["The dog barked at the door."])
    assert any(c["prompt"] == "dog barking" for c in dog), dog


def test_ambient_terms_are_not_duplicate_one_shots() -> None:
    cues = planner.detect_story_actions(["Heavy rain and wind filled the forest."])
    prompts = [c["prompt"] for c in cues]
    assert "rain" not in prompts, cues
    assert "wind" not in prompts, cues
    assert "forest ambience" not in prompts, cues


if __name__ == "__main__":
    checks = [test_pipeline_prompt_does_not_inherit_wrong_legacy_aliases,
              test_storm_synonym_triggers_thunder_once,
              test_action_and_object_synonyms_are_detected,
              test_surface_specific_footsteps_replace_generic_walking,
              test_ambience_and_animal_context_avoid_false_positives,
              test_ambient_terms_are_not_duplicate_one_shots]
    for check in checks:
        check()
        print("[PASS]", check.__name__)
    print(f"{len(checks)}/{len(checks)} passed")
