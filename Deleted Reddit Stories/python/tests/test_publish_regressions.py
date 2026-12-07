"""Regression tests for the DRS publish path.

Every case here corresponds to a blocker that had to be repaired by hand
during EP032, so the pipeline cannot silently regress into the same state:

* description byte budget dropping author credits / truncating the blurb
* a reasoning model dumping its chain of thought into the description
* Discord announcements over the 2000-character message cap
* caption tracks being uploaded after the "never upload captions" rule
* the export's source rebuilds running without their write flags
* publish finalize accepting an episode with no credits or a stale queue row
"""
from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

PY = Path(__file__).resolve().parents[1]
if str(PY) not in sys.path:
    sys.path.insert(0, str(PY))

import description_builder as DB  # noqa: E402
import queue_publish_finalize as QPF  # noqa: E402
import queue_web_export as QWE  # noqa: E402
import upload_episode_canonical as UEC  # noqa: E402

BODY = ("Tonight: 20 real Reddit confessions, narrated word for word. "
        "Including three you will not forget. Nothing changed, nothing added.")


def _sources(count: int = 20) -> list[dict]:
    return [{"title": f"Story number {i}", "author": f"author{i}", "subreddit": "confessions",
             "url": f"https://www.reddit.com/r/confessions/comments/post{i}/story_{i}/"}
            for i in range(1, count + 1)]


def _chapters(count: int = 20) -> list[list]:
    return [[i * 120, f"Chapter story number {i}"] for i in range(count)]


# ---------------------------------------------------------------- description
def test_sources_survive_a_tight_byte_budget():
    """Credits outrank promo/tail and chapters - the ledger reads them."""
    text = DB.build_description(BODY, sources=_sources(20), chapters=_chapters(20),
                                tags=["redditstories"], confession=True)
    assert len(text.encode()) <= DB.DESCRIPTION_LIMIT
    assert "SOURCE STORIES" in text
    assert text.count("reddit.com") == 20


def test_opening_blurb_is_never_truncated():
    text = DB.build_description(BODY, sources=_sources(30), chapters=_chapters(30),
                                tags=["redditstories"], confession=True)
    assert text.startswith(BODY)


def test_prompt_leak_lines_are_scrubbed():
    leaked = (
        "Tonight: 20 real Reddit confessions.\n\n"
        "Output Contract:\n"
        "1. Recounts connected events as a confession\n"
        "2. Reject anything that is not a story\n\n"
        "Subscribe for more.\n"
    )
    clean = DB.scrub_prompt_leaks(leaked)
    assert "output contract" not in clean.casefold()
    assert "Recounts connected events" not in clean
    DB.validate_description_body(clean)  # must not raise


def test_announcement_fits_discord_and_drops_credit_boilerplate():
    description = DB.build_description(BODY, sources=_sources(20), chapters=_chapters(20),
                                       tags=["redditstories"], confession=True)
    description = (
        description
        + "\n\nThese are the original Reddit posts, narrated word for word.\n"
        + "All music and sound effects are produced by me and may not be used elsewhere.\n"
    )
    announcement = DB.discord_announcement(description)
    assert len(announcement) <= 2000
    assert "These are the original Reddit posts" not in announcement
    assert "All music and sound effects" not in announcement
    assert BODY.split(".")[0] in announcement


# -------------------------------------------------------------------- captions
def test_captions_are_skipped_by_default():
    """Hard rule: no caption track is ever uploaded."""
    args = UEC.build_parser().parse_args(["--episode", "episodes/episode_001"])
    assert args.skip_captions is True


# ------------------------------------------------------------- export rebuilds
def test_export_source_rebuilds_use_their_write_flags():
    """--build and sync --apply: without them both rebuilds are silent no-ops."""
    commands = QWE.source_refresh_commands()
    joined = [" ".join(cmd) for cmd, _ in commands]
    assert any("published_stories.py --build" in c for c in joined)
    assert any("queue_admin.py sync --apply" in c for c in joined)


# ------------------------------------------------------------------- finalize
@pytest.fixture()
def temp_root(tmp_path, monkeypatch):
    monkeypatch.setattr(QPF, "ROOT", tmp_path)
    (tmp_path / "web-export").mkdir()
    (tmp_path / "episodes" / "episode_032").mkdir(parents=True)
    return tmp_path


def _write_exports(root: Path, *, in_queue: bool, stories: int = 20, number: int = 32,
                   last_published: int = 32):
    completed = {"episodes": [{
        "number": number, "index": number,
        "title": "3 Hours of Disturbing Reddit Confessions",
        "youtube_id": "vid123", "youtube_url": "https://youtu.be/vid123",
        "published_at": "2026-12-05T07:06:00Z",
        "stories": [{"author": f"a{i}", "title": f"t{i}", "url": "https://reddit.com/x"}
                    for i in range(stories)],
    }]}
    episodes = [{"number": 33}] if not in_queue else [{"number": number}, {"number": 33}]
    queue = {"episodes": episodes, "last_published_episode": last_published}
    (root / "web-export" / "completed_episodes.json").write_text(json.dumps(completed), encoding="utf-8")
    (root / "web-export" / "queue.json").write_text(json.dumps(queue), encoding="utf-8")


def test_verify_accepts_a_fully_published_episode(temp_root):
    _write_exports(temp_root, in_queue=False)
    result = QPF.verify(32, "vid123")
    assert result["stories"] == 20 and result["last_published"] == 32


def test_verify_rejects_zero_stories(temp_root):
    _write_exports(temp_root, in_queue=False, stories=0)
    with pytest.raises(QPF.FinalizeError, match="0 stories"):
        QPF.verify(32, "vid123")


