"""CreepyPasta Wiki episodes retain exact source attribution, not Reddit claims."""
import importlib.util
import sys
from pathlib import Path

ROOT = Path(r"F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/python")
spec = importlib.util.spec_from_file_location("fandom_packaging_under_test", ROOT / "make_episode_packaging.py")
packaging = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = packaging
spec.loader.exec_module(packaging)


def test_fandom_outro_credits_source_without_claiming_reddit_author(monkeypatch, tmp_path):
    story = {
        "index": 1,
        "file": str(tmp_path / "story_01.json"),
        "title": "A Forest Search",
        "author": "CreepyPasta Wiki",
        "subreddit": "creepypasta",
        "source_url": "https://creepypasta.fandom.com/wiki/A_Forest_Search",
        "video_type": "creepypasta_fandom_wiki",
    }
    monkeypatch.setattr(packaging, "local_llm", lambda *a, **k: "Thank you for listening. Please like, comment, and subscribe for more.")
    result = packaging.build_outro([story], source_mode="linked-real", episode_dir=tmp_path, recommendation={})
    low = result.casefold()
    assert "creepypasta wiki" in low
    assert "creative commons" in low
    assert "reddit" not in low
    assert "follow" not in low and "upvot" not in low
    assert "thinking process" not in low
    assert "pinned comment" not in low


