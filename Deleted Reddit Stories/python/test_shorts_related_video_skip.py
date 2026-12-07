"""A failed related-video link must not fail the episode stage (Joe, 2026-12-07)."""
import json
import os
import sys
import types
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))

import run_episode  # noqa: E402


def _make_episode(tmp_path: Path) -> Path:
    ep = tmp_path / "episodes" / "episode_900"
    ep.mkdir(parents=True)
    (ep / "youtube_upload_result.json").write_text(
        json.dumps({"video_id": "abc", "privacy": "public"}), encoding="utf-8")
    (ep / "discord_announcement_result.json").write_text(
        json.dumps({"receipts": [{"ok": True, "message_id": "123"}]}), encoding="utf-8")
    shorts = tmp_path / "shorts"
    shorts.mkdir()
    (shorts / "queue.json").write_text(
        json.dumps({"cards": [{"card_id": "card1", "episode_dir": str(ep)}]}), encoding="utf-8")
    (shorts / "uploaded_registry.json").write_text(
        json.dumps({"uploaded": [{"card_id": "card1"}]}), encoding="utf-8")
    return ep


def _install(monkeypatch, tmp_path, *, raises_for_bridge: bool = True):
    monkeypatch.setattr(run_episode, "ROOT", tmp_path, raising=True)
    monkeypatch.setattr(run_episode, "_sfx_timeline_gate", lambda _ep: None, raising=True)
    calls = []
    monkeypatch.setattr(run_episode, "run", lambda cmd, label: calls.append(label), raising=True)
    fake = types.ModuleType("related_video_bridge")

    def run_for_episode(*_args, **_kwargs):
        if raises_for_bridge:
            raise RuntimeError("no related video could be linked")
        return {"status": "complete", "verified": 1, "eligible": 1}

    fake.run_for_episode = run_for_episode
    monkeypatch.setitem(sys.modules, "related_video_bridge", fake)
    return calls


def test_related_video_failure_is_skipped_not_fatal(tmp_path, monkeypatch):
    ep = _make_episode(tmp_path)
    _install(monkeypatch, tmp_path)
    monkeypatch.delenv("DRS_RELATED_VIDEO_STRICT", raising=False)
    monkeypatch.setenv("DRS_RELATED_VIDEO", "1")

    run_episode.stage_shorts(ep)

    receipt = json.loads((ep / "shorts_completion.json").read_text(encoding="utf-8"))
    assert receipt["status"] == "complete"
    assert receipt["related_video_links"]["status"] == "skipped"
    assert "no related video could be linked" in receipt["related_video_links"]["error"]


def test_strict_mode_still_fails_when_requested(tmp_path, monkeypatch):
    ep = _make_episode(tmp_path)
    _install(monkeypatch, tmp_path)
    monkeypatch.setenv("DRS_RELATED_VIDEO", "1")
    monkeypatch.setenv("DRS_RELATED_VIDEO_STRICT", "1")

    with pytest.raises(RuntimeError, match="no related video could be linked"):
        run_episode.stage_shorts(ep)

    receipt = json.loads((ep / "shorts_completion.json").read_text(encoding="utf-8"))
    assert receipt["status"] == "related_video_links_failed"


def test_successful_link_is_recorded(tmp_path, monkeypatch):
    ep = _make_episode(tmp_path)
    _install(monkeypatch, tmp_path, raises_for_bridge=False)
    monkeypatch.delenv("DRS_RELATED_VIDEO_STRICT", raising=False)
    monkeypatch.setenv("DRS_RELATED_VIDEO", "1")

    run_episode.stage_shorts(ep)

    receipt = json.loads((ep / "shorts_completion.json").read_text(encoding="utf-8"))
    assert receipt["status"] == "complete"
    assert receipt["related_video_links"]["status"] == "complete"


def test_related_video_is_off_by_default_for_the_nightly_cron(tmp_path, monkeypatch):
    """Joe, 2026-12-07: the nightly cron must never start the browser related-video session."""
    ep = _make_episode(tmp_path)
    calls = _install(monkeypatch, tmp_path)
    monkeypatch.delenv("DRS_RELATED_VIDEO", raising=False)

    run_episode.stage_shorts(ep)

    receipt = json.loads((ep / "shorts_completion.json").read_text(encoding="utf-8"))
    assert receipt["status"] == "complete"
    assert receipt["related_video_links"]["status"] == "disabled"