def test_verify_rejects_episode_left_in_the_live_queue(temp_root):
    _write_exports(temp_root, in_queue=True)
    with pytest.raises(QPF.FinalizeError, match="still present in the live queue"):
        QPF.verify(32, "vid123")


def test_verify_rejects_stale_last_published(temp_root):
    _write_exports(temp_root, in_queue=False, last_published=29)
    with pytest.raises(QPF.FinalizeError, match="last_published_episode"):
        QPF.verify(32, "vid123")


def test_upload_receipt_requires_a_video_id(temp_root):
    receipt = temp_root / "episodes" / "episode_032" / "youtube_upload_result.json"
    receipt.write_text(json.dumps({"privacy": "public"}), encoding="utf-8")
    with pytest.raises(QPF.FinalizeError, match="no video_id"):
        QPF.upload_receipt(32)


def test_finalize_runs_every_stage_in_order(temp_root, monkeypatch):
    receipt = temp_root / "episodes" / "episode_032" / "youtube_upload_result.json"
    receipt.write_text(json.dumps({"video_id": "vid123"}), encoding="utf-8")
    calls: list[str] = []
    monkeypatch.setattr(QPF, "_run", lambda cmd, label, timeout=900: calls.append(label) or
                        {"stage": label, "rc": 0})
    monkeypatch.setattr(QPF, "verify", lambda n, v: {"stories": 20, "live_episodes": 100,
                                                     "last_published": 32})
    fake_state = types.SimpleNamespace(PUBLISHED="published", state=lambda n: "published",
                                       stamp_published=lambda n, who="": None)
    monkeypatch.setitem(sys.modules, "episode_state", fake_state)

    result = QPF.finalize(32, push=False, quiet=True)

    assert result["ok"] is True
    assert calls == ["published log sync", "purge published from queue",
                     "story ledger build", "web export"]
    written = json.loads((temp_root / "episodes" / "episode_032" /
                          "queue_finalize_result.json").read_text(encoding="utf-8"))
    assert written["ok"] is True and written["video_id"] == "vid123"


def test_finalize_is_idempotent_when_already_published(temp_root, monkeypatch):
    """A second run must reach the same state without raising."""
    receipt = temp_root / "episodes" / "episode_032" / "youtube_upload_result.json"
    receipt.write_text(json.dumps({"video_id": "vid123"}), encoding="utf-8")
    monkeypatch.setattr(QPF, "_run", lambda cmd, label, timeout=900: {"stage": label, "rc": 0})
    monkeypatch.setattr(QPF, "verify", lambda n, v: {"stories": 20, "live_episodes": 100,
                                                     "last_published": 32})
    fake_state = types.SimpleNamespace(PUBLISHED="published", state=lambda n: "published",
                                       stamp_published=lambda n, who="": None)
    monkeypatch.setitem(sys.modules, "episode_state", fake_state)

    first = QPF.finalize(32, push=False, quiet=True)
    second = QPF.finalize(32, push=False, quiet=True)
    assert first["ok"] and second["ok"]
    assert second["steps"][1]["state_before"] == "published"


# --------------------------------------------------- deterministic numbering
def test_completed_episode_numbers_are_deterministic(tmp_path, monkeypatch):
    """Legacy numbering must not shuffle between runs (set iteration order)."""
    cache = tmp_path / "cache"
    cache.mkdir()
    docs = tmp_path / "docs"
    docs.mkdir()
    ledger = {"videos": [
        {"video_id": f"v{i}", "video_title": f"title {i}",
         "published_at": f"2026-10-{i + 1:02d}T00:00:00Z",
         "stories": [{"author": "a", "title": "t", "url": "u", "post_id": f"p{i}"}]}
        for i in range(5)
    ]}
    (cache / "completed_stories.json").write_text(json.dumps(ledger), encoding="utf-8")
    (docs / "published_episodes.md").write_text(
        "| Episode | YouTube video ID | Title | Announced |\n|---|---|---|---|\n"
        "| EP32 | [v0](https://youtu.be/v0) | newest | yes |\n", encoding="utf-8")
    monkeypatch.setattr(QWE, "CACHE", cache)
    monkeypatch.setattr(QWE, "ROOT", tmp_path)

    first = {r["youtube_id"]: r["number"] for r in QWE.completed_episodes()}
    second = {r["youtube_id"]: r["number"] for r in QWE.completed_episodes()}

    assert first == second                      # no shuffle between runs
    assert first["v0"] == 32                    # published log wins
    assert sorted(first[v] for v in ("v1", "v2", "v3", "v4")) == [1, 2, 3, 4]


# --------------------------------------------------- repo push idempotence
def test_push_comparison_ignores_timestamp_only_diffs(tmp_path):
    """A no-op finalize must not commit, but the read-back must still match."""
    tools = Path(__file__).resolve().parents[2] / "tools"
    if str(tools) not in sys.path:
        sys.path.insert(0, str(tools))
    import queue_repo_sync as QRS

    dest = tmp_path / "queue.json"
    dest.write_text(json.dumps({"updated_at": "2026-01-01T00:00:00Z",
                                "synced_at": "2026-01-01T00:00:00Z",
                                "episodes": [{"number": 33}]}), encoding="utf-8")

    same = json.dumps({"updated_at": "2026-02-02T00:00:00Z",
                       "synced_at": "2026-02-02T00:00:00Z",
                       "episodes": [{"number": 33}]}).encode()
    changed = json.dumps({"updated_at": "2026-02-02T00:00:00Z",
                          "episodes": [{"number": 34}]}).encode()

    assert QRS._unchanged(dest, same) is True
    assert QRS._unchanged(dest, changed) is False
