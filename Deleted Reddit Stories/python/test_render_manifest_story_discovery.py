"""Story manifest discovery must ignore sidecar JSON files."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import master_episode_pipeline as pipeline


def test_story_discovery_excludes_prefixed_receipt_and_comment_files(tmp_path: Path):
    for name in (
        "story_01.json",
        "story_02.json",
        "story_01_tts_normalization_receipt.json",
        "story_01_comments_transcript.json",
        "story_1.json",
    ):
        (tmp_path / name).write_text("{}", encoding="utf-8")

    assert [p.name for p in pipeline._episode_story_json_files(tmp_path)] == [
        "story_01.json",
        "story_02.json",
    ]
