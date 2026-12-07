#!/usr/bin/env python3
"""Fail-closed DRS alternating queue master. Use --apply for one scan/update."""
from __future__ import annotations
import argparse, json, os, re, shutil, subprocess, sys, time
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]; PY=ROOT/'python'; CACHE=ROOT/'cache'; QUEUE=CACHE/'Episode Queue.txt'
sys.path.insert(0,str(PY)); import episode_queue

def run(args, *, check=True):
    p=subprocess.run([sys.executable,*map(str,args)],cwd=ROOT,text=True,encoding='utf-8',errors='replace',capture_output=True)
    if p.stdout: print(p.stdout,end='')
    if p.returncode:
        detail=f"command failed ({p.returncode}): {' '.join(map(str,args))}\n{(p.stderr or '')[-2400:]}"
        if check: raise RuntimeError(detail)
        print(f"[WARN - NON-FATAL] {detail}")
    return p.stdout or ''

def kind_rows():
    return [(int(n), 'confessions_scraped' if k.lower().startswith('confessions')
             else 'reddit_stories_submitted')
            for n, k in re.findall(r'^## EP(\d+).*?\bkind=([a-z_]+)',
                                  QUEUE.read_text(encoding='utf-8'), re.M)]

def _rotation_class(kind):
    kind = str(kind or "").strip().lower()
    if kind.startswith("confessions") or kind == "confessions":
        return "confessions"
    if kind == "creepypasta_fandom_wiki":
        return "creepypasta"
    if kind in {"submitted_stories", "reddit_stories_submitted"}:
        return "submitted"
    import video_types as VT
    if kind in VT.VIDEO_TYPES and VT.VIDEO_TYPES[kind].get("parent") == "submitted_stories":
        return "submitted"
    return "unknown"


def rotation_violations(rows):
    """Return full three-class cadence violations after the immutable prefix."""
    import episode_state as ES
    kinds = [(n, _rotation_class(episode_queue.episode_theme(n, QUEUE) or k))
             for n, k in rows]
    if not kinds:
        return []
    pinned = [n for n, _ in kinds
              if (ES.state(n) in (ES.BUILDING, ES.PUBLISHED)
                  or (ROOT / "episodes" / f"episode_{n:03d}").exists())]
    if pinned and pinned != [n for n, _ in kinds[:len(pinned)]]:
        return [("pinned episodes are not a contiguous prefix", pinned)]
    cycle = ["creepypasta", "confessions", "submitted"]
    if pinned:
        last = kinds[len(pinned) - 1][1]
        if last not in cycle:
            return [("unknown pinned-prefix category", last)]
        offset = (cycle.index(last) + 1) % 3
        tail = kinds[len(pinned):]
    else:
        offset, tail = 0, kinds
    errors = []
    for index, (number, actual) in enumerate(tail):
        expected = cycle[(offset + index) % 3]
        if actual != expected:
            errors.append((number, expected, actual))
    return errors


def assert_alternating():
    rows = [(n, episode_queue.episode_theme(n, QUEUE) or k) for n, k in kind_rows()]
    bad = rotation_violations(rows)
    if bad:
        raise RuntimeError(f"queue does not complete the three-class round-robin: {bad[:12]}")
    return rows

def refresh_published(apply=False):
    run([PY/'published_stories.py','--build'])
    ledger=json.loads((CACHE/'completed_stories.json').read_text(encoding='utf-8'))
    if int(ledger.get('channel_videos',0))<1 or int(ledger.get('built_utc',0))<time.time()-900: raise RuntimeError('YouTube description ledger stale/empty; refusing purge')
    run([PY/'queue_admin.py','purge-published'] + (['--apply'] if apply else []))
    if apply: run([PY/'queue_admin.py','sync','--apply'])
    return ledger

def refresh_completed_ledger(apply=False):
    # Rebuild the completed-episodes ledger from the channel,
    # then re-export queue.json so the website's Completed
    # Episodes list picks up newly published videos.
    run([PY/'published_stories.py','--build'])
    if apply:
        run([ROOT/'python'/'queue_web_export.py'])
        return

