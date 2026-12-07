import json
import tempfile
import time
from pathlib import Path

from PIL import Image

import generate_reddit_comment_cards as cards


def test_selected_thread_receipt_renders_cards_when_cached_reddit_rows_are_nested():
    scratch = Path(r"C:/Users/josep/AppData/Local/hermes/cache/scratch")
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="drs-selected-thread-cards-", dir=scratch) as td:
        episode = Path(td)
        raw_dir = episode / "reddit_raw"
        raw_dir.mkdir()
        comments = [
            {"id": "top", "author": "commenter", "body": "The selected top-level comment.",
             "score": 3, "created_utc": time.time()},
            {"id": "reply", "author": "op", "body": "The selected reply from the OP.",
             "score": 1, "created_utc": time.time()},
        ]
        raw = [
            {"data": {"children": [{"data": {"title": "Fixture", "subreddit": "nosleep"}}]}},
            {"data": {"children": [{"data": {"kind": "t1", "data": {
                "id": "different-wrapper-id", "author": "other",
                "body": "An unselected comment.", "score": 1,
            }}}]}},
        ]
        (raw_dir / "source_02.json").write_text(json.dumps(raw), encoding="utf-8")
        state = {"story_sources": [{}, {"selected_comments": [],
                                      "selected_threads": [{"comments": comments}]}]}
        (episode / "master_pipeline_state.json").write_text(json.dumps(state), encoding="utf-8")

        cards.render(episode, 2)

        images = sorted((episode / "cards/story_02/comments").glob("comment_*.png"))
        assert len(images) == len(comments)


def test_selected_comment_receipt_renders_cards_when_raw_top_level_ids_do_not_match():
    scratch = Path(r"C:/Users/josep/AppData/Local/hermes/cache/scratch")
    scratch.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="drs-selected-comment-cards-", dir=scratch) as td:
        episode = Path(td)
        raw_dir = episode / "reddit_raw"
        raw_dir.mkdir()
        raw = [
            {"data": {"children": [{"data": {
                "title": "Fixture", "selftext": "Story", "author": "op",
                "subreddit": "nosleep",
            }}]}},
            {"data": {"children": [{"kind": "t1", "data": {
                "id": "wrapped-id", "author": "other-user",
                "body": "A comment not selected for this narration.", "score": 1,
                "created_utc": time.time(),
            }}]}},
        ]
        (raw_dir / "source_02.json").write_text(json.dumps(raw), encoding="utf-8")
        selected = [
            {
                "id": "selected-top-level", "parent_id": "t3_post",
                "author": "selected-user", "body": "This is the exact selected comment spoken in the episode.",
                "score": 4, "created_utc": time.time(), "depth": 0,
            },
            {
                "id": "selected-reply", "parent_id": "t1_selected-top-level",
                "author": "op", "body": "This is the selected reply included in the narration.",
                "score": 2, "created_utc": time.time(), "depth": 1,
            },
        ]
        state = {"story_sources": [{}, {"selected_comments": selected, "selected_threads": []}]}
        (episode / "master_pipeline_state.json").write_text(json.dumps(state), encoding="utf-8")

        cards.render(episode, 2)

        output = episode / "cards" / "story_02" / "comments"
        images = sorted(output.glob("comment_*.png"))
        assert len(images) == len(selected)
        for image_path in images:
            with Image.open(image_path) as image:
                assert image.size == (2560, 1440)
                assert image.getchannel("A").getbbox() is not None
