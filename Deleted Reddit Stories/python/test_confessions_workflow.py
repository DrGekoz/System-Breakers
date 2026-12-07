"""Tests for disturbing confessions discovery and comment thread selection."""
import importlib.util
import re,sys,json,tempfile
from pathlib import Path

ROOT=Path(r"F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/python")

def test_warm_voice_map():
    m=load("tts_client","tts_client.py")
    assert m.register_for("intro")=="warm_friendly"
    assert m.register_for("story_01")=="dramatic"
    # Authoritative contract (see test_tts_delivery_contract.test_selected_segment_profiles):
    # Joe's listening-test profiles - connective/reflective segments use the comments
    # register with ONE chuckle cue at cfg 3.0. The old "(excited)" expectation was a
    # leftover from before those profiles were selected.
    assert m._resolve_delivery("warm_friendly")==("comments","(chuckles)",3.0)
    assert m._resolve_delivery("dramatic")==("story",None,3.5)
def load(name,file):
    spec=importlib.util.spec_from_file_location(name,ROOT/file); mod=importlib.util.module_from_spec(spec); sys.modules[name]=mod; spec.loader.exec_module(mod); return mod

def test_discovery_long_keyword_and_reject_short():
    m=load('discover_confessions','discover_confessions.py')
    long={"id":"one","title":"I did something disturbing","author":"writer","selftext":"I need to confess. "+("This was awful. "*450),"created_utc":1790000000,"permalink":"/r/confessions/comments/one/x/","is_self":True}
    short={**long,"id":"two","selftext":"I killed the vibe."}
    assert m.score_post(long) and not m.score_post(short)

def test_thread_retains_parent_reply_sequence():
    m=load('comment_thread_selector','comment_thread_selector.py')
    rows=[]
    for n in range(5):
        rows.append({"id":f"c{n}","parent_id":"t3_post" if n==0 else f"t1_c{n-1}","author":f"u{n}","body":f"comment {n}","depth":0 if n==0 else n,"created_utc":n+1,"score":5})
    threads=m.select_threads(rows,min_replies=3)
    assert len(threads)==1 and [c['id'] for c in threads[0]['comments']]==[f'c{n}' for n in range(5)]

def test_arctic_shift_wrapped_comments_and_op_reply_priority():
    m=load('master_pipeline','master_episode_pipeline.py')
    def comment(cid,author,body,parent,score,replies=None):
        return {"id":cid,"author":author,"body":body,"parent_id":parent,"score":score,
                "created_utc":score+100,"replies":{"kind":"Listing","data":{"children":replies or []}}}
    op_reply={"kind":"t1","data":comment('op1','OriginalOP','I saw your comment and wanted to clarify what happened.','t1_root',2)}
    wrapped_root={"data":{"kind":"t1","data":comment('root','Commenter','Here is my thoughtful response to the original story.','t3_post',1,[op_reply])}}
    high3={"kind":"t1","data":comment('high3','UserC','I agree with this and can add more context.','t1_high2',80)}
    high2={"kind":"t1","data":comment('high2','UserB','That is a useful perspective on this situation.','t1_high1',90,[high3])}
    high_root={"kind":"t1","data":comment('high1','UserA','This popular comment has no original poster reply.','t3_post',100,[high2])}
    raw=[{"data":{"children":[{"data":{"id":"post","author":"OriginalOP","selftext":"story"}}]}},
         {"data":{"children":[wrapped_root,high_root]}}]
    scratch=Path(r"C:/Users/josep/AppData/Local/hermes/cache/scratch")
    with tempfile.TemporaryDirectory(prefix="drs-op-reply-",dir=scratch) as td:
        ep=Path(td)/'episode'; ep.mkdir()
        raw_path=ep/'source_01.json'; raw_path.write_text(json.dumps(raw),encoding='utf-8')
        m.fix_comment_for_tts=lambda author,body:(author,body)
        m.generate_narrator_thought=lambda *args:''
        transcript=ep/'comments.txt'
        threads=m._write_thread_comment_transcript(raw_path,transcript,ep/'comments_raw')
        assert threads[0]['root_id']=='root' and threads[0]['op_reply_count']==1
        assert [c['id'] for c in threads[0]['comments']]==['root','op1']
        text=transcript.read_text(encoding='utf-8')
        assert text.index('Here is my thoughtful response') < text.index('And the OP replies:') < text.index('I saw your comment')

def test_author_and_part_routing():
    m=load('packaging','make_episode_packaging.py')
    assert m._part_number('A confession, part 2')==2
    assert m._part_number('A confession') is None
    old=m.lmstudio
    m.local_llm=lambda prompt,**kw:("Next up, another great story from the same author as the previous story, u/same." if "SAME AUTHOR" in prompt else "Next up, we have part 2, so let's find out what happens next.")
    try:
        transitions=m.build_transitions([{'author':'same','title':'Story'},{'author':'same','title':'Another'}],['a','b'])
        parts=m.build_transitions([{'author':'same','title':'Part 1'},{'author':'same','title':'Part 2'}],['a','b'])
    finally: m.local_llm=old
    assert "same author" in transitions[0].casefold() and "u/same" in transitions[0]
    assert "part 2" in parts[0].casefold() and "next" in parts[0].casefold()

