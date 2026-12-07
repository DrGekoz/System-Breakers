"""Regression tests for the DRS Start Menu controller."""
from __future__ import annotations

import contextlib
import io
import inspect
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import drs_start_menu as launcher
import run_queue


def test_dashboard_uses_telemetry_only_and_redraws_up_to_20hz():
    assert not hasattr(launcher, "_dashboard_breeze_health")
    assert not hasattr(launcher, "_dashboard_gemma_health")
    assert "urlopen" not in inspect.getsource(launcher._dashboard)
    live_source = inspect.getsource(launcher.run_live)
    assert "refresh_per_second=20" in live_source
    assert "last_redraw >= 0.05" in live_source




def test_queue_mode_finishes_each_upload_and_shorts_before_next_episode():
    events = []
    root = Path(tempfile.gettempdir())

    def run_live(command, label, **kwargs):
        number = int(command[command.index("--episodes") + 1])
        events.append(("publish", number))
        return 0, [], False

    def receipt(ep):
        number = int(ep.name)
        return {"video_id": f"video-{number}"} if ("publish", number) in events else None

    def make_shorts(episodes):
        number = int(episodes[0].name)
        events.append(("shorts", number))
        return True

    completed = subprocess.CompletedProcess([], 0, "validated", "")
    with contextlib.ExitStack() as stack:
        stack.enter_context(patch.object(launcher, "episode_dir", side_effect=lambda n: root / str(n)))
        stack.enter_context(patch.object(launcher, "_episode_upload_receipt", side_effect=receipt))
        stack.enter_context(patch.object(launcher, "_episode_all_stories_deleted", return_value=False))
        stack.enter_context(patch.object(launcher, "_publication_ok", return_value=(True, "verified")))
        stack.enter_context(patch.object(launcher, "_repair_publication"))
        stack.enter_context(patch.object(launcher, "generate_shorts", side_effect=make_shorts))
        stack.enter_context(patch.object(launcher, "run_live", side_effect=run_live))
        stack.enter_context(patch.object(launcher.subprocess, "run", return_value=completed))
        assert launcher.run_queue_mode([28, 29], make_shorts=True) == 0
    assert events == [("publish", 28), ("shorts", 28),
                      ("publish", 29), ("shorts", 29)], events


def test_queue_mode_parses_human_questionnaire_answers():
    assert launcher.parse_mode("ADHOC") == "adhoc"
    assert launcher.parse_mode("From QUEUE") == "queue"
    assert launcher.parse_mode("queue") == "queue"


def test_questionnaire_defaults_to_one_episode_and_shorts_on():
    answers = iter(["QUEUE", "3", "Y"])
    with patch.object(launcher, "_prompt", side_effect=lambda *_args: next(answers)):
        assert launcher.parse_mode(launcher._prompt("mode", "QUEUE")) == "queue"
        assert launcher._ask_count(maximum=5) == 3
        assert launcher._yes_no("shorts?", True) is True
    answers = iter(["A", "4", "n"])
    with patch.object(launcher, "_prompt", side_effect=lambda *_args: next(answers)):
        assert launcher.parse_mode(launcher._prompt("mode", "QUEUE")) == "adhoc"
        assert launcher._ask_count(maximum=5) == 4
        assert launcher._yes_no("shorts?", True) is False
    with patch.dict(launcher.os.environ, {"DRS_AUTO_COUNT": "1", "DRS_AUTO_SHORTS": "1"}, clear=False), \
         patch.object(launcher, "_prompt", side_effect=AssertionError("automatic mode must not prompt")):
        assert launcher._ask_count(maximum=5) == 1
        assert launcher._yes_no("Generate Shorts?", True) is True


def test_queue_candidates_exclude_published_and_orphaned_building_episode():
    numbers = [28, 29, 30, 31]
    states = {28: "building", 29: "queued", 30: "published", 31: "queued"}
    directories = {28: False, 29: True, 30: True, 31: False}
    receipts = {28: False, 29: False, 30: True, 31: False}
    assert launcher.queue_candidates(numbers, states, directories, receipts) == [29, 31]


def test_queue_snapshot_keeps_ep28_active_and_recovers_stale_ep29_to_ep32():
    numbers = [28, 29, 30, 31, 32, 33]
    states = {number: "building" for number in numbers}
    with contextlib.ExitStack() as stack:
        import episode_queue
        import episode_state
        stack.enter_context(patch.object(episode_queue, "load", return_value={n: [] for n in numbers}))
        stack.enter_context(patch.object(episode_state, "state", side_effect=lambda n: states[n]))
        stack.enter_context(patch.object(episode_state, "mark_reset"))
        stack.enter_context(patch.object(launcher, "episode_dir", side_effect=lambda n: Path("episode") / str(n)))
        stack.enter_context(patch.object(launcher.Path, "is_dir", return_value=True))
        stack.enter_context(patch.object(launcher.Path, "is_file", return_value=False))
        stack.enter_context(patch.object(launcher, "_active_episode_numbers", return_value={28}))
        stack.enter_context(patch.object(launcher, "_running_queue_pids", return_value=[(5404, "python.exe")]))
        _numbers, eligible, resolved, _orphans = launcher.queue_snapshot()
    assert eligible == numbers, eligible
    assert resolved[28] == "building"
    assert all(resolved[n] == "queued" for n in range(29, 33)), resolved


def test_queue_count_rejects_request_larger_than_eligible_count():
    try:
        launcher.select_queue_count([29, 31], 3)
    except ValueError as exc:
        assert "2" in str(exc)
    else:
        raise AssertionError("selection above the eligible queue count must fail")
    assert launcher.select_queue_count([29, 31], 2) == [29, 31]