def ingest_web_submissions(apply=False):
    # Website "Submit story" flow (2026-10-14): pull web submissions
    # from the drs-story-queue repo, verify each Reddit post against
    # Arctic Shift (atomic for multipart - all parts must verify or
    # nothing queues), and feed the verified parts through the
    # canonical repack under ALL queue rules. Runs before the owner-
    # post sweep so web submissions repack in the same pass.
    run([ROOT/'tools'/'queue_repo_sync.py','pull'], check=False)
    args = [ROOT/'tools'/'ingest_web_submissions.py'] + (['--apply'] if apply else [])
    out = run(args)
    if apply:
        run([PY/'queue_web_export.py'])
    return out


def refresh_proof():
    report=json.loads((CACHE/'reddit_delivery_report.json').read_text(encoding='utf-8'))
    from datetime import datetime,timezone
    stamp=report.get('run_at'); parsed=datetime.fromisoformat(str(stamp).replace('Z','+00:00')) if stamp else None
    if not parsed or (datetime.now(timezone.utc)-parsed.astimezone(timezone.utc)).total_seconds()>86400: raise RuntimeError('owner-post history scan stale')
    if report.get('proof_scan_complete') is not True or report.get('proof_scan_errors'):
        raise RuntimeError('owner-post proof scan incomplete; refusing eligibility decisions')
    owner_ids={str(x) for x in report.get('owner_post_ids',[])}
    if report.get('proof_scan_complete') is not True: raise RuntimeError('proof report lacks complete owner-post coverage')
    entries=[]
    for x in report.get('historical_proofs',[]):
        if str(x.get('thread_id') or '') not in owner_ids: continue
        if not x.get('author') or not x.get('reddit_link') or not x.get('comment_url'): continue
        if x.get('linked_story_author_verified') is not True or str(x.get('linked_story_author') or '').casefold()!=str(x.get('author') or '').casefold(): continue
        entries.append(x)
    # Empty is valid only with a completed post/comment scan; uncertain authors
    # remain deferred and are not misreported as having no history.
    dest=CACHE/'submission_proof_ledger.json'; tmp=dest.with_suffix('.json.tmp')
    tmp.write_text(json.dumps({'built_unix':int(time.time()),'owner_post_ids':sorted(owner_ids),'entries':entries,
        'uncertain_authors':report.get('proof_uncertain_authors',[]),'proof_scan_complete':True},indent=2,ensure_ascii=False),encoding='utf-8'); tmp.replace(dest)
    return entries

def proof_audit():
    ledger=json.loads((CACHE/'submission_proof_ledger.json').read_text(encoding='utf-8'))
    owner_ids={str(x) for x in ledger.get('owner_post_ids',[])}
    _exempt={str(a).strip().casefold() for a in ledger.get('exempt_authors',[]) if str(a).strip()}
    _exempt|={str(a).strip().casefold() for a in ledger.get('owner_override_authors',[]) if str(a).strip()}
    authors={str(x.get('author') or '').strip().casefold():x for x in ledger.get('entries',[])
             if x.get('author') and str(x.get('thread_id') or '') in owner_ids and x.get('reddit_link') and x.get('comment_url')
             and x.get('linked_story_author_verified') is True and str(x.get('linked_story_author') or '').casefold()==str(x.get('author') or '').casefold()}
    q=episode_queue.load(QUEUE); good=[]; bad=[]
    for ep,items in q.items():
        if episode_queue.episode_type(ep,QUEUE)!='reddit_stories_submitted': continue
        for x in items:
            author=str(x.get('author') or '').strip().casefold()
            row={'episode':ep,'author':x.get('author'),'title':x.get('title'),'url':x.get('url')}
            (good if (author in authors or author in _exempt) else bad).append(row)
    verified=[]
    for x in good:
        receipt=authors.get(str(x['author']).strip().casefold(), {})
        verified.append({**x,'proof_author_comment':receipt.get('comment_url'),
                         'proof_owner_post':receipt.get('owner_post_url') or f"https://www.reddit.com/comments/{receipt.get('thread_id')}/",
                         'proof_reddit_link':receipt.get('reddit_link') or f"https://www.reddit.com/comments/{receipt.get('post_id')}/"})
    return verified,bad,ledger