def test_confession_duplicate_and_safety_gates():
    m=load('discover_confessions','discover_confessions.py')
    body=('I met the same person at the station and wrote down every detail. ' * 30)
    assert m.duplicate_body(body,body.replace('  ',' '))
    assert m.minor_safety_violation('We are 14. He sells his nudes for money.')
    assert not m.minor_safety_violation('I was 15 when an adult abused me.')
    daily=load('daily_story_delivery','daily_story_delivery.py')
    assert daily.duplicate_body(body,body)
    assert not daily.duplicate_body(body,'A completely unrelated story has no overlap. '*30)

def test_episode_kind_routing():
    # Derive the episode numbers from the LIVE queue - hard-coding old numbers
    # (EP25/EP31) broke the moment the queue was repacked from EP26 onward.
    q=load('episode_queue','episode_queue.py')
    eps=sorted(q.load())
    stories=[e for e in eps if q.episode_type(e)=='reddit_stories_submitted']
    confs=[e for e in eps if q.episode_type(e)=='confessions_scraped']
    assert stories and confs, 'queue must carry both episode kinds'
    s_ep,c_ep=stories[0],confs[0]
    r=load('run_queue','run_queue.py')
    cmd=r.run_episode_cmd(c_ep,['package'])
    assert '--confession' in cmd and cmd.count('--url')==len(q.load()[c_ep])
    assert '--confession' not in r.run_episode_cmd(s_ep,['package'])
    # Themed episode types: every story episode carries a theme, confessions none.
    assert all(q.episode_theme(e) for e in stories), 'story episodes must be themed'
    assert not any(q.episode_theme(e) for e in confs), 'confessions episodes are unthemed'
    # Consecutive STORY episodes differ by THEME (creepypasta vs released_files are
    # different kinds), so compare kinds, not the canonical two-value type.
    kinds=[(q.episode_theme(e) or q.episode_type(e)) for e in eps]
    qa=load('queue_admin','queue_admin.py')
    assert qa.alternation_ok(kinds), kinds
    assert len(set(kinds))>=3, set(kinds)

def test_multipart_ordering():
    m=load('queue_order','queue_order.py')
    parts=[{'author':'a','title':'The Family (part 5 finale)'},{'author':'a','title':'The Family (part 4)'},{'author':'a','title':'The Family (Part 1)'},{'author':'a','title':'The Family (part 3)'},{'author':'a','title':'The Family (part 2)'}]
    ordered=m.order_episode_parts(parts)
    assert [m.part_number(x['title']) for x in ordered]==[1,2,3,4,5]

def test_thread_runtime_alignment():
    m=load('master_pipeline','master_episode_pipeline.py')
    cards=load('comment_cards','generate_reddit_comment_cards.py')
    scratch=Path(r"C:/Users/josep/AppData/Local/hermes/cache/scratch")
    with tempfile.TemporaryDirectory(prefix="drs-thread-test-",dir=scratch) as td:
        ep=Path(td)/'episode'; raw_dir=ep/'reddit_raw'; raw_dir.mkdir(parents=True)
        root={'kind':'t1','data':{'id':'c0','author':'user0','body':'Comment 0 explains a painful detail and replies thoughtfully.','score':20,'created_utc':100,'parent_id':'t3_post','replies':{'data':{'children':[]}}}}
        cur=root
        for i in range(1,6):
            child={'kind':'t1','data':{'id':f'c{i}','author':f'user{i%3}','body':f'Comment {i} explains a painful detail and replies thoughtfully.','score':20-i,'created_utc':100+i,'parent_id':f't1_c{i-1}','replies':{'data':{'children':[]}}}}
            cur['data']['replies']['data']['children']=[child]; cur=child
        raw=[{'data':{'children':[{'data':{'id':'post','title':'fixture','selftext':'story text','author':'op','subreddit':'confessions'}}]}},{'data':{'children':[root]}}]
        raw_path=raw_dir/'source_01.json'; raw_path.write_text(json.dumps(raw),encoding='utf-8')
        m.fix_comment_for_tts=lambda author,body:(author,body)
        m.local_llm=lambda prompt,**kw:'That response deserves careful attention, and the full context matters here today.'
        m.generate_narrator_thought=lambda body,cid:"That response deserves careful attention, and the full context matters here today."

        transcript=ep/'story_01_comments_transcript.txt'; thread_dir=ep/'comments_raw'/'story_01'
        threads=m._write_thread_comment_transcript(raw_path,transcript,thread_dir)
        assert len(threads)==1 and len(threads[0]['comments'])==6
        assert len(cards._thread_card_set(ep,1,threads))==6
        blocks=[b.strip() for b in re.split(r'(?:\r?\n){2,}',transcript.read_text()) if b.strip()]
        assert len(blocks)==8 and blocks[0]=="And now let's read some of the top comments."
        assert all("Thread " not in b for b in blocks)
        assert all('That response deserves care' not in b for b in blocks[1:-1])
        assert 'That response deserves care' in blocks[-1]

        aligned=[]; cursor=0.0
        for block in blocks:
            for word in re.findall(r"[A-Za-z0-9]+(?:'[A-Za-z0-9]+)?",block):
                aligned.append({'word':word,'start':cursor,'end':cursor+0.1}); cursor+=0.11
        align=ep/'alignment.json'; align.write_text(json.dumps({'words':aligned}),encoding='utf-8')
        m.probe=lambda _: {'format':{'duration':cursor+1}}
        spans=m._comment_timing_from_alignment(ep,'story_01_comments',transcript,ep/'fixture.wav',align,6)
        assert len(spans)==6 and len(json.loads((thread_dir/'comments_audio_map.json').read_text()))==7

