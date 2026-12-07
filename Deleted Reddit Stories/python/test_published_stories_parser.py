import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from published_stories import parse_description


def test_parses_numbered_author_url_rows_and_uses_matching_chapters():
    description = """SOURCE STORIES
1. u/Alice — https://www.reddit.com/r/confessions/comments/abc123/a_story/
2. u/Bob — https://www.reddit.com/r/nosleep/comments/def456/another_story/

CHAPTERS
0:00 - Intro
0:55 - The first exact chapter title
4:20 - The second exact chapter title

Tags:
reddit stories
"""
    assert parse_description(description) == [
        {"title": "The first exact chapter title", "author": "Alice", "sub": "confessions",
         "url": "https://www.reddit.com/r/confessions/comments/abc123/a_story/", "post_id": "abc123"},
        {"title": "The second exact chapter title", "author": "Bob", "sub": "nosleep",
         "url": "https://www.reddit.com/r/nosleep/comments/def456/another_story/", "post_id": "def456"},
    ]


def test_parses_non_reddit_story_source_with_chapter_title():
    description = """CREATIVE COMMONS SOURCE CREDIT
- The Forest Rescue
  Source: https://creepypasta.fandom.com/wiki/The_Forest_Rescue

SOURCE STORIES
1. u/CreepyPasta Wiki — https://creepypasta.fandom.com/wiki/The_Forest_Rescue

CHAPTERS
0:00 - Intro
0:55 - The Forest Rescue
"""
    assert parse_description(description) == [
        {"title": "The Forest Rescue", "author": "CreepyPasta Wiki", "sub": "",
         "url": "https://creepypasta.fandom.com/wiki/The_Forest_Rescue", "post_id": ""},
    ]
