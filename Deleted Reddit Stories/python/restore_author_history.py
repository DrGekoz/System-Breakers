#!/usr/bin/env python3
"""Restore DRS Stories removed under the superseded exact-link provenance rule."""
from __future__ import annotations
import argparse, json, re, subprocess, sys, time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'python'))
import queue_admin as QA
import episode_queue as EQ

def ids_in_items(items):
    out=set()
    for item in items:
        m=re.search(r"/comments/([a-z0-9]+)",str(item.get('url') or ''),re.I)
        if m: out.add(m.group(1).lower())
    return out

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--apply',action='store_true')
    args=ap.parse_args()
    report=json.loads((ROOT/'cache'/'reddit_delivery_report.json').read_text(encoding='utf-8'))
    if report.get('proof_scan_complete') is not True or report.get('proof_scan_errors'):
        raise RuntimeError('cannot restore or reject items without a complete owner-post comment scan')
    proof=json.loads((ROOT/'cache'/'submission_proof_ledger.json').read_text(encoding='utf-8'))
    if not proof.get('owner_post_ids') or int(proof.get('built_unix',0))<time.time()-86400:
        raise RuntimeError('author-level proof ledger is stale or incomplete')
    eligible=QA.proof_eligible_authors(proof)
    audit_path=ROOT/'cache'/'unproven_removed.json'
    audit=json.loads(audit_path.read_text(encoding='utf-8'))
    records=audit.get('entries',[])
    if len(records)<145 or len({str(x.get('post_id')) for x in records})!=len(records):
        raise RuntimeError(f'expected at least the 145-item prior removal audit, found {len(records)} entries / {len({str(x.get("post_id")) for x in records})} unique IDs')
    published=QA._published_ids()
    uncertain={str(a).strip().casefold() for a in proof.get('uncertain_authors',[])}
    restore_pool=[x for x in records if str(x.get('post_id') or '').lower() not in published]
    eligible_records=[x for x in restore_pool if str(x.get('author') or '').strip().casefold() in eligible]
    # Joe, 2026-10-09: "we want those 145 stories back". Authors that still lack an
    # owner-post proof link are restored under explicit owner instruction, and the
    # basis is recorded so it is never mistaken for verified proof.
    override_records=[x for x in restore_pool if str(x.get('author') or '').strip().casefold() not in eligible]
    override_authors=sorted({str(x.get('author') or '').strip() for x in override_records if str(x.get('author') or '').strip()})
    pending_records=[x for x in records if str(x.get('author') or '').strip().casefold() in uncertain and str(x.get('post_id') or '').lower() not in published]
    queue=EQ.load(); queued_ids=ids_in_items([it for items in queue.values() for it in items])
    current_hold=json.loads((ROOT/'cache'/'alternation_hold.json').read_text(encoding='utf-8'))
    held_ids=ids_in_items(current_hold.get('reddit_stories_submitted',[]))
    pending_path=ROOT/'cache'/'proof_pending_story_items.json'; pending_store=json.loads(pending_path.read_text(encoding='utf-8')) if pending_path.exists() else {'items': []}
    pending_ids=ids_in_items(pending_store.get('items',[]))
    available_ids=queued_ids|held_ids|pending_ids
    restore_records=[x for x in restore_pool if str(x.get('post_id') or '').lower() not in available_ids]
    ids=[str(x['post_id']).lower() for x in restore_records]
    print(f"Prior removed: {len(records)} | proof-eligible: {len(eligible_records)} | owner-ordered overrides: {len(override_records)} | already available: {len(restore_pool)-len(restore_records)}")
    print(f"Eligible original source IDs to re-fetch: {len(ids)}")
    posts=QA._fetch_posts(ids)
    missing=[pid for pid in ids if pid not in posts]
    print(f"Archive source records recovered: {len(posts)}/{len(ids)}; unavailable: {len(missing)}")
    have_urls={str(it.get('url') or '') for items in queue.values() for it in items}
    add=[]
    original_by_id={str(x['post_id']).lower():x for x in restore_records}
    for pid in ids:
        rec=posts.get(pid)
        if not rec: continue
        url=QA._post_url(rec,pid)
        if url in have_urls: continue
        add.extend(QA.order_episode_parts([{'author':rec.get('author') or original_by_id[pid].get('author') or '',
            'title':(rec.get('title') or original_by_id[pid].get('title') or '').strip(),
            'url':url,'words':QA._post_words(rec),'posted':int(rec.get('created_utc') or 0)}]))
        have_urls.add(url)
    if not args.apply:
        result=QA.do_repack(quiet=True,add_story_items=add or None,apply=False)
        print(json.dumps({'mode':'dry-run','restore_items_available':len(add),'archive_missing':missing,
                          'planned_episodes':len(result.get('plan',[])),'proof_authors':len(eligible)},indent=2))
        return 0
    if missing:
        print('[WARN] Archive misses will remain explicitly pending; do not mark them restored.')
    if args.apply and override_authors:
        led_path=ROOT/'cache'/'submission_proof_ledger.json'
        led=json.loads(led_path.read_text(encoding='utf-8'))
        led['owner_override_authors']=sorted({str(a) for a in led.get('owner_override_authors',[])}|set(override_authors))
        _tmp=led_path.with_suffix('.json.tmp'); _tmp.write_text(json.dumps(led,indent=2,ensure_ascii=False),encoding='utf-8'); _tmp.replace(led_path)
        print(f"owner-override authors recorded: {len(override_authors)} -> {override_authors}")
    # Persist recovered records before asking the canonical planner to move the
    # queue. On an incomplete rotation the master must continue scanning other
    # sources, with these items retained in alternation_hold.
    if add:
        hold_store = current_hold if isinstance(current_hold, dict) else {}
        raw_held_rows = hold_store.get('reddit_stories_submitted', [])
        if not isinstance(raw_held_rows, list):
            raise RuntimeError('alternation_hold reddit_stories_submitted is not a list; refusing to overwrite it')
        held_rows = list(raw_held_rows)
        held_now = ids_in_items(held_rows)
        for item in add:
            pid_match = re.search(r"/comments/([a-z0-9]+)", str(item.get('url') or ''), re.I)
            pid = pid_match.group(1).lower() if pid_match else ''
            if pid and pid not in held_now:
                held_rows.append(item)
                held_now.add(pid)
        hold_store['reddit_stories_submitted'] = held_rows
        tmp_hold = ROOT/'cache'/'alternation_hold.json.tmp'
        tmp_hold.write_text(json.dumps(hold_store, indent=2, ensure_ascii=False), encoding='utf-8')
        tmp_hold.replace(ROOT/'cache'/'alternation_hold.json')
        print(f"Saved {len(add)} restored source(s) in alternation_hold before planning")
    queue_path = ROOT/'cache'/'Episode Queue.txt'
    queue_before = queue_path.read_bytes()
    try:
        result=QA.do_repack(quiet=True,add_story_items=None,apply=True)
    except RuntimeError as exc:
        print(f"[DEFERRED - QUEUE UNCHANGED] {exc}")
        if queue_path.read_bytes() != queue_before:
            raise RuntimeError("repack raised after changing the queue; refusing to continue the master sweep") from exc
        return 0
    q=EQ.load(); queue_ids=ids_in_items([it for items in q.values() for it in items])
    hold=json.loads((ROOT/'cache'/'alternation_hold.json').read_text(encoding='utf-8'))
    hold_ids=ids_in_items(hold.get('reddit_stories_submitted',[]))
    pending_store=json.loads(pending_path.read_text(encoding='utf-8')) if pending_path.exists() else {'items': []}
    pending_ids=ids_in_items(pending_store.get('items',[]))
    preserved=queue_ids|hold_ids
    unresolved_preserved=pending_ids
    # Update the historical removal audit only after the canonical repack succeeds.
    by_id={str(x.get('post_id') or '').lower():x for x in records}
    receipt_by_author={}
    for row in proof.get('entries',[]):
        a=str(row.get('author') or '').strip().casefold()
        if a in eligible and a not in receipt_by_author: receipt_by_author[a]=row
    for pid,row in by_id.items():
        author=str(row.get('author') or '').strip().casefold()
        if pid in published:
            row.update(status='published_elsewhere',reason='matched published source ledger; not restored')
        elif author in uncertain and author not in eligible:
            row.update(status='proof_pending_link_author',reason='owner-post Reddit link found but linked-story author could not be verified')
        elif pid in preserved:
            if author in eligible:
                rec=receipt_by_author.get(author,{})
                row.update(status='restored_author_history',reason='restored: author linked their own Reddit Story in a comment on a Joe-authored post',
                           proof_comment_url=rec.get('comment_url'),proof_owner_post_url=rec.get('owner_post_url'),proof_reddit_link=rec.get('reddit_link'))
            else:
                row.update(status='restored_owner_override',
                           reason="restored on owner instruction: this author has no owner-post proof link, but their stories were submitted/published to the channel and Joe ordered all 145 restored")
        elif pid in missing:
            row.update(status='restore_pending_archive',reason='source body is not currently returned by Arctic Shift')
        else:
            row.update(status='restore_pending_packer',reason='source was fetched but the story is not in the active queue/hold after dedupe; investigate')
    tmp=audit_path.with_suffix('.json.tmp');tmp.write_text(json.dumps(audit,indent=2,ensure_ascii=False),encoding='utf-8');tmp.replace(audit_path)
    # Verify strict ordering and every restored ID's disposition, then refresh generated reports.
    kinds=[EQ.episode_theme(ep,str(ROOT/'cache'/'Episode Queue.txt'))
           or EQ.episode_type(ep,str(ROOT/'cache'/'Episode Queue.txt'))
           for ep in sorted(q)]
    violations=[] if QA.alternation_ok(kinds) else [i for i in range(1,len(kinds)) if kinds[i]==kinds[i-1]]
    if violations: raise RuntimeError(f'canonical repack produced alternation violations: {violations}')
    missing_eligible=[pid for pid in ids if pid not in preserved and pid not in published]
    subprocess.run([sys.executable,str(ROOT/'python'/'published_stories.py'),'--build'],cwd=ROOT,check=True)
    subprocess.run([sys.executable,str(ROOT/'python'/'queue_admin.py'),'sync','--apply'],cwd=ROOT,check=True)
    status=subprocess.run([sys.executable,str(ROOT/'python'/'queue_admin.py'),'status'],cwd=ROOT,check=True,text=True,capture_output=True).stdout
    if 'no drift found' not in status.lower(): raise RuntimeError('queue status did not confirm no drift: '+status[-1200:])
    print(json.dumps({'mode':'applied','restore_source_records':len(add),'restored_records':sum(x.get('status')=='restored_author_history' for x in records),
      'eligible_authors':len(eligible),'proof_pending_link_author':sum(x.get('status')=='proof_pending_link_author' for x in records),'still_pending_archive':sum(x.get('status')=='restore_pending_archive' for x in records),
      'still_pending_packer':sum(x.get('status')=='restore_pending_packer' for x in records),
      'no_history_removed':sum(x.get('status')=='removed_no_author_history' for x in records),
      'restored_owner_override':sum(x.get('status')=='restored_owner_override' for x in records),
      'published_excluded':sum(x.get('status')=='published_elsewhere' for x in records),
      'active_queue_episodes':len(q),'active_episode_kinds':kinds,'hold_story_ids':len(hold_ids),'proof_pending_story_ids':len(unresolved_preserved),
      'alternation_violations':violations,'missing_eligible_source_ids':missing_eligible,'backup':result.get('backup')},indent=2))
    print(status)
    return 0
if __name__=='__main__': raise SystemExit(main())