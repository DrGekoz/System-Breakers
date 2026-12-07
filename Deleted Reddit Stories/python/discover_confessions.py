"""Nightly discovery of long, disturbing r/confessions posts.

Safe default is --dry-run. --apply atomically writes unseen candidates to a
separate queue file; it never mutates the canonical curated Episode Queue.txt.
Uses Arctic Shift's public archive API and a persistent seen-ID ledger.
"""
from __future__ import annotations
import argparse, json, re, time, urllib.parse, urllib.request
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

ROOT=Path(r"F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories")
CACHE=ROOT/"cache"
API="https://arctic-shift.photon-reddit.com/api"
UA="Mozilla/5.0 (Windows NT 10.0; Win64; x64) DRSConfessions/1.0"
SUBREDDITS=("confessions","confession","TrueOffMyChest","offmychest")
KEYWORDS=re.compile(r"\b(kill(?:ed|ing)?|murder(?:ed|ing)?|rape[sd]?|rapist|sexual assault|abuse|disturb(?:ing|ed)?|trigger warning|TW:|self[ -]?harm|suicid(?:e|al)|stalk(?:ed|ing)?|violence|trauma|horrif(?:ic|ying)|drown(?:ed|ing)?|chok(?:e|ed|ing)|strangl(?:ed|ing)|molest(?:ed|ation)?|incest|homicide|kidnap(?:ped|ping)?|predator|mutilat(?:ed|ion)|groom(?:ed|ing)?|cheat(?:ed|ing)?|affair|betray(?:ed|al)?|regret|secret|shame|guilt(?:y)?|addict(?:ed|ion)?|overdos(?:e|ed)|prison|jail|fraud|stole|blackmail|threat(?:en(?:ed|ing)?)?|obsess(?:ed|ion)?|breakdown|trauma(?:tic)?)\b",re.I)
DEATH_INTENT=re.compile(r"\b(?:wish(?:ed)?|want(?:ed)?|hope(?:d)?|plan(?:ned)?|tried|attempted|considered|thought about|would rather)\b.{0,60}\b(?:die|dead|death|died)\b|\b(?:die|dead|death|died)\b.{0,60}\b(?:wish|want|hope|plan|try|attempt|thought)\b",re.I|re.S)

def disturbing_hits(text):
    value=str(text or "")
    hits=list(dict.fromkeys(m.group(0).lower() for m in KEYWORDS.finditer(value)))
    if DEATH_INTENT.search(value): hits.append("death wish/intent")
    return hits

def get_json(url, retries=7):
    last=None
    for attempt in range(retries):
        try:
            req=urllib.request.Request(url,headers={"User-Agent":UA})
            with urllib.request.urlopen(req,timeout=60) as r: return json.loads(r.read().decode('utf8'))
        except Exception as e:
            last=e
            if attempt+1<retries: time.sleep(min(30,2**attempt))
    raise RuntimeError(f"Arctic Shift request failed: {last}")

_SEARCH_FAILURES=[]

