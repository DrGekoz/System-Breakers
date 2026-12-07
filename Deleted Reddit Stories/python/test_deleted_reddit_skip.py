"""Regression tests for Arctic Shift deleted-story skip and queue continuation."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import master_episode_pipeline as pipeline
import prepare_episode_story_json as prepare_story
import run_episode as run_episode
import run_queue as queue


def payload(post: dict) -> list[dict]:
    return [
        {"data": {"children": [{"data": post}]}},
        {"data": {"children": []}},
    ]


class DeletedStoryDetectionTests(unittest.TestCase):
    def test_explicit_deletion_markers_only(self):
        self.assertTrue(pipeline.reddit_deleted_reason({"selftext": " [deleted] "}))
        self.assertTrue(pipeline.reddit_deleted_reason({"selftext": "", "removed_by_category": "moderator"}))
        self.assertTrue(pipeline.reddit_deleted_reason({"selftext": "", "author": "[deleted]"}))
        self.assertFalse(pipeline.reddit_deleted_reason({"selftext": "A surviving story body."}))
        self.assertFalse(pipeline.reddit_deleted_reason({"selftext": ""}))

    def test_fetch_persists_explicit_tombstone_with_arctic_shift_provenance(self):
        post = {"id": "abc123", "title": "[deleted]", "selftext": "[deleted]", "author": "[deleted]"}
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "raw.json"
            with patch.object(pipeline, "_curl_json", return_value=json.dumps({"data": [post]})) as fetch:
                result = pipeline.fetch_reddit("https://www.reddit.com/r/x/comments/abc123/title", target)
            saved = json.loads(result.read_text(encoding="utf-8"))
            saved_post = pipeline.reddit_post_from_payload(saved)
            self.assertEqual(fetch.call_count, 1, "deleted post must not trigger a comments request")
            self.assertEqual(saved_post["_meta"]["scraper_source"], "arctic-shift")
            self.assertTrue(pipeline.reddit_deleted_reason(saved_post))

    def test_legacy_cache_without_arctic_shift_provenance_is_refetched(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "raw.json"
            old_post = {"id": "abc123", "title": "old cache", "selftext": "A" * 500, "author": "writer"}
            target.write_text(json.dumps(payload(old_post)), encoding="utf-8")
            fresh_post = {"id": "abc123", "title": "fresh", "selftext": "A" * 500, "author": "writer"}
            replies = [json.dumps({"data": [fresh_post]}), json.dumps({"data": []})]
            with patch.object(pipeline, "_curl_json", side_effect=replies) as fetch:
                result = pipeline.fetch_reddit("https://reddit.com/r/x/comments/abc123/title", target)
            self.assertEqual(fetch.call_count, 2)
            saved = pipeline.reddit_post_from_payload(json.loads(result.read_text(encoding="utf-8")))
            self.assertEqual(saved["_meta"]["scraper_source"], "arctic-shift")

    def test_missing_archive_record_is_failure_not_deletion(self):
        with tempfile.TemporaryDirectory() as td:
            target = Path(td) / "raw.json"
            with patch.object(pipeline, "_curl_json", return_value='{"data": []}'):
                with self.assertRaisesRegex(RuntimeError, "deletion is unconfirmed"):
                    pipeline.fetch_reddit("https://www.reddit.com/r/x/comments/abc123/title", target)
            self.assertFalse((Path(td) / "episode_skip.json").exists())

    def test_mixed_sources_keep_only_live_story(self):
        urls = ["https://www.reddit.com/r/x/comments/dead01/a", "https://www.reddit.com/r/x/comments/live02/b"]
        posts = {
            "dead01": {"id": "dead01", "title": "gone", "selftext": "[deleted]", "author": "[deleted]"},
            "live02": {"id": "live02", "title": "kept", "selftext": "A complete surviving story.", "author": "author", "created_utc": 1760000000, "permalink": "/r/x/comments/live02/b"},
        }
        with tempfile.TemporaryDirectory() as td:
            ep = Path(td) / "episode_001"
            state = {"episode": str(ep), "segments": {}, "gates": {}}

            def fake_fetch(url: str, out: Path) -> Path:
                post_id = url.split("/comments/")[1].split("/")[0]
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(json.dumps(payload(posts[post_id])), encoding="utf-8")
                return out

            with patch.object(pipeline, "fetch_reddit", side_effect=fake_fetch):
                result = pipeline.ingest_reddit_sources(ep, urls, state)
            self.assertFalse(result["all_deleted"])
            self.assertEqual(len(state["reddit_sources"]), 1)
            self.assertEqual(state["reddit_sources"][0]["post_id"], "live02")
            active = json.loads((ep / "reddit_raw" / "source_01.json").read_text(encoding="utf-8"))
            self.assertEqual(pipeline.reddit_post_from_payload(active)["id"], "live02")
            self.assertTrue((ep / "reddit_raw" / "deleted" / "source_01.json").is_file())
            self.assertFalse((ep / "episode_skip.json").exists())
            manifest = json.loads((ep / "reddit_scrape_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual((manifest["scraper"], manifest["active_count"], manifest["deleted_count"]),
                             ("arctic-shift", 1, 1))
            with patch.object(pipeline, "fetch_subreddit_icon", return_value=None), \
                 patch.object(prepare_story, "_canonical_icon", return_value=""):
                built = pipeline.convert_reddit_sources(ep, state)
                self.assertEqual(len(built), 1)
                prepared = prepare_story.build(ep)
            self.assertEqual(len(prepared), 1)
            self.assertEqual(prepared[0]["post_id"], "live02")
            self.assertFalse((ep / "story_02.json").exists())

    def test_scrape_stage_stops_before_sound_planner_when_all_deleted(self):
        with tempfile.TemporaryDirectory() as td:
            ep = Path(td) / "episode_001"
            ep.mkdir()
            calls = []

            def fake_run(cmd, label):
                calls.append(label)
                (ep / "episode_skip.json").write_text(json.dumps({
                    "status": "skipped_all_stories_deleted", "source_count": 1, "deleted_count": 1,
                }), encoding="utf-8")
                return 0

            with patch.object(run_episode, "run", side_effect=fake_run):
                run_episode.stage_scrape(ep, ["https://reddit.com/r/x/comments/dead01/a"], None)
            self.assertEqual(calls, ["scrape"])

    def test_all_deleted_writes_skip_receipt_and_no_active_sources(self):
        urls = ["https://www.reddit.com/r/x/comments/dead01/a", "https://www.reddit.com/r/x/comments/dead02/b"]
        with tempfile.TemporaryDirectory() as td:
            ep = Path(td) / "episode_001"
            state = {"episode": str(ep), "segments": {}, "gates": {}}

            def fake_fetch(url: str, out: Path) -> Path:
                post_id = url.split("/comments/")[1].split("/")[0]
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_text(json.dumps(payload({"id": post_id, "title": "gone",
                                                   "selftext": "[removed]", "author": "[deleted]"})),
                               encoding="utf-8")
                return out

            with patch.object(pipeline, "fetch_reddit", side_effect=fake_fetch):
                result = pipeline.ingest_reddit_sources(ep, urls, state)
            self.assertTrue(result["all_deleted"])
            marker = json.loads((ep / "episode_skip.json").read_text(encoding="utf-8"))
            self.assertEqual(marker["status"], "skipped_all_stories_deleted")
            self.assertEqual(marker["deleted_count"], 2)
            self.assertEqual(state["reddit_sources"], [])
            self.assertEqual(list((ep / "reddit_raw").glob("source_*.json")), [])
            self.assertEqual(len(list((ep / "reddit_raw" / "deleted").glob("source_*.json"))), 2)


class QueueContinuationTests(unittest.TestCase):
    def test_all_deleted_episode_is_skipped_and_next_episode_runs(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ep1 = root / "episodes" / "episode_001"
            ep2 = root / "episodes" / "episode_002"
            ep1.mkdir(parents=True)
            ep2.mkdir(parents=True)
            log_dir = root / "logs"
            status_path = log_dir / "queue_status.json"
            calls: list[str] = []

            def fake_cmd(cmd, log_path):
                call = " ".join(map(str, cmd))
                calls.append(call)
                if "episode_001" in call and "scrape" in call:
                    (ep1 / "episode_skip.json").write_text(json.dumps({
                        "status": "skipped_all_stories_deleted", "source_count": 2, "deleted_count": 2,
                        "deleted_sources": [
                            {"url": "https://reddit.com/r/x/comments/dead01/a"},
                            {"url": "https://reddit.com/r/x/comments/dead02/b"},
                        ],
                    }), encoding="utf-8")
                return 0

            with patch.object(queue, "ROOT", root), patch.object(queue, "LOGS", log_dir), \
                 patch.object(queue, "STATUS", status_path), \
                 patch.object(queue.episode_queue, "urls", return_value=[
                     "https://reddit.com/r/x/comments/dead01/a",
                     "https://reddit.com/r/x/comments/dead02/b",
                 ]), \
                 patch.object(queue, "run_episode_cmd", side_effect=lambda n, stages: [f"episode_{n:03d}", *stages]), \
                 patch.object(queue, "run_cmd", side_effect=fake_cmd), \
                 patch.object(queue, "_heal_episode_audio", return_value=None), \
                 patch.object(queue.episode_state, "state", return_value="building"), \
                 patch.object(queue.episode_state, "stamp_building", return_value=None):
                runner = queue.QueueRunner([1, 2], prep_ahead=1, poll=0)
                runner.prep_lane(["scrape", "package", "thumbnail"], gated=False)
                runner.gpu_lane(["segments"])
                runner.upload_lane(["publish"])

            self.assertEqual(runner.state[1]["prep"], queue.SKIPPED_DELETED)
            self.assertEqual(runner.state[1]["gpu"], queue.SKIPPED_DELETED)
            self.assertEqual(runner.state[1]["upload"], queue.SKIPPED_DELETED)
            self.assertEqual(runner.state[2]["prep"], "done")
            self.assertEqual(runner.state[2]["gpu"], "done")
            self.assertEqual(runner.state[2]["upload"], "done")
            self.assertEqual(len(calls), 5)
            self.assertIn("scrape", calls[0])
            self.assertNotIn("thumbnail", calls[0])
            self.assertNotIn("segments", calls[0])
            self.assertTrue(all("episode_002" in c for c in calls[1:]))
            self.assertFalse(runner.failures)
    def test_published_receipt_overrides_old_skip_marker(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ep = root / "episodes" / "episode_001"
            ep.mkdir(parents=True)
            (ep / "episode_skip.json").write_text(json.dumps({
                "status": "skipped_all_stories_deleted", "source_count": 1,
                "deleted_count": 1, "deleted_sources": [{"url": "https://reddit.com/r/x/comments/dead/a"}],
            }), encoding="utf-8")
            (ep / "youtube_upload_result.json").write_text(json.dumps({"video_id": "published123"}), encoding="utf-8")
            log_dir = root / "logs"
            log_dir.mkdir()
            (log_dir / "queue_status.json").write_text(json.dumps({"episodes": {"1": {
                "prep": queue.SKIPPED_DELETED, "gpu": queue.SKIPPED_DELETED,
                "upload": queue.SKIPPED_DELETED,
            }}}), encoding="utf-8")
            with patch.object(queue, "ROOT", root), patch.object(queue, "LOGS", log_dir), \
                 patch.object(queue, "STATUS", log_dir / "queue_status.json"), \
                 patch.object(queue, "run_cmd", side_effect=AssertionError("published episode must not be rerun")):
                runner = queue.QueueRunner([1], prep_ahead=1, poll=0)
                runner.prep_lane(["scrape", "package", "thumbnail"], gated=False)
            self.assertEqual([runner.state[1][k] for k in ("prep", "gpu", "upload")], ["done"] * 3)

    def test_deleted_marker_reopens_if_queued_source_changes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            ep = root / "episodes" / "episode_001"
            ep.mkdir(parents=True)
            (ep / "episode_skip.json").write_text(json.dumps({
                "status": "skipped_all_stories_deleted", "source_count": 1,
                "deleted_count": 1, "deleted_sources": [{"url": "https://reddit.com/r/x/comments/old/a"}],
            }), encoding="utf-8")
            log_dir = root / "logs"
            log_dir.mkdir()
            (log_dir / "queue_status.json").write_text(json.dumps({"episodes": {"1": {
                "prep": queue.SKIPPED_DELETED, "gpu": queue.SKIPPED_DELETED,
                "upload": queue.SKIPPED_DELETED,
            }}}), encoding="utf-8")
            with patch.object(queue, "ROOT", root), patch.object(queue, "LOGS", log_dir), \
                 patch.object(queue, "STATUS", log_dir / "queue_status.json"), \
                 patch.object(queue.episode_queue, "urls", return_value=["https://reddit.com/r/x/comments/new/b"]):
                runner = queue.QueueRunner([1], prep_ahead=1, poll=0)
            self.assertEqual(runner.state[1]["prep"], "pending")
            self.assertEqual(runner.state[1]["gpu"], "pending")
            self.assertEqual(runner.state[1]["upload"], "pending")


if __name__ == "__main__":
    unittest.main(verbosity=2)
