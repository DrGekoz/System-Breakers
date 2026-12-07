"""Regression tests for DRS's episode-preserving queue planner."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))

import episode_packer as PK
import episode_preserving_repack as SPR
import episode_queue as EQ


class EpisodePreservingRepackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._old_type, cls._old_theme = EQ.episode_type, EQ.episode_theme
        kinds = {1: "reddit_stories_submitted", 2: "reddit_stories_submitted",
                 3: "confessions_scraped", 4: "reddit_stories_submitted"}
        themes = {1: "submitted_stories", 2: "creepypasta_fandom_wiki",
                  3: "", 4: "submitted_stories"}
        EQ.episode_type = lambda n, path=None: kinds[n]
        EQ.episode_theme = lambda n, path=None: themes[n]

    @classmethod
    def tearDownClass(cls):
        EQ.episode_type, EQ.episode_theme = cls._old_type, cls._old_theme

    @staticmethod
    def item(pid, title, words, *, theme=None, subreddit="TrueOffMyChest", source=None):
        row = {"author": "test-author", "title": title,
               "url": f"https://www.reddit.com/r/{subreddit}/comments/{pid}/{pid}/",
               "words": words}
        if theme:
            row["video_type"] = theme
        if source:
            row["source"] = source
        return row

    def setUp(self):
        self.pinned = self.item("pin001", "Pinned", 100, theme="submitted_stories")
        self.wiki = self.item("wiki001", "Wiki story", 5000,
                              theme="creepypasta_fandom_wiki", source="creepypasta_fandom_wiki")
        self.confession = self.item("conf001", "Confession story", 16500,
                                    subreddit="confessions")
        self.submitted = self.item("subm001", "Submitted story", 8100,
                                   theme="submitted_stories")
        self.data = {1: [self.pinned], 2: [self.wiki],
                     3: [self.confession], 4: [self.submitted]}
        self.blocks = {n: {"header": f"## EP{n} - fixture", "body": "\n"}
                       for n in self.data}
        self.qa = SimpleNamespace(
            receipts=lambda: {}, ROOT=ROOT, QUEUE=ROOT / "cache" / "Episode Queue.txt",
            _repack_label=lambda kind, items, minutes, date: f"kind={kind}; target={minutes}m",
            header=lambda n, label, items: f"## EP{n} - {len(items)} stories [{label}]",
            render_block=lambda header, items: header + "\n\n" + "\n".join(
                f"{i}. **{x['author']}** - {x['title']}\n   - {x['url']}\n   - {x['words']} words -> 0m 00s"
                for i, x in enumerate(items, 1)),
            _pool_series_adjacent=lambda items: items,
        )

    def plan(self, pools, *, data=None, blocks=None, free=(2, 3, 4), pinned=(1,), start=2, removed_conf=None):
        return SPR.safe_repack(
            qa=self.qa, preamble="DRS fixture", blocks_by_number=blocks or self.blocks,
            data=data or self.data, free=list(free), pinned=list(pinned), pools=pools,
            removed_conf=removed_conf or [], stories_minutes=60, confessions_minutes=120,
            start=start, today="fixture", content_audit={"accepted": 1},
            dropped=[], proof_pending=[], unproven=[], bodies={}, apply=False, quiet=True)

    def test_whole_block_round_robin_and_imbalance_fail_closed(self):
        blocks = [{"category": "submitted"}, {"category": "confessions"},
                  {"category": "creepypasta"}]
        result = SPR._rr_blocks(blocks, "creepypasta")
        self.assertEqual([b["category"] for b in result],
                         ["creepypasta", "confessions", "submitted"])
        with self.assertRaisesRegex(RuntimeError, "multiple of three"):
            SPR._rr_blocks(blocks[:2], "creepypasta")

    def test_under_target_story_is_appended_only_when_closer(self):
        addition = self.item("subm002", "Short add-on", 200,
                             theme="submitted_stories")
        prior = [SPR._item_id(i) for i in self.data[4]]
        result = self.plan({"reddit_stories_submitted": [addition],
                            "confessions_scraped": []})
        self.assertEqual(len(result["appended"]), 1)
        row = result["appended"][0]
        self.assertEqual(row["episode"], 4)
        self.assertLess(row["after_seconds"], row["target_seconds"])
        existing_plan = next(p for p in result["plan"] if p[3] == 4)
        self.assertEqual([SPR._item_id(i) for i in existing_plan[2]],
                         prior + [SPR._item_id(addition)])
        self.assertEqual([SPR._item_id(i) for i in self.data[4]], prior)

    def test_at_or_over_target_episode_is_not_modified(self):
        over = self.item("subm003", "Over target", 9000,
                         theme="submitted_stories")
        data = {1: [self.pinned], 2: [self.wiki], 3: [self.confession], 4: [over]}
        addition = self.item("subm004", "Would otherwise append", 200,
                             theme="submitted_stories")
        with self.assertRaises(RuntimeError):
            self.plan({"reddit_stories_submitted": [addition],
                       "confessions_scraped": []}, data=data)
        self.assertEqual([i["title"] for i in data[4]], ["Over target"])

    def test_explicit_tombstone_removal_keeps_survivor_order(self):
        deleted = self.item("conf002", "Removed confession", 1000, subreddit="confessions")
        survivor = self.item("conf003", "Surviving confession", 14000, subreddit="confessions")
        data = {1: [self.pinned], 2: [self.wiki], 3: [deleted, survivor], 4: [self.submitted]}
        pools = {"reddit_stories_submitted": [], "confessions_scraped": [survivor]}
        result = self.plan(pools, data=data, removed_conf=[deleted])
        self.assertEqual(len(result["removed_deleted_confessions"]), 1)
        ep3 = next(row for row in result["plan"] if row[3] == 3)
        self.assertEqual([i["title"] for i in ep3[2]], ["Surviving confession"])
        self.assertEqual([i["title"] for i in data[3]],
                         ["Removed confession", "Surviving confession"])

    def test_multipart_new_story_stays_atomic_and_ordered(self):
        first = self.item("part001", "Haunted Files Part 1", 5000,
                          theme="submitted_stories")
        second = self.item("part002", "Haunted Files Part 2", 5000,
                           theme="submitted_stories")
        data = {1: [self.pinned], 2: [self.wiki], 3: [self.confession]}
        blocks = {n: self.blocks[n] for n in data}
        result = self.plan({"reddit_stories_submitted": [second, first],
                            "confessions_scraped": []}, data=data, blocks=blocks,
                           free=(2, 3), start=2)
        new = [row for row in result["plan"] if row[3] is None]
        self.assertEqual(len(new), 1)
        self.assertEqual([i["title"] for i in new[0][2]],
                         ["Haunted Files Part 1", "Haunted Files Part 2"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