def test_confession_queue_export_has_unique_long_posts():
    # Derive the confessions episode from the LIVE queue; EP31's contents change
    # every repack, so a hard-coded id+count is a stale fixture, not a contract.
    q=load('episode_queue','episode_queue.py')
    allq=q.load()
    confs=[e for e in sorted(allq) if q.episode_type(e)=='confessions_scraped']
    assert confs, 'queue must contain a confessions episode'
    episode=allq[confs[0]]
    ids=[re.search(r'/comments/([^/]+)',x['url']).group(1) for x in episode]
    assert len(ids)==len(set(ids)), 'confessions episode must have unique post ids'
    assert len(ids)>=10, len(ids)
    assert sum(x['words'] for x in episode)>=15000

def test_packaging_contract():
    m=load('packaging_contract','make_episode_packaging.py')
    def fake(prompt,**kwargs):
        if 'in this exact order' in prompt:
            dur=prompt.split('Mention about ',1)[1].split(' of ',1)[0]
            # The prompt reads: Include this exact exclamation, written verbatim
            # word-for-word: "..." - extract robustly, not by a stale marker.
            ex=re.search(r'exact exclamation[^"]*"([^"]+)"',prompt).group(1).rstrip('.')
            # The cue instruction now reads: "Weave these four words NATURALLY ... in
            # this exact order: a, b, c, and just downright d. Each word ..."
            cue_text=re.search(r'in this exact order:\s*(.+?)\.\s*Each word',prompt).group(1)
            a,b,c,d=cue_text.replace(', and just downright ',', ').split(', ')
            return f"{m.INTRO_GREETING} Tonight we have {dur} of disturbing Reddit confessions. {ex.title()} do we have some posts. These are {a}, {b}, {c}, and just downright {d}. Thank you. If you have headphones handy, please put them on for the full audio experience. Like, comment what you thought, and subscribe. Our community has been wonderful, and the story submissions mean a lot. Lock your doors and pour something warm."
        if 'SAME AUTHOR' in prompt: return "Next up, another story from the same author as before, u/same."
        if 'into part 2' in prompt: return "Next up, part 2, so let's find out what happens next."
        return "Thank you. Please like the video, comment what you thought, and subscribe for more. Shoutout to u/alice and u/alice."
    m.local_llm=fake
    intro=m.build_intro([],"linked-real",7200,True,current_subscriber_count=12345)
    assert "disturbing Reddit confessions" in intro and len(m.build_intro.last_cues['keywords'])==4
    tr=m.build_transitions([{'author':'same','title':'One'},{'author':'same','title':'Two'}],['one','two'])
    pt=m.build_transitions([{'author':'same','title':'Part 1'},{'author':'same','title':'Part 2'}],['one','two'])
    assert "same author" in tr[0].casefold() and tr[0].count('u/same')==1
    assert "part 2" in pt[0].casefold() and "next" in pt[0].casefold()
    regular=m.build_outro([{'author':'alice'},{'author':'alice'},{'author':'bob'}])
    confession=m.build_outro([{'author':'alice'},{'author':'alice'}],confession=True)
    assert regular.count('u/alice')==1 and regular.count('u/bob')==1 and 'upvoting' in regular.casefold()
    assert confession.count('u/alice')==1 and 'follow' not in confession.casefold() and len(confession.split())>=70

def _human_word_count(text):
    return len(re.findall(r"\\b[\\w'-]+\\b",str(text or "")))


if __name__=="__main__":
    test_discovery_long_keyword_and_reject_short()
    test_thread_retains_parent_reply_sequence()
    test_arctic_shift_wrapped_comments_and_op_reply_priority()
    test_author_and_part_routing()
    test_warm_voice_map()
    test_confession_duplicate_and_safety_gates()
    test_episode_kind_routing()
    test_multipart_ordering()
    test_thread_runtime_alignment()
    test_confession_queue_export_has_unique_long_posts()
    test_packaging_contract()
    print("11 DRS workflow checks passed; live LLM/TTS was mocked")
