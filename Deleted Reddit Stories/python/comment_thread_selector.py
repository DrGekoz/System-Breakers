"""Select a high-quality conversational Reddit comment tree."""
from __future__ import annotations

def select_threads(rows, max_threads=3, min_replies=4, max_depth=5, op_author=None):
    """Return parent-linked discussion threads, preferring conversations with OP replies."""
    by_id={}; children={}; op_key=str(op_author or '').casefold()
    for row in rows or []:
        d=row.get('data',row)
        cid=str(d.get('id') or '')
        body=str(d.get('body') or '').strip(); author=str(d.get('author') or '')
        if not cid or not body or body.casefold() in {'[deleted]','[removed]'} or author.casefold() in {'automoderator','[deleted]','deleted'}: continue
        parent=str(d.get('parent_id') or '')
        node={'id':cid,'parent_id':parent,'author':author,'body':body,'score':int(d.get('score') or 0),'created_utc':float(d.get('created_utc') or 0),'depth':int(d.get('depth') or 0),'is_op':bool(op_key and author.casefold()==op_key)}
        by_id[cid]=node; children.setdefault(parent,[]).append(cid)
    for ids in children.values(): ids.sort(key=lambda i:(by_id[i]['created_utc'],i))
    roots=[n for n in by_id.values() if n['parent_id'].startswith('t3_') or not n['parent_id']]
    candidates=[]
    for root in roots:
        flow=[]; stack=[(root,0)]; visited=set()
        while stack:
            node,depth=stack.pop()
            if node['id'] in visited or depth>max_depth: continue
            visited.add(node['id']); flow.append({**node,'thread_depth':depth})
            kids=children.get('t1_'+node['id'],[])
            for cid in reversed(kids): stack.append((by_id[cid],depth+1))
        replies=max(0,len(flow)-1)
        diversity=len({n['author'].casefold() for n in flow if n['author']})
        # A long monologue is not a conversation; require at least two participants.
        if replies<min_replies or diversity<2: continue
        op_reply_count=sum(1 for n in flow if n['thread_depth']>0 and n.get('is_op'))
        text=' '.join(n['body'] for n in flow)
        score=sum(n['score'] for n in flow)+replies*20+diversity*10+min(len(text)//100,50)
        candidates.append({'root_id':root['id'],'reply_count':replies,
                           'op_reply_count':op_reply_count,'score':score,'comments':flow})
    candidates.sort(key=lambda t:(t['op_reply_count'],t['score'],t['reply_count']),reverse=True)
    return candidates[:max_threads]

def render_thread(thread, narrator_reflections=None):
    reflections=narrator_reflections or {}; out=[]
    for c in thread['comments']:
        out.append({'kind':'comment','author':c['author'],'body':c['body'],'source_comment_id':c['id'],'depth':c['thread_depth']})
        thought=str(reflections.get(c['id']) or '').strip()
        if thought: out.append({'kind':'narrator_thought','text':thought,'after_comment_id':c['id']})
    return out
