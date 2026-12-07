from __future__ import annotations
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PY_DIR = Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/python')
sys.path.insert(0, str(PY_DIR))
import make_episode_packaging as packaging


class DRSGrowthUpdateTests(unittest.TestCase):
    def test_growth_packaging_evidence_requires_greeting_intro_without_cold_open(self):
        import json
        import tempfile
        from pathlib import Path
        import master_episode_pipeline as master
        with tempfile.TemporaryDirectory() as td:
            ep = Path(td)
            config = {
                "growth_rules_version": 1,
                "cold_open": "",
                "existing_intro": "Hey everyone, and welcome back to Split Node.",
                "intro": "Hey everyone, and welcome back to Split Node.",
                "opening_order": ["existing_full_intro"],
                "title_thumbnail_rule": "specific title rule",
                "recommendation_status": "omitted_no_eligible_published_story",
                "recommendation": {},
            }
            (ep / "narrative_config.json").write_text(json.dumps(config), encoding="utf-8")
            self.assertTrue(master._growth_packaging_evidence(ep)["ok"])
            config["cold_open"] = "A forbidden opening hook."
            config["intro"] = config["cold_open"] + "\\n\\n" + config["existing_intro"]
            config["opening_order"] = ["payoff_cold_open", "existing_full_intro"]
            (ep / "narrative_config.json").write_text(json.dumps(config), encoding="utf-8")
            self.assertFalse(master._growth_packaging_evidence(ep)["ok"])

    def test_recommendation_requires_published_nonshort_and_not_current(self):
        with tempfile.TemporaryDirectory() as td:
            ep = Path(td)
            ledger = {'videos': [
                {'video_id': 'AAA111BBB22', 'video_title': 'A Hotel That Grew Another Floor',
                 'published_at': '2026-09-01T00:00:00Z', 'stories': [
                     {'title': 'The Haunted Hotel Room', 'author': 'other', 'sub': 'nosleep'}]},
                {'video_id': 'CCC111DDD22', 'video_title': 'Newest unrelated full episode',
                 'published_at': '2026-10-01T00:00:00Z', 'stories': [
                     {'title': 'Quiet Forest', 'author': 'other2', 'sub': 'nosleep'}]},
                {'video_id': 'EEE111FFF22', 'video_title': 'Shorts: Haunted Hotel',
                 'published_at': '2026-10-02T00:00:00Z', 'stories': [
                     {'title': 'Haunted Hotel Short', 'author': 'short', 'sub': 'nosleep'}]},
                {'video_id': 'GGG111HHH22', 'video_title': 'Unpublished rendered episode',
                 'stories': [{'title': 'Haunted Hotel', 'author': 'draft', 'sub': 'nosleep'}]},
                {'video_id': 'III111JJJ22', 'video_title': 'The current episode again',
                 'published_at': '2026-10-03T00:00:00Z', 'stories': [
                     {'title': 'The Haunted Hotel Room', 'author': 'gekoz', 'sub': 'nosleep'}]},
            ]}
            (ep / 'completed_stories.json').write_text(json.dumps(ledger), encoding='utf-8')
            current = [{'title': 'The Haunted Hotel Room', 'author': 'gekoz', 'sub': 'nosleep'}]
            picked = packaging._published_recommendation(ep, current, ['An impossible hotel room appears.'])
            self.assertEqual(picked['video_id'], 'AAA111BBB22')
            self.assertEqual(picked['title'], 'A Hotel That Grew Another Floor')
            self.assertEqual(picked['story_title'], 'The Haunted Hotel Room')
            block = packaging.pinned_comment_text(picked)
            self.assertIn(picked['title'], block)
            self.assertIn(picked['url'], block)
            self.assertIn('https://splitnode.com.au', block)

    def test_regular_outro_prompt_gets_published_recommendation(self):
        recommendation = {'title': 'A Hotel That Grew Another Floor', 'story_title': 'The Haunted Hotel Room',
                          'summary': 'A hotel room appears overnight.', 'url': 'https://www.youtube.com/watch?v=AAA111BBB22'}
        captured = {}
        def fake_llm(prompt, **kwargs):
            captured['prompt'] = prompt
            return ('Thanks for listening. Like, comment what you thought, and subscribe. '
                    'Please support the writers by following and upvoting their stories. '
                    'Watch A Hotel That Grew Another Floor next; it is linked in the pinned comment.')
        with patch.object(packaging, 'build_episode_author_manifest', return_value=[]), \
             patch.object(packaging, 'local_llm', side_effect=fake_llm):
            result = packaging.build_outro([{'title': 'The Extra Room', 'file': 'story_01.json'}],
                                           recommendation=recommendation)
        self.assertIn(recommendation['title'], captured['prompt'])
        self.assertIn(recommendation['story_title'], captured['prompt'])
        self.assertIn(recommendation['url'], captured['prompt'])
        self.assertIn(recommendation['title'], result)
        self.assertIn('pinned comment', result)

    def test_original_outro_keeps_cta_and_adds_recommendation(self):
        recommendation = {'title': 'A Hotel That Grew Another Floor', 'story_title': 'The Haunted Hotel Room',
                          'summary': 'A hotel room appears overnight.', 'url': 'https://www.youtube.com/watch?v=AAA111BBB22'}
        captured = {}
        def fake_llm(prompt, **kwargs):
            captured['prompt'] = prompt
            return ('Personally, the room stayed with me. Watch A Hotel That Grew Another Floor next. '
                    'Leave a like, comment what you thought about this story, and subscribe for more original horror.')
        with patch.object(packaging, 'local_llm', side_effect=fake_llm):
            result = packaging._original_drgekoz_outro([{'title': 'The Extra Room'}], ['An extra room appears.'], recommendation)
        self.assertIn(recommendation['title'], captured['prompt'])
        self.assertIn(recommendation['title'], result)
        self.assertTrue(all(word in result.casefold() for word in ('like', 'comment', 'subscribe')))
        self.assertNotIn('youtube.com/watch', result)


if __name__ == '__main__':
    unittest.main(verbosity=2)
