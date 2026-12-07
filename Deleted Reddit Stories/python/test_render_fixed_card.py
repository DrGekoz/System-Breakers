from __future__ import annotations

import json
import sys
from pathlib import Path

from PIL import Image

TOOLS = Path(__file__).resolve().parents[1] / "tools"
sys.path.insert(0, str(TOOLS))
import render_fixed_card


def test_render_fixed_card_uses_explicit_episode_and_part(tmp_path: Path) -> None:
    episode = tmp_path / "episode_test"
    episode.mkdir()
    (episode / "tts_manifest.json").write_text(json.dumps({"parts": [
        {"part": 5, "card_text": "**A short card.**"},
    ]}), encoding="utf-8")
    output = render_fixed_card.render_card(episode, 5)
    assert output == (episode / "cards" / "part_005_fixed.png").resolve()
    with Image.open(output) as image:
        assert image.size == (2560, 1440)
        assert image.mode == "RGB"


def test_render_fixed_card_rejects_missing_part_without_writing(tmp_path: Path) -> None:
    episode = tmp_path / "episode_test"
    episode.mkdir()
    (episode / "tts_manifest.json").write_text(json.dumps({"parts": []}), encoding="utf-8")
    try:
        render_fixed_card.render_card(episode, 5)
    except ValueError as exc:
        assert "found 0" in str(exc)
    else:
        raise AssertionError("expected missing part to fail")
    assert not (episode / "cards").exists()