def write_audit(verified,ledger):
    proof_path=CACHE/'submission_proof_ledger.json'; tmp=proof_path.with_suffix('.json.tmp')
    ledger['queued_verified']=verified; tmp.write_text(json.dumps(ledger,indent=2,ensure_ascii=False),encoding='utf-8'); tmp.replace(proof_path)
    lines=['Submission proof audit - active queue Stories only','']
    lines += [f"EP{x['episode']} | {x['author']} - {x['title']} | {x.get('proof_author_comment','')} | owner post {x.get('proof_owner_post','')}" for x in verified]
    (ROOT/'docs'/'submission_proof_audit.txt').write_text('\\n'.join(lines)+'\\n',encoding='utf-8')

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--apply',action='store_true'); ap.add_argument('--audit-only',action='store_true'); args=ap.parse_args()
    CACHE.mkdir(parents=True,exist_ok=True); lock=CACHE/'master_discovery.lock'; backup=None
    try:
        fd=os.open(lock,os.O_CREAT|os.O_EXCL|os.O_WRONLY); os.write(fd,str(os.getpid()).encode()); os.close(fd)
    except FileExistsError: raise SystemExit('[FAIL CLOSED] master runner lock exists')
    try:
        backup=CACHE/f"Episode Queue.txt.bak_master_{time.strftime('%Y%m%d_%H%M%S')}"; shutil.copy2(QUEUE,backup)
        if args.apply and not args.audit_only:
            ingest_web_submissions(apply=True)
        yt=refresh_published(apply=args.apply); rows=kind_rows()

        proof_path=CACHE/'submission_proof_ledger.json'; proof=json.loads(proof_path.read_text(encoding='utf-8')) if proof_path.exists() else {'built_unix':0}
        if not args.audit_only:
            print('[master] refreshing complete Reddit owner-post comment history')
            run([PY/'daily_story_delivery.py','--dry-run']); refresh_proof(); proof=json.loads(proof_path.read_text(encoding='utf-8'))
        if args.apply and not args.audit_only:
            print('[master] restoring prior Stories newly eligible under author-history proof')
            # The restore repack runs the story content gate, which calls the
            # DRS-owned Gemma server on :8083. A discovery invoked directly (no
            # episode runtime in this process) must own a temporary model
            # session, otherwise every restore fails on a refused connection.
            import drs_runtime
            with drs_runtime.model_session("llm"):
                run([PY/'restore_author_history.py','--apply'])
            rows=kind_rows()
        verified,missing,proof=proof_audit()
        if args.audit_only or not args.apply:
            bad=rotation_violations(rows)
            print(json.dumps({'mode':'audit' if args.audit_only else 'dry-run','videos_scanned':yt.get('channel_videos'),'queue_episodes':len(rows),'alternation_violations':bad,'stories_proven':len(verified),'stories_without_proof':len(missing),'proof_ledger_age_seconds':int(time.time()-int(proof.get('built_unix',0)))},indent=2)); return 0
        # ROUND-ROBIN (Joe, 2026-10-09 / 2026-10-15): the next
        # episode kind follows the last queued episode in the
        # rotation of exactly THREE kinds - Submitted Stories,
        # Confessions, and Fandom Wiki. Every submitted_stories
        # sub-type (creepypasta, released_files, journal_entry,
        # internet_log, urban_legend, misc_submitted) is
        # considered to be "Submitted Stories" for the rotation,
        # so they share ONE slot instead of each getting its own.
        _rot=['confessions_scraped','submitted_stories','creepypasta_fandom_wiki']
        def _rr_kind_of(k: str) -> str:
            if k == 'confessions_scraped':
                return 'confessions_scraped'
            if k == 'creepypasta_fandom_wiki':
                return 'creepypasta_fandom_wiki'
            # any submitted_stories sub-type collapses into
            # the single Submitted Stories rotation slot
            import video_types as _VT
            return 'submitted_stories' if (k in _VT.VIDEO_TYPES and _VT.VIDEO_TYPES[k].get('parent') == 'submitted_stories') else k
        if not rows: next_kind='confessions_scraped'
        else:
            _lastk=_rr_kind_of(episode_queue.episode_theme(rows[-1][0],QUEUE) or rows[-1][1])
            next_kind=_rot[(_rot.index(_lastk)+1)%len(_rot)] if _lastk in _rot else 'confessions_scraped'
        print(f'[master] next source required: {next_kind}')
        # The owner subreddit r/SplitNode_Horror is scanned by the story sweep, and
        # Joe requires that scan on EVERY run, so the sweep always executes; the
        # Confessions scan tops up only when the next required kind is a
        # Confessions episode.
        # Keep the video-type typing and themed groups current BEFORE the scan so
        # the repacker places each new story into its themed episode kind.
        run([PY/'theme_episodes.py'])
        run([PY/'daily_story_delivery.py'])
        if next_kind=='confessions_scraped':
            run([PY/'discover_confessions.py','--apply','--max-search-days','7','--max-lookback-days','180','--max-per-run','100'])
        # CREEPYPASTA FANDOM WIKI (Joe, 2026-10-15): scrape ONE qualifying
        # (45min+, PotM/Spotlight, never-before-used) CreepyPasta Wiki story
        # ONLY when it is the fandom wiki's turn in the round-robin. When the
        # queue is full of other kinds, the rotation simply moves on and the
        # fandom scrape waits for its own slot - it never crowds out another
        # theme, and each story becomes exactly one episode.
        if next_kind=='creepypasta_fandom_wiki':
            print('[master] round-robin: CreepyPasta Fandom Wiki turn - scraping one story')
            run([PY/'fandom_queue.py','--add','--apply','--max','1'])

        rows=assert_alternating()
        run([PY/'published_stories.py','--build']); run([PY/'queue_admin.py','sync','--apply']); status=run([PY/'queue_admin.py','status'])
        if '[OK] no drift found' not in status: raise RuntimeError('queue status drift check did not pass')
        # FINAL GH SYNC (best-practice data flow, 2026-10-15):
        # re-export the website payload from the just-repacked
        # queue, then push queue.json + submissions.json to the
        # drs-story-queue repo. This is the last writer of the
        # cycle, so the live Netlify site always ends up
        # showing the newest queue + submission statuses.
        run([PY/'queue_web_export.py'])
        run([ROOT/'tools'/'queue_repo_sync.py','push','master cron repack - queue.json updated'])
        print('[master] queue repo synced for the website')

        proof= json.loads(proof_path.read_text(encoding='utf-8')); verified,missing,proof=proof_audit(); write_audit(verified,proof)
        if missing: raise RuntimeError(f'active queue has {len(missing)} Stories without provenance proof')

        print(json.dumps({'status':'success','queue_episodes':len(rows),'strict_alternation':True,'next_required_kind':next_kind,'proof_failures_in_queue':len(missing),'backup':str(backup)},indent=2)); return 0
    except Exception as e:
        print(f'[MASTER FAILED CLOSED] {e}',file=sys.stderr)
        if backup and QUEUE.exists():
            try:
                rs=kind_rows()
                if any(rs[i][1]==rs[i-1][1] for i in range(1,len(rs))): shutil.copy2(backup,QUEUE); print(f'[ROLLBACK] restored {backup}',file=sys.stderr)
            except Exception as er: print(f'[ROLLBACK ERROR] {er}',file=sys.stderr)
        return 2
    finally:
        try: lock.unlink()
        except OSError: pass
if __name__=='__main__': raise SystemExit(main())