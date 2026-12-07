"""Focused regressions for the channel-original DRS mode; no network/LLM/TTS calls."""
from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(r"F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories")
PY = ROOT / "python"
sys.path.insert(0, str(PY))

import description_builder
import import_local_story
import make_episode_packaging as packaging
import make_episode_title as titles
import original_story_codex as codex_story
import prepare_episode_story_json as story_json


def test_synthetic_source_is_tagged_as_original():
    payload = import_local_story.build_source(
        "I heard a sound. " * 80, "The Door Was Open", "SplitNodeOriginal", "nosleep", 1,
        original_drgekoz=True,
    )
    post = payload[0]["data"]["children"][0]["data"]
    assert post["subreddit"] == "nosleep"
    assert post["author"] == "SplitNodeOriginal"
    assert post["_meta"]["provenance"] == "original-drgekoz"
    assert post["_meta"]["original_work"] is True


def test_story_json_keeps_provenance_and_truthful_age():
    with tempfile.TemporaryDirectory() as td:
        ep = Path(td)
        raw = import_local_story.build_source(
            "I heard a sound. " * 40, "The Door Was Open", "SplitNodeOriginal", "nosleep", 1,
            original_drgekoz=True,
        )
        (ep / "reddit_raw").mkdir()
        (ep / "reddit_raw" / "source_01.json").write_text(json.dumps(raw), encoding="utf-8")
        old_icon = story_json._canonical_icon
        story_json._canonical_icon = lambda *_: "synthetic-icon-test.png"
        try:
            result = story_json.build(ep)
        finally:
            story_json._canonical_icon = old_icon
        assert result[0]["source_provenance"] == "original-drgekoz"
        assert result[0]["original_work"] is True
        assert result[0]["age_label"] == "written for Split Node"


def test_intro_outro_brand_and_cues():
    with mock.patch.object(
        packaging, "local_llm",
        return_value="Personally, what lingered with me is a door left open in the dark. "
                      "Please like, comment what you thought about this story, and subscribe for more original horror from Split Node.",
    ):
        intro = packaging.build_intro([], "original-drgekoz", current_subscriber_count=12345)
        outro = packaging.build_outro([], source_mode="original-drgekoz")
    assert "original story was written by Split Node" in intro
    assert "Ads_Doctor_Melbourne" in intro
    assert "disturbing, unsettling, horrific, and just downright terrifying" in intro
    assert "split node" in outro.casefold()
    assert all(word in outro.casefold() for word in ("like", "comment", "subscribe"))
    cues = packaging.build_intro.last_cues["keywords"]
    assert len(cues) == 4 and len(set(cues)) == 4
    assert all(len(re.findall(r"(?<![\w-])" + re.escape(word) + r"(?![\w-])", intro, re.I)) == 1 for word in cues)
    assert "cannot verify" not in intro.casefold()


def test_original_description_has_rights_block_and_no_source_url():
    with tempfile.TemporaryDirectory() as td:
        ep = Path(td)
        source = ep / "story_01.json"
        source.write_text(json.dumps({
            "title": "The Door Was Open", "author": "SplitNodeOriginal", "subreddit": "nosleep",
            "source_url": "https://www.reddit.com/r/nosleep/comments/local01/fake/",
            "paragraphs": ["I heard a sound. " * 25],
        }), encoding="utf-8")
        (ep / "story_01_transcript.txt").write_text("I heard a sound. " * 25, encoding="utf-8")
        old = packaging.local_llm
        packaging.local_llm = lambda *_a, **_k: "A strange sound becomes a threat in the dark."
        try:
            desc = packaging.build_description_body(ep, packaging.load_stories(ep), "original-drgekoz")
        finally:
            packaging.local_llm = old
        assert "ORIGINAL STORY" in desc
        assert "written by Split Node" in desc
        assert "All rights reserved" in desc
        assert "reddit.com" not in desc.casefold()
        assert "SOURCE STORIES" not in desc

        meta = ep / "description_meta.json"
        meta.write_text(json.dumps({"source_mode": "original-drgekoz", "sources": []}), encoding="utf-8")
        assert description_builder.sources_from_story_json(ep) == []


def test_title_prompt_and_filter_disallow_real_claims():
    rows = [
        {"title": "Original Horror Story: The Door Was Open | Reddit Stories", "click": 9,
         "horror": 9, "curiosity": 9, "search": 8, "fit": 10, "total": 9},
        {"title": "Real Reddit Stories: The Door Was Open", "click": 10,
         "horror": 10, "curiosity": 10, "search": 10, "fit": 10, "total": 10},
    ]
    old = titles.local_llm
    captured = {}
    titles.local_llm = lambda prompt: (captured.setdefault("prompt", prompt) or json.dumps(rows))
    # Replace with an explicit return so the candidate list is valid JSON.
    titles.local_llm = lambda prompt: (captured.update(prompt=prompt) or json.dumps(rows))
    try:
        parsed = titles.generate(Path("."), ["- story_01: The Door Was Open"], 1, "original-drgekoz")
    finally:
        titles.local_llm = old
    assert "one fictional original horror story written by Split Node" in captured["prompt"]
    assert "no Reddit post exists" in captured["prompt"]
    assert "Every candidate must include the exact suffix ' | Original Story by Split Node'" in captured["prompt"]
    assert len(parsed["candidates"]) == 1
    assert "original" in parsed["candidates"][0]["title"].casefold()


def test_codex_prompt_requires_first_person_and_global_skill():
    prompt, target_words = codex_story._build_prompt("A house that remembers", "", 60, [])
    assert codex_story.MODEL == "gpt-6-luna"
    assert codex_story.REASONING_EFFORT == "low"
    assert codex_story.SKILL_PATH.is_file()
    codex_cmd = codex_story._codex_command(Path("C:/tmp"), Path("C:/tmp/out.txt"), [])
    command_text = " ".join(codex_cmd)
    assert "gpt-6-luna" in command_text
    assert 'model_reasoning_effort=low' in command_text
    assert "$horror-writing" in prompt
    assert "first person" in prompt.casefold()
    assert "consistent" in prompt.casefold()
    assert target_words > 500
    title, body = codex_story._parse_title_and_story("The Door\n\nI opened it. I ran.")
    assert title == "The Door" and body == "I opened it. I ran."


def test_codex_preflight_fails_closed_without_model_substitution():
    rejected = subprocess.CompletedProcess(
        args=[], returncode=1, stdout="", stderr=(
            "The 'gpt-6-luna-900k' model is not supported when using Codex with a ChatGPT account.")
    )
    with tempfile.TemporaryDirectory() as td:
        with mock.patch.object(codex_story.subprocess, "run", return_value=rejected):
            try:
                codex_story._codex_model_preflight(Path(td), 10)
            except RuntimeError as exc:
                assert "No fallback model was used" in str(exc)
            else:
                raise AssertionError("unsupported exact Codex model must fail closed")
        assert (Path(td) / "codex_model_preflight.log").is_file()


if __name__ == "__main__":
    for test in (
        test_synthetic_source_is_tagged_as_original,
        test_story_json_keeps_provenance_and_truthful_age,
        test_intro_outro_brand_and_cues,
        test_original_description_has_rights_block_and_no_source_url,
        test_title_prompt_and_filter_disallow_real_claims,
        test_codex_prompt_requires_first_person_and_global_skill,
        test_codex_preflight_fails_closed_without_model_substitution,
    ):
        test()
    print("7 original DrGekoz story mode checks passed; Codex/TTS/render/network were not invoked")