def test_fandom_episode_kind_is_not_downgraded(tmp_path):
    spec = importlib.util.spec_from_file_location("fandom_run_episode", ROOT / "run_episode.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    assert module._write_episode_kind(tmp_path, confession=False, fandom=True) == "creepypasta_fandom_wiki"
    assert module._write_episode_kind(tmp_path, confession=False, fandom=False) == "creepypasta_fandom_wiki"


def test_fandom_description_credits_source_and_does_not_claim_reddit(monkeypatch, tmp_path):
    story = {
        "index": 1,
        "file": str(tmp_path / "story_01.json"),
        "title": "A Forest Search",
        "author": "CreepyPasta Wiki",
        "subreddit": "creepypasta",
        "source_url": "https://creepypasta.fandom.com/wiki/A_Forest_Search",
        "video_type": "creepypasta_fandom_wiki",
    }
    monkeypatch.setattr(packaging, "local_llm", lambda *a, **k: "A search through a forest takes a disturbing turn.")
    result = packaging.build_description_body(tmp_path, [story], source_mode="linked-real").casefold()
    assert "https://creepypasta.fandom.com/wiki/a_forest_search" in result
    assert "creative commons" in result
    assert "reddit" not in result


def test_fandom_title_generation_never_claims_reddit(monkeypatch, tmp_path):
    import json
    title_path = ROOT / "make_episode_title.py"
    title_spec = importlib.util.spec_from_file_location("fandom_title_under_test", title_path)
    title_module = importlib.util.module_from_spec(title_spec)
    sys.modules[title_spec.name] = title_module
    title_spec.loader.exec_module(title_module)
    source_title = "I'm a Search and Rescue Officer for the US Forest Service, I Have Some Stories to Tell"
    (tmp_path / "narrative_config.json").write_text(json.dumps({"video_type": "creepypasta_fandom_wiki"}), encoding="utf-8")
    candidate = {"title": source_title, "click": 9, "horror": 9, "curiosity": 9, "search": 8, "fit": 10, "total": 9, "reason": "accurate source title"}
    prompts = []
    monkeypatch.setattr(title_module, "local_llm", lambda prompt, **kwargs: prompts.append(prompt) or json.dumps([candidate]))
    result = title_module.generate(tmp_path, [source_title], 1, "linked-real")
    assert result["candidates"][0]["title"] == source_title
    assert result["candidates"][0]["contains_reddit_stories"] is False
    assert "must contain the exact phrase 'Reddit Stories'" not in prompts[0]
    assert "Creative Commons" in prompts[0]


def test_fandom_episode_uses_non_reddit_playlist(tmp_path):
    import json
    spec = importlib.util.spec_from_file_location("fandom_playlist_under_test", ROOT / "youtube_playlists.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    (tmp_path / "episode_kind.json").write_text(json.dumps({"kind": "creepypasta_fandom_wiki"}), encoding="utf-8")
    assert module.playlist_title_for(tmp_path) == "CreepyPasta Stories"


def test_fandom_card_mode_is_separate_from_linked_real_source_mode(tmp_path):
    import json
    card_prep = ROOT / "prepare_story_manifest_cards.py"
    card_spec = importlib.util.spec_from_file_location("fandom_card_prep", card_prep)
    module = importlib.util.module_from_spec(card_spec)
    sys.modules[card_spec.name] = module
    card_spec.loader.exec_module(module)
    (tmp_path / "episode_kind.json").write_text(
        json.dumps({"kind": "creepypasta_fandom_wiki"}), encoding="utf-8")
    assert module.card_presentation_mode(tmp_path, "linked-real") == "creepypasta-fandom-wiki"


def test_fandom_card_renderer_does_not_require_a_subreddit_icon(tmp_path):
    import json
    card_path = ROOT / "generate_reddit_cards.py"
    card_spec = importlib.util.spec_from_file_location("fandom_cards", card_path)
    module = importlib.util.module_from_spec(card_spec)
    sys.modules[card_spec.name] = module
    card_spec.loader.exec_module(module)
    (tmp_path / "story_01.json").write_text(json.dumps({
        "title": "A Forest Search", "author": "CreepyPasta Wiki", "subreddit": "creepypasta"
    }), encoding="utf-8")
    (tmp_path / "tts_manifest.json").write_text(json.dumps({"parts": [{
        "kind": "story", "story": 1, "paragraph_index": 1,
        "text": "A search in the forest leads to something unsettling."
    }]}), encoding="utf-8")
    module.render(tmp_path, "creepypasta-fandom-wiki")
    from PIL import Image
    with Image.open(tmp_path / "cards" / "story_01" / "group_0001.png") as image:
        assert image.size == (2560, 1440)
        assert image.mode == "RGBA"


def test_fandom_intro_is_single_story_and_never_calls_it_reddit(monkeypatch, tmp_path):
    import re
    story = {
        "index": 1,
        "file": str(tmp_path / "story_01.json"),
        "title": "A Forest Search",
        "author": "CreepyPasta Wiki",
        "subreddit": "creepypasta",
        "source_url": "https://creepypasta.fandom.com/wiki/A_Forest_Search",
        "video_type": "creepypasta_fandom_wiki",
    }
    seen = {}
    def fake_llm(prompt, **kwargs):
        seen["prompt"] = prompt
        exclamation = re.search(r'Include this exact exclamation, written verbatim word-for-word: "([^"]+)"', prompt).group(1)
        cues = re.search(r"exact order: ([a-z-]+), ([a-z-]+), ([a-z-]+),\s*and just downright ([a-z-]+)", prompt)
        words = cues.groups()
        return (packaging.INTRO_GREETING + " Tonight, this story is here. "
                + f"This story is {words[0]}, {words[1]}, {words[2]}, and just downright {words[3]}. "
                + exclamation + " Please put on headphones, like the video, comment, subscribe, lock your doors, and pour something warm.")
    monkeypatch.setattr(packaging, "local_llm", fake_llm)
    intro = packaging.build_intro([story], "linked-real", 3600, current_subscriber_count=100,
                                  theme="creepypasta_fandom_wiki", story_summaries=["Forest search story"])
    assert "reddit" not in intro.casefold()
    assert "this story is" in intro.casefold()
    assert "these stories are" not in intro.casefold()
    assert "do not describe it as a reddit post" in seen["prompt"].casefold()


def test_fandom_intro_deterministic_fallback_is_still_source_correct(monkeypatch, tmp_path):
    story = {
        "index": 1,
        "file": str(tmp_path / "story_01.json"),
        "title": "A Forest Search",
        "author": "CreepyPasta Wiki",
        "subreddit": "creepypasta",
        "source_url": "https://creepypasta.fandom.com/wiki/A_Forest_Search",
        "video_type": "creepypasta_fandom_wiki",
    }
    monkeypatch.setattr(packaging, "local_llm", lambda *a, **k: "invalid")
    intro = packaging.build_intro([story], "linked-real", 3600, current_subscriber_count=100,
                                  theme="creepypasta_fandom_wiki", story_summaries=["Forest search story"])
    assert "reddit" not in intro.casefold()
    assert "this story is" in intro.casefold()
    assert "full-length creepypasta story" in intro.casefold()
    assert "1 hour" in intro.casefold()
    assert "these accounts are" not in intro.casefold()
    assert all(term in intro.casefold() for term in ("like", "comment", "subscribe", "headphones", "lock", "warm"))


def test_queue_routes_fandom_url_and_can_force_repackage():
    sys.path.insert(0, str(ROOT))
    import run_queue
    command = run_queue.run_episode_cmd(31, ["package"], force_package=True)
    assert "--fandom-url" in command
    assert "https://creepypasta.fandom.com/wiki/I%27m_a_Search_and_Rescue_Officer_for_the_US_Forest_Service%2C_I_Have_Some_Stories_to_Tell" in command
    assert "--force-package" in command


def test_forced_packaging_also_forces_title_refresh(monkeypatch, tmp_path):
    sys.path.insert(0, str(ROOT))
    import run_episode
    calls = []
    monkeypatch.setattr(run_episode, "run", lambda command, stage: calls.append((command, stage)))
    run_episode.stage_package(tmp_path, extended_outro=False, force=True)
    title_call, stage_name = calls[-1]
    assert stage_name == "package-title"
    assert "--force" in title_call