def test_adhoc_discovery_skips_published_and_empty_scripts_but_resumes_pending_upload():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "episodes"
        root.mkdir()
        published = root / "ADHOC_01"
        published.mkdir()
        (published / "story_01_transcript.txt").write_text("Already published story.", encoding="utf-8")
        (published / "youtube_upload_result.json").write_text(json.dumps({
            "video_id": "local-public-id", "privacy": "public", "title_verified": True,
        }), encoding="utf-8")
        active = root / "ADHOC_02"
        active.mkdir()
        (active / "story_01_transcript.txt").write_text("Existing in-progress script.", encoding="utf-8")
        empty = root / "ADHOC_03"
        empty.mkdir()
        (empty / "story_01_transcript.txt").write_text("   ", encoding="utf-8")
        pending = root / "ADHOC_04"
        pending.mkdir()
        (pending / "story_01_transcript.txt").write_text("Resume pending upload.", encoding="utf-8")
        (pending / "youtube_upload_pending.json").write_text(json.dumps({
            "video_id": "local-pending-id", "title": "Resume pending upload",
        }), encoding="utf-8")
        candidates = launcher.adhoc_candidates(root)
        assert [p.name for p in candidates] == ["ADHOC_02", "ADHOC_04"]
        assert launcher.select_next_adhoc(root) == active


def test_adhoc_start_uses_existing_transcript_folder_and_canonical_pipeline():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "episodes"
        ep = root / "ADHOC_02"
        ep.mkdir(parents=True)
        (ep / "story_01_transcript.txt").write_text("Existing script.", encoding="utf-8")
        captured = {}
        def fake_live(command, label, paths=None, **kwargs):
            captured["command"] = list(command)
            captured["label"] = label
            return 0, [], False
        with patch.object(launcher, "EPISODES", root), \
             patch.object(launcher, "run_live", side_effect=fake_live), \
             patch.object(launcher, "_publication_ok", return_value=(True, "verified URL")):
            assert launcher.run_adhoc_existing(ep, False) == 0
        command = captured["command"]
        assert command[-5:] == ["--episode", str(ep.resolve()), "--through", "publish", "--skip-shorts"]
        assert "--url" not in command and "--source-file" not in command
        assert "run_episode.py" in command[1]


def test_targeted_short_queue_add_preserves_unrelated_cards_and_state():
    sys.path.insert(0, str(ROOT / "shorts"))
    import shorts_builder

    with tempfile.TemporaryDirectory() as td:
        base = Path(td)
        queue_path = base / "shorts" / "queue.json"
        state_path = base / "shorts" / "queue_state.json"
        queue_path.parent.mkdir(parents=True)
        queue_path.write_text(json.dumps({"cards": [
            {"card_id": "ep001_story_1", "status": "pending", "episode_dir": "old"}
        ]}), encoding="utf-8")
        state_path.write_text(json.dumps({"ep001_story_1": {"status": "failed:render"},
                                         "cards": {"ep001_story_1": {"status": "failed:render"}}}),
                              encoding="utf-8")
        target = base / "episodes" / "episode_099"
        card = {"card_id": "ep099_story_1", "status": "pending",
                "episode_dir": str(target)}
        with patch.object(shorts_builder, "QUEUE_JSON", queue_path), \
             patch.object(shorts_builder, "STATE_JSON", state_path), \
             patch.object(shorts_builder, "RENDERS", base / "renders"), \
             patch.object(shorts_builder, "_scan", return_value=[card]):
            queue_data = shorts_builder.build(base / "bg.mp4", base / "music.wav",
                                              episode_dirs=[target])
        ids = {c["card_id"] for c in queue_data["cards"]}
        assert ids == {"ep001_story_1", "ep099_story_1"}
        state = json.loads(state_path.read_text(encoding="utf-8"))
        assert state["ep001_story_1"]["status"] == "failed:render"
        assert state["ep099_story_1"]["status"] == "pending"


def test_queue_runner_child_output_is_visible_and_preserved_in_episode_log():
    with tempfile.TemporaryDirectory() as td:
        log_path = Path(td) / "episode.log"
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout):
            rc = run_queue.run_cmd([sys.executable, "-u", "-c", "print('child-visible-call')"], log_path)
        assert rc == 0
        assert "child-visible-call" in stdout.getvalue()
        assert "child-visible-call" in log_path.read_text(encoding="utf-8")


def test_queue_runner_propagates_real_child_exit_code():
    with tempfile.TemporaryDirectory() as td:
        with contextlib.redirect_stdout(io.StringIO()):
            rc = run_queue.run_cmd([sys.executable, "-c", "raise SystemExit(17)"], Path(td) / "episode.log")
        assert rc == 17


if __name__ == "__main__":
    for test in (test_queue_mode_parses_human_questionnaire_answers,
                 test_questionnaire_defaults_to_one_episode_and_shorts_on,
                 test_queue_candidates_exclude_published_and_orphaned_building_episode,
                 test_queue_count_rejects_request_larger_than_eligible_count,
                 test_adhoc_discovery_skips_published_and_empty_scripts_but_resumes_pending_upload,
                 test_adhoc_start_uses_existing_transcript_folder_and_canonical_pipeline,
                 test_targeted_short_queue_add_preserves_unrelated_cards_and_state,
                 test_queue_runner_child_output_is_visible_and_preserved_in_episode_log,
                 test_queue_runner_propagates_real_child_exit_code):
        test()
        print(f"PASS {test.__name__}")
