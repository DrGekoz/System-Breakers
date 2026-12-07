"""Regression tests for master DRS alternation/provenance orchestration."""
import sys, tempfile, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'python'))
import drs_master_discovery as master
import queue_admin

class MasterQueueTests(unittest.TestCase):
    def test_queue_kind_reader_and_alternation_gate(self):
        old=master.QUEUE
        try:
            with tempfile.TemporaryDirectory() as d:
                q=Path(d)/'Episode Queue.txt'
                q.write_text('## EP26 title [kind=reddit_stories_submitted]\n## EP27 title [kind=confessions_scraped]\n',encoding='utf-8')
                master.QUEUE=q
                self.assertEqual(master.kind_rows(),[(26,'reddit_stories_submitted'),(27,'confessions_scraped')])
                self.assertEqual(master.assert_alternating(),[(26,'reddit_stories_submitted'),(27,'confessions_scraped')])
                q.write_text('## EP26 title [kind=reddit_stories_submitted]\n## EP27 title [kind=reddit_stories_submitted]\n',encoding='utf-8')
                with self.assertRaises(RuntimeError): master.assert_alternating()
        finally: master.QUEUE=old

    def test_repack_is_alternating_and_dry_run_is_non_mutating(self):
        before=queue_admin.QUEUE.read_bytes()
        import story_content_gate as SCG
        with __import__('unittest.mock', fromlist=['patch']).patch.object(
                SCG, 'audit_items',
                side_effect=lambda items, bodies, cache_path: (
                    items, {'accepted':len(items), 'audited':len(items),
                            'rejected':[], 'duplicates':[]})):
            result=queue_admin.do_repack(quiet=True,apply=False)
        kinds=[x[1] for x in result['plan']]
        self.assertTrue(kinds)
        self.assertTrue(queue_admin.alternation_ok(kinds),
                        'paired alternation with an optional single trailing run is required')
        self.assertEqual(before,queue_admin.QUEUE.read_bytes())

    def test_provenance_audit_has_no_unverified_queued_stories(self):
        good,bad,_=master.proof_audit()
        self.assertGreater(len(good),0)
        self.assertEqual(bad,[])

    def test_author_history_allows_different_story_link_on_owner_post(self):
        ledger={'built_unix':9999999999,'owner_post_ids':['owner123'],'proof_scan_complete':True,'entries':[
            {'author':'StoryAuthor','thread_id':'owner123','comment_url':'https://www.reddit.com/r/x/comments/owner123/comment/','reddit_link':'https://www.reddit.com/r/x/comments/different_story/','linked_story_author':'StoryAuthor','linked_story_author_verified':True}]}
        self.assertEqual(queue_admin.proof_eligible_authors(ledger,now=100),{'storyauthor'})

    def test_rejects_nonreddit_links_and_comments_on_someone_elses_post(self):
        base={'built_unix':9999999999,'owner_post_ids':['owner123'],'proof_scan_complete':True,'entries':[]}
        base['entries']=[{'author':'A','thread_id':'owner123','comment_url':'https://www.reddit.com/c/','reddit_link':'https://example.com/story','linked_story_author':'A','linked_story_author_verified':True}]
        self.assertEqual(queue_admin.proof_eligible_authors(base,now=100),set())
        base['entries']=[{'author':'A','thread_id':'stranger456','comment_url':'https://www.reddit.com/c/','reddit_link':'https://www.reddit.com/r/x/comments/story/','linked_story_author':'A','linked_story_author_verified':True}]
        self.assertEqual(queue_admin.proof_eligible_authors(base,now=100),set())

    def test_rejects_link_to_another_authors_story(self):
        ledger={'built_unix':9999999999,'owner_post_ids':['owner123'],'proof_scan_complete':True,'entries':[
            {'author':'StoryAuthor','thread_id':'owner123','comment_url':'https://www.reddit.com/c/','reddit_link':'https://www.reddit.com/r/x/comments/other/','linked_story_author':'OtherAuthor','linked_story_author_verified':True}]}
        self.assertEqual(queue_admin.proof_eligible_authors(ledger,now=100),set())

    def test_rejects_stale_proof_ledger(self):
        ledger={'built_unix':100,'owner_post_ids':['owner123'],'proof_scan_complete':True,'entries':[
            {'author':'A','thread_id':'owner123','comment_url':'https://www.reddit.com/c/','reddit_link':'https://redd.it/abc','linked_story_author':'A','linked_story_author_verified':True}]}
        self.assertEqual(queue_admin.proof_eligible_authors(ledger,now=100000),set())

    def test_prior_removals_are_fully_dispositioned(self):
        import json, queue_admin as QA
        audit=json.loads((ROOT/'cache'/'unproven_removed.json').read_text(encoding='utf-8'))['entries']
        allowed={'restored_author_history','restored_owner_override','removed_no_author_history',
                 'published_elsewhere','proof_pending_link_author','restore_pending_archive',
                 'restore_pending_packer'}
        self.assertTrue(audit)
        self.assertTrue({x.get('status') for x in audit} <= allowed)
        for x in audit:
            self.assertTrue(x.get('post_id'), 'every prior-removal record keeps its Reddit post id')

    def test_restored_stories_are_preserved_not_dropped(self):
        import json, queue_admin as QA, episode_queue as EQ
        audit=json.loads((ROOT/'cache'/'unproven_removed.json').read_text(encoding='utf-8'))['entries']
        restored={x['post_id'] for x in audit
                  if x.get('status') in ('restored_author_history','restored_owner_override')}
        q=EQ.load(); in_queue={m.group(1).lower() for items in q.values() for it in items
                               if (m:=__import__('re').search(r'/comments/([a-z0-9]+)', str(it.get('url') or ''), __import__('re').I))}
        hold=json.loads((ROOT/'cache'/'alternation_hold.json').read_text(encoding='utf-8'))
        in_hold={m.group(1).lower() for it in hold.get('reddit_stories_submitted', [])
                 if (m:=__import__('re').search(r'/comments/([a-z0-9]+)', str(it.get('url') or ''), __import__('re').I))}
        self.assertTrue(restored, 'restoration produced eligible records')
        missing=sorted(restored-in_queue-in_hold)
        self.assertEqual(missing, [], f'restored stories must be queued or held: {missing[:5]}')

    def test_all_145_prior_removals_are_restored(self):
        import json
        audit=json.loads((ROOT/'cache'/'unproven_removed.json').read_text(encoding='utf-8'))['entries']
        self.assertEqual(len(audit),145)
        self.assertEqual([x for x in audit if str(x.get('status','')).startswith('removed')],[])
        bases={x.get('status') for x in audit}
        self.assertTrue(bases <= {'restored_author_history','restored_owner_override'}, bases)

    def test_owner_override_authors_recorded_in_ledger(self):
        import json, queue_admin as QA
        led=json.loads((ROOT/'cache'/'submission_proof_ledger.json').read_text(encoding='utf-8'))
        ov={str(a).strip().casefold() for a in led.get('owner_override_authors',[])}
        self.assertTrue(ov, 'override authors must be recorded, not silently treated as proof')
        self.assertTrue(ov <= QA.proof_eligible_authors(led), 'override authors are eligible for repack')

    def test_owner_subreddit_author_is_self_proving(self):
        ledger={'built_unix':9999999999,'owner_post_ids':[],'proof_scan_complete':True,
                'entries':[],'exempt_authors':['SubAuthor']}
        self.assertEqual(queue_admin.proof_eligible_authors(ledger,now=100),{'subauthor'})

    def test_exempt_authors_need_a_complete_scan(self):
        ledger={'built_unix':9999999999,'owner_post_ids':[],'proof_scan_complete':False,
                'entries':[],'exempt_authors':['SubAuthor']}
        self.assertEqual(queue_admin.proof_eligible_authors(ledger,now=100),set())
        stale={'built_unix':100,'owner_post_ids':[],'proof_scan_complete':True,
               'entries':[],'exempt_authors':['SubAuthor']}
        self.assertEqual(queue_admin.proof_eligible_authors(stale,now=100000),set())

    def test_backlog_section_is_not_part_of_the_main_queue(self):
        import re, queue_admin as QA, episode_queue as EQ
        txt=(ROOT/'cache'/'Episode Queue.txt').read_text(encoding='utf-8')
        # The backlog section is only written when something is actually waiting.
        # When every story is queued it is legitimately absent - what must never
        # happen is backlog items leaking INTO the numbered queue.
        eps = EQ.load()
        self.assertTrue('## BACKLOG' in txt or eps,
                        'absent backlog section is only OK when the queue carries episodes')
        # No backlog-id may appear inside a numbered episode.
        if '## BACKLOG' in txt:
            main_bodies = txt.split('## BACKLOG')[0]
            for pid in QA.load_backlog_items()['reddit_stories_submitted'][:20]:
                m2 = re.search(r'/comments/([a-z0-9]+)', str(pid.get('url') or ''), re.I)
                if m2:
                    self.assertNotIn(m2.group(1), main_bodies.split('## BACKLOG')[0])
        main, backlog = QA._split_backlog(txt)
        self.assertNotIn('## BACKLOG', main)
        self.assertNotIn('BACKLOG', [l for l in main.splitlines() if l.startswith('##')][-1] if main.splitlines() else '')
        q=EQ.load()
        kinds=[EQ.episode_theme(e) or EQ.episode_type(e) for e in sorted(q)]
        # Round-robin: confessions and every story theme take turns, so consecutive
        # STORY episodes are fine as long as their kinds differ; only a single
        # trailing run is permitted when the other kinds run out of inventory.
        self.assertTrue(QA.alternation_ok(kinds),
                        f'main queue must round-robin (single trailing run allowed): {kinds}')

    def test_backlog_items_round_trip(self):
        import queue_admin as QA
        bl=QA.load_backlog_items()
        stored=QA.read_backlog()
        for it in bl['reddit_stories_submitted']:
            self.assertTrue(it.get('author') and it.get('title') and it.get('url'),
                            f'backlog item lost metadata: {it}')
            self.assertGreater(it['words'], 0)
        # every URL in the backlog section must parse back out
        import re
        urls_in_text=set(re.findall(r'https?://\S+', stored))
        for it in bl['reddit_stories_submitted']:
            self.assertIn(it['url'], urls_in_text)

    def test_all_restored_stories_are_queued_or_backlogged(self):
        import json, re, queue_admin as QA, episode_queue as EQ
        a=json.loads((ROOT/'cache'/'unproven_removed.json').read_text(encoding='utf-8'))['entries']
        restored={str(x['post_id']).lower() for x in a}
        q=EQ.load()
        main={m.group(1).lower() for v in q.values() for it in v
              if (m:=re.search(r'/comments/([a-z0-9]+)',str(it.get('url') or ''),re.I))}
        bl={m.group(1).lower() for it in QA.load_backlog_items()['reddit_stories_submitted']
            if (m:=re.search(r'/comments/([a-z0-9]+)',str(it.get('url') or ''),re.I))}
        missing=sorted(restored-main-bl)
        self.assertEqual(missing, [], f'restored stories must live in the queue or the backlog: {missing[:5]}')

    def test_themed_episodes_alternate_without_repeating_a_theme(self):
        import episode_queue as EQ, queue_admin as QA
        q=EQ.load(); eps=sorted(q)
        themes=[EQ.episode_theme(e) for e in eps]
        modes=[EQ.episode_type(e) for e in eps]
        kinds=[t or m for t,m in zip(themes,modes)]
        self.assertTrue(QA.alternation_ok(kinds),
                        f'round-robin may only end in a single trailing run: {kinds}')
        self.assertTrue(any(themes), 'at least one themed story episode is queued')
        self.assertTrue(len({k for k in kinds})>=3, f'round-robin should rotate several kinds: {set(kinds)}')

    def test_episode_type_stays_canonical_for_themed_headers(self):
        import episode_queue as EQ
        q=EQ.load()
        for e in sorted(q):
            self.assertIn(EQ.episode_type(e), ('reddit_stories_submitted','confessions_scraped'))

if __name__=='__main__': unittest.main(verbosity=2)