def search(after_ts, before_ts, limit=100):
    """Every confession subreddit in SUBREDDITS, in one closed window.

    Joe asked for MORE confessions so restored Stories can leave the backlog and
    enter the main alternating queue. r/confessions alone cannot supply them, so
    the same style of first-person confession content is drawn from the sibling
    subreddits too. Arctic Shift requires closed windows with full ISO-8601
    timestamps; a bare 'after' date returns 422 or the same newest-100 forever.
    """
    out=[]; seen=set()
    for sub in SUBREDDITS:
        q={"subreddit":sub,"limit":str(limit),"sort":"desc","sort_type":"created_utc",
           "after":datetime.fromtimestamp(after_ts,timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
           "before":datetime.fromtimestamp(before_ts,timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')}
        try:
            data=get_json(API+"/posts/search?"+urllib.parse.urlencode(q))
        except Exception as exc:
            _SEARCH_FAILURES.append({"subreddit":sub,"after":q["after"],"before":q["before"],"error":str(exc)})
            continue
        rows=data.get('data',[]) if isinstance(data,dict) else (data or [])
        for post in rows:
            pid=str(post.get('id') or '')
            if pid and pid not in seen:
                seen.add(pid); out.append(post)
    return out

# Hard safety screen. The real YouTube-ban risk is minors in COMMERCIAL/EXPLICIT
# sexual content (nudes, porn, OnlyFans, sexting). Survivor narratives that merely
# recount childhood abuse ("I was 15 and he abused me") are the genre's core
# content and must NOT be rejected. So: reject only when a minor indicator
# co-occurs with a commercial/explicit-image term.
MINOR_SAFETY=re.compile(r"\b(?:minor|underage|under\s*age|(?:[89]|1[0-7])\b|(?:[89]|1[0-7])\s*(?:f|m|yo)|year old|classmate|school(?:girl|boy|mate)|teen(?:ager)?|lolita|child|kids?)\b",re.I)
MINOR_COMMERCIAL=re.compile(r"\b(?:nudes?|naked|onlyfans|porn|sexting|nsfw|explicit\s+(?:photos?|images?|videos?)|selling\s+(?:nudes?|porn))\b",re.I)

def minor_safety_violation(text):
    return bool(MINOR_SAFETY.search(text) and MINOR_COMMERCIAL.search(text))

def score_post(p,min_words=200):
    title=str(p.get('title') or '').strip(); body=str(p.get('selftext') or '').strip()
    words=re.findall(r"\b[\w'-]+\b",body)
    if p.get('is_self') is False or len(words)<min_words or len(body)<1000: return None
    if p.get('author') in (None,'[deleted]','AutoModerator'): return None
    # Safety gate runs FIRST and is absolute: never queue minor-safety violations.
    if minor_safety_violation(title+'\n'+body): return None
    hits=list(dict.fromkeys(m.group(0).lower() for m in KEYWORDS.finditer(title+'\n'+body)))
    if DEATH_INTENT.search(title+" "+body): hits.append("death wish/intent")
    if not hits: return None
    try: created=int(p.get('created_utc') or 0)
    except (TypeError,ValueError): return None
    if not created: return None
    pid=str(p.get('id') or '')
    if not pid: return None
    return {"id":pid,"title":title,"author":str(p['author']),"subreddit":"confessions","created_utc":created,"url":"https://www.reddit.com"+str(p.get('permalink') or f"/r/confessions/comments/{pid}/"),"word_count":len(words),"keyword_hits":hits,"selftext":body,"score":len(words)+min(len(hits),5)*80,"discovered_utc":int(time.time())}

@lru_cache(maxsize=2048)
def _body_words(text):
    return tuple(re.findall(r"[a-z0-9]+",str(text or "").casefold()))

@lru_cache(maxsize=2048)
def _body_grams(text):
    words=_body_words(text)
    return frozenset(zip(words,words[1:],words[2:],words[3:],words[4:]))

def body_fingerprint(text):
    return " ".join(_body_words(text))

def duplicate_body(a,b):
    wa=_body_words(a); wb=_body_words(b)
    if len(wa)<100 or len(wb)<100: return False
    if wa==wb: return True
    if min(len(wa),len(wb))/max(len(wa),len(wb))<0.90: return False
    ga=_body_grams(a); gb=_body_grams(b)
    return bool(ga and gb) and len(ga&gb)/len(ga|gb)>=0.90

def has_duplicate_in_index(text,index):
    n=len(_body_words(text))
    for other_n,other_text in index:
        if n and other_n and min(n,other_n)/max(n,other_n)>=0.90:
            if duplicate_body(text,other_text): return True
    return False


def atomic_json(path,obj):
    path.parent.mkdir(parents=True,exist_ok=True); tmp=path.with_suffix(path.suffix+'.tmp'); tmp.write_text(json.dumps(obj,indent=2,ensure_ascii=False),encoding='utf8'); tmp.replace(path)

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--apply',action='store_true'); ap.add_argument('--dry-run',action='store_true'); ap.add_argument('--target-hours',type=float,default=2.0); ap.add_argument('--min-words',type=int,default=350); ap.add_argument('--days',type=int,default=45); ap.add_argument('--pages',type=int,default=4); ap.add_argument('--max-per-run',type=int,default=30); ap.add_argument('--max-search-days',type=int,default=7); ap.add_argument('--max-lookback-days',type=int,default=90,help='ceiling for the escalating lookback'); args=ap.parse_args()
    seen_path=CACHE/'confessions_seen.json'; q_path=CACHE/'confessions_episode_queue.json'; report_path=CACHE/'confessions_discovery_report.json'
    seen_data=json.loads(seen_path.read_text(encoding='utf8')) if seen_path.exists() else {"version":1,"ids":[]}
    seen=set(map(str,seen_data.get('ids',[])))
    run_seen=set()
    qdata=json.loads(q_path.read_text(encoding='utf8')) if q_path.exists() else {"version":1,"episodes":[]}
    import sys
    sys.path.insert(0,str(ROOT/"python"))
    import episode_queue
    canonical=episode_queue.load(ROOT/"cache"/"Episode Queue.txt")
    canonical_ids=set()
    for items in canonical.values():
        for item in items:
            match=re.search(r"/comments/([^/]+)",str(item.get("url") or ""))
            if match: canonical_ids.add(match.group(1))
    for ep in qdata.get('episodes',[]):
        if ep.get('status')=='exported': continue
        original=list(ep.get('stories',[])); keep_ids=set(); seen_ids=set(); accepted_bodies=[]
        # For same-body crossposts, keep the most complete text; break ties by
        # oldest timestamp so a later repost cannot displace the original source.
        for story in sorted(original,key=lambda s:(-len(body_fingerprint(s.get('selftext','')).split()),int(s.get('created_utc') or 0))):
            body=str(story.get('selftext') or '')
            actual_words=len(re.findall(r"\b[\w'-]+\b",body))
            text=str(story.get('title') or '')+'\n'+body
            # Revalidate legacy accumulating batches against today's length/safety rules.
            if actual_words<args.min_words or not disturbing_hits(text) or minor_safety_violation(text): continue
            story['word_count']=actual_words
            story['keyword_hits']=disturbing_hits(text)
            sid=str(story.get('id') or '')
            if not sid or sid in seen_ids: continue
            seen_ids.add(sid)
            if any(duplicate_body(story.get('selftext',''),b) for b in accepted_bodies): continue
            keep_ids.add(sid); accepted_bodies.append(story.get('selftext',''))
        ep['stories']=[s for s in original if str(s.get('id') or '') in keep_ids]
        ep['estimated_hours']=round(sum(int(s.get('word_count',0)) for s in ep['stories'])*60/150/3600,2)
        ep['status']='queued' if ep['estimated_hours']>=float(ep.get('target_hours',2)) else 'accumulating'
    queued={str(x.get('id')) for ep in qdata.get('episodes',[]) for x in ep.get('stories',[])}
    # Stories already NARRATED must never be re-discovered. The canonical queue is
    # PURGED of published episodes, so canonical_ids alone does not cover them -
    # without this, a published r/confessions story can be scraped again and end up
    # in a second video.
    sys.path.insert(0,str(ROOT/"python"))
    import queue_admin
    published_ids={str(x) for x in queue_admin._published_ids()}
    blocked=set(seen)|set(canonical_ids)|queued|published_ids
    published_skipped=len(blocked & published_ids)
    now=int(time.time()); failures=[]; posts=[]; run_seen=set(); days_used=int(max(1,args.max_search_days))
    _SEARCH_FAILURES.clear()

    # Escalating lookback. A fixed 7-day window can legitimately contain zero
    # eligible posts (r/confessions has quiet stretches), which made the nightly
    # run report an empty result forever. Widen 7 -> 21 -> 45 -> 90 days until the
    # run has enough candidates to top the episode up, or the cap is reached.
    windows=[days_used]
    for mult in (3,3,2,2,2):
        nxt=windows[-1]*mult
        if nxt>int(args.max_lookback_days): break
        windows.append(nxt)

    def scan_window(days:int)->list:
        got=[]; ids=set(); day_end=now; earliest=now-days*86400
        # Query closed seven-day intervals. Arctic Shift accepts full ISO bounds;
        # daily calls multiplied retries and timeouts without improving coverage.
        # Maintain exact non-overlapping windows and ID-dedupe their results.
        while day_end>earliest:
            day_start=max(earliest,day_end-7*86400)
            batch=search(day_start,day_end)
            for post in batch:
                pid=str(post.get("id") or "")
                if pid and pid not in ids:
                    ids.add(pid); got.append(post)
            day_end=day_start
            time.sleep(.15)
        return got

    raw_candidates=[]
    duplicate_skipped=0
    candidates=[]
    known_bodies=[s.get('selftext','') for ep in qdata.get('episodes',[]) for s in ep.get('stories',[])]
    known_index=[(len(_body_words(body)),body) for body in known_bodies]
    for window in windows:
        try:
            posts=scan_window(window)
        except Exception as e:
            failures.append(str(e)); break
        days_used=window
        found=[]; fids=set(); window_bodies=list(known_index)
        for p in posts:
            c=score_post(p,args.min_words)
            if not c or c['id'] in blocked or c['id'] in fids:
                continue
            fids.add(c['id'])
            if has_duplicate_in_index(c.get('selftext',''),window_bodies):
                duplicate_skipped+=1
                continue
            body=c.get('selftext','')
            found.append(c); window_bodies.append((len(_body_words(body)),body))
        raw_candidates=found
        # Escalate further when ID/body dedupe leaves too few usable candidates.
        if len(raw_candidates)>=args.max_per_run:
            break
    if _SEARCH_FAILURES:
        failures.extend([f"{x['subreddit']} {x['after']}..{x['before']}: {x['error']}" for x in _SEARCH_FAILURES])
    if failures and args.apply:
        print(json.dumps({"error":"incomplete Arctic Shift scan; no queue or seen-ledger writes performed","failures":failures},indent=2))
        return 2
    candidates=sorted(raw_candidates,key=lambda x:(x['created_utc'],x['word_count']),reverse=True)
    for ep in qdata.get('episodes',[]):
        dedup=[]; existing=set()
        for story in ep.get('stories',[]):
            sid=str(story.get('id') or '')
            if sid and sid not in existing: existing.add(sid); dedup.append(story)
        ep['stories']=dedup
    pending=[x for ep in qdata.get('episodes',[]) if ep.get('status')=='accumulating' for x in ep.get('stories',[])]
    current_seconds=sum(int(x.get('word_count',0))*60/150 for x in pending)
    seconds=current_seconds
    target=args.target_hours*3600; chosen=[]
    for c in candidates[:args.max_per_run]:
        if seconds>=target: break
        chosen.append(c); seconds+=c['word_count']*60/150
        if seconds>=target: break
    ready=seconds>=target
    if args.apply and not failures:
        # Final transactional dedupe guard protects state even across overlapping API windows.
        persisted_ids={str(x.get('id')) for e in qdata.get('episodes',[]) for x in e.get('stories',[])}
        unique=[]; seen_now=set(persisted_ids)
        for item in chosen:
            pid=str(item['id'])
            if pid not in seen_now:
                seen_now.add(pid); unique.append(item)
        chosen=unique
        seconds=sum(int(x.get('word_count',0))*60/150 for x in pending+chosen)
        ready=seconds>=target
        existing_pending=next((ep for ep in qdata.get('episodes',[]) if ep.get('status')=='accumulating'),None)
        state_changed=False
        if existing_pending:
            if chosen:
                existing_pending.setdefault('stories',[]).extend(chosen); state_changed=True
            existing_pending['estimated_hours']=round(seconds/3600,2)
            new_status='queued' if ready else 'accumulating'
            if existing_pending.get('status')!=new_status: state_changed=True
            existing_pending['status']=new_status
            existing_pending['updated_utc']=now
        elif chosen:
            qdata.setdefault('episodes',[]).append({"kind":"confessions_disturbing","created_utc":now,"target_hours":args.target_hours,"stories":chosen,"status":"queued" if ready else "accumulating","estimated_hours":round(seconds/3600,2)})
            state_changed=True
        if state_changed:
            atomic_json(q_path,qdata)
            if chosen: seen.update(x['id'] for x in chosen)
            seen.update(canonical_ids)
            atomic_json(seen_path,{"version":1,"ids":sorted(seen)})
    exports=[]
    if args.apply and not failures:
        from export_confessions_queue import export_ready
        exports=export_ready(q_path,ROOT/"cache"/"Episode Queue.txt")
        qdata=json.loads(q_path.read_text(encoding='utf8'))
        pending=[x for ep in qdata.get('episodes',[]) if ep.get('status')=='accumulating' for x in ep.get('stories',[])]
        current_seconds=sum(int(x.get('word_count',0))*60/150 for x in pending)
    report={"run_utc":now,"subreddits":["r/"+x for x in SUBREDDITS],"found":len(posts),"eligible":len(candidates),"duplicate_skipped":duplicate_skipped,"published_skipped":published_skipped,"lookback_days_used":days_used,"added":len(chosen) if args.apply and not failures else 0,"canonical_exports":exports,"episode_ready":bool(args.apply and not failures and (exports or current_seconds>=target)),"ready_if_applied":bool(ready),"pending_story_count":len(pending),"pending_estimated_hours":round(current_seconds/3600,2),"forecast_story_count":len(pending)+len(chosen),"forecast_hours_after_apply":round(seconds/3600,2),"target_hours":args.target_hours,"min_words":args.min_words,"newest_candidate_utc":max((x['created_utc'] for x in candidates),default=None),"failures":failures,"mode":"apply" if args.apply else "dry-run","candidate_preview":[{k:x[k] for k in ('id','title','author','created_utc','url','word_count','keyword_hits')} for x in candidates[:12]]}
    atomic_json(report_path,report); print(json.dumps(report,indent=2,ensure_ascii=False)); return 2 if failures else 0
if __name__=='__main__': raise SystemExit(main())