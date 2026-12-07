"""Regression coverage for story metadata discovery in Reddit card generation."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import generate_reddit_cards as cards


def test_card_metadata_ignores_similarly_named_tts_receipts(tmp_path: Path) -> None:
    (tmp_path / "story_01.json").write_text(
        json.dumps({"story": 1, "subreddit": "Talesfrommidnight", "author": "author"}),
        encoding="utf-8",
    )
    (tmp_path / "story_01_tts_normalization_receipt.json").write_text(
        json.dumps({"verified": True, "segment": "story_01"}),
        encoding="utf-8",
    )

    rows = cards._load_story_metadata(tmp_path)

    assert list(rows) == [1]
    assert rows[1]["subreddit"] == "Talesfrommidnight"
    assert rows[1]["author"] == "author"
