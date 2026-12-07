"""Generate Reddit-native comment cards for Deleted Reddit Stories.
Cards are bottom-centered overlays intended to sit over the Synctoon comment
segment. One card is generated per selected comment and can be swapped at the
comment TTS boundary.
"""
import argparse,json,re,time,urllib.request
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont
ROOT=Path(__file__).resolve().parents[1]; CACHE=ROOT/'cache'/'reddit_subreddit_icons'; AVATAR_CACHE=ROOT/'cache'/'reddit_comment_avatars'
ICON_CACHE=ROOT/'cache'/'reddit_comment_card_bottom_bar_icons'
W,H=2560,1440; FONT='C:/Windows/Fonts/arial.ttf'; BOLD='C:/Windows/Fonts/arialbd.ttf'
def wrap(d,t,f,maxw):
 out=[]; line=''
 for w in re.sub(r'\s+',' ',t).split():
  c=(line+' '+w).strip()
  if line and d.textbbox((0,0),c,font=f)[2]>maxw: out.append(line); line=w
  else: line=c
 if line: out.append(line)
 return out
def clean_comment(t):
    # PIL/Arial cannot render Reddit emoji reliably. Remove emoji codepoints
    # rather than producing tofu boxes or corrupting the spoken comment.
    return re.sub(r'[\U0001F000-\U0001FAFF\U00002600-\U000027BF\U0001F1E6-\U0001F1FF]', '', t or '').strip()
def age(ts):
 h=max(1,int((time.time()-float(ts))/3600)); return f'{h}h ago' if h<24 else f'{h//24}d ago'
def icon(d,x,y,kind,color):
 # Tabler Icons geometry, using the same established 28px visual size.
 s=1.4
 def q(v): return int(round(v*s))
 w=q(2)
 if kind=='up':
  d.line([(x+q(12),y+q(19)),(x+q(12),y+q(5)),(x+q(7),y+q(10))],fill=color,width=w); d.line([(x+q(12),y+q(5)),(x+q(17),y+q(10))],fill=color,width=w)
 elif kind=='down':
  d.line([(x+q(12),y+q(5)),(x+q(12),y+q(19)),(x+q(7),y+q(14))],fill=color,width=w); d.line([(x+q(12),y+q(19)),(x+q(17),y+q(14))],fill=color,width=w)
 elif kind=='chat':
  pts=[(3,20),(4,16),(4,12),(5,8),(8,6),(12,5),(16,6),(19,9),(19,13),(17,16),(13,18),(9,18),(7,17),(3,20)]
  d.line([(x+q(a),y+q(b)) for a,b in pts],fill=color,width=w,joint='curve')
 elif kind=='trophy':
  # Tabler trophy outline: cup, handles, stem, and base.
  d.line([(x+q(6),y+q(5)),(x+q(6),y+q(9)),(x+q(9),y+q(12)),(x+q(15),y+q(12)),(x+q(18),y+q(9)),(x+q(18),y+q(5)),(x+q(6),y+q(5))],fill=color,width=w,joint='curve')
  d.line([(x+q(6),y+q(6)),(x+q(3),y+q(6)),(x+q(3),y+q(9)),(x+q(6),y+q(11))],fill=color,width=w)
  d.line([(x+q(18),y+q(6)),(x+q(21),y+q(6)),(x+q(21),y+q(9)),(x+q(18),y+q(11))],fill=color,width=w)
  d.line([(x+q(12),y+q(12)),(x+q(12),y+q(17))],fill=color,width=w); d.line([(x+q(8),y+q(19)),(x+q(16),y+q(19))],fill=color,width=w)
 elif kind=='share':
  # Tabler share-3 geometry, scaled from the supplied 24px SVG.
  d.line([(x+q(13),y+q(4)),(x+q(13),y+q(8)),(x+q(8),y+q(10)),(x+q(4),y+q(15)),(x+q(3),y+q(20))],fill=color,width=w,joint='curve')
  d.line([(x+q(13),y+q(8)),(x+q(21),y+q(5))],fill=color,width=w); d.line([(x+q(13),y+q(12)),(x+q(21),y+q(5))],fill=color,width=w)
  d.line([(x+q(13),y+q(12)),(x+q(13),y+q(16)),(x+q(21),y+q(19))],fill=color,width=w)
  d.line([(x+q(13),y+q(16)),(x+q(13),y+q(20))],fill=color,width=w)
def icon_asset(im,x,y,name,size=28):
    p=ICON_CACHE/name
    if not p.exists(): return
    src=Image.open(p).convert('RGBA').resize((size,size),Image.Resampling.LANCZOS)
    alpha=src.getchannel('A'); white=Image.new('RGBA',(size,size),(255,255,255,0)); white.putalpha(alpha)
    im.paste(white,(x,y),white)
def avatar_file(c):
    url=c.get('profile_img') or c.get('avatar')
    if not isinstance(url,str) or not url.startswith('http'): return None
    AVATAR_CACHE.mkdir(parents=True,exist_ok=True)
    key=re.sub(r'[^A-Za-z0-9_.-]','_',str(c.get('author') or 'deleted'))+'.png'; p=AVATAR_CACHE/key
    try:
        if not p.exists(): urllib.request.urlretrieve(url,str(p))
        with Image.open(p) as test: test.verify()
        return p
    except Exception:
        try:p.unlink()
        except:pass
        return None
def _norm(s):
 return re.sub(r'[^a-z0-9]+',' ',re.sub(r'[\U0001F000-\U0001FAFF\U00002600-\U000027BF]','',(s or '').lower())).strip()
def _from_transcript(ep,story,candidates):
 """Recover the SPOKEN comment set from the comment transcript.

 The cards must match the already-synthesised comment narration. When the
 selection record (master_pipeline_state.json -> story_sources[].selected_comments)
 is gone - e.g. it was dropped during a re-render - picking top-scored comments
 would draw cards for comments that are never spoken.

 The transcript is the TTS-EXPANDED text ("U" -> "You", "def" -> "definitely"),
 so an exact substring match fails. Split the transcript at each "says," marker
 and, for every spoken block, take the raw comment whose tokens are CONTAINED in
 that block (highest containment, each comment used once). Spoken order wins.
 """
 import re as _re
 tp=ep/f'story_{story:02d}_comments_transcript.txt'
 if not tp.exists(): return []
 txt=tp.read_text(encoding='utf-8',errors='ignore')
 parts=_re.split(r'(?i)\bsays,', txt)
 blocks=[]
 for i in range(1,len(parts)):
  seg=parts[i]
  m=_re.search(r'(?i)\b(?:another\s+)?user called\b', seg)
  if m: seg=seg[:m.start()]
  blocks.append(_norm(seg))
 if not blocks: return []
 used=set(); out=[]
 for block in blocks:
  bt=set(block.split())
  best=None; bestscore=0.0
  for j,c in enumerate(candidates):
   if j in used: continue
   body=_norm(clean_comment(c.get('body') or ''))
   toks=body.split()
   if not toks: continue
   hit=len(set(toks)&bt)/len(set(toks))
   if len(toks)<3: hit=1.0 if hit==1.0 else 0.0
   if hit>bestscore: bestscore=hit; best=j
  if best is not None and bestscore>=0.6:
   used.add(best); out.append(candidates[best])
 return out
def _thread_card_set(ep, story, threads):
    """Return actual Reddit comment objects for a selected reply tree."""
    # The selection receipt is the same complete comment set used by the TTS
    # transcript. Prefer those records: cached Reddit responses can wrap child
    # rows as data.data, so parsing the response's top-level listing alone can
    # silently return zero cards for a non-empty selected thread.
    selected = [comment for thread in threads if isinstance(thread, dict)
                for comment in (thread.get("comments") or [])
                if isinstance(comment, dict) and str(comment.get("body") or "").strip()]
    if selected:
        return selected
    raw=json.loads((ep/"reddit_raw"/f"source_{story:02d}.json").read_text(encoding="utf-8"))
    by_id={}
    def walk(nodes):
        for row in nodes or []:
            d=row.get("data",{}) if isinstance(row,dict) else {}
            if not isinstance(d,dict): continue
            # Support both standard Reddit {data:{id,...}} and cached
            # {data:{kind:'t1',data:{id,...}}} child envelopes.
            if isinstance(d.get("data"), dict) and (d.get("kind") == "t1" or "id" not in d):
                d=d["data"]
            cid=str(d.get("id") or "")
            if cid and cid not in by_id: by_id[cid]=d
            replies=d.get("replies")
            children=replies.get("data",{}).get("children",[]) if isinstance(replies,dict) else replies if isinstance(replies,list) else []
            walk(children)
    walk(raw[1].get("data",{}).get("children",[]))
    ids=[str(c.get("id")) for t in threads for c in t.get("comments",[])]
    return [by_id[cid] for cid in ids if cid in by_id]

def render(ep,story):
 raw=json.loads((ep/'reddit_raw'/f'source_{story:02d}.json').read_text())
 post=raw[0]['data']['children'][0]['data']; rows=raw[1].get('data',{}).get('children',[])
 comments=[]
 for r in rows:
  d=r.get('data',{}); body=(d.get('body') or '').strip()
  if body and body not in ('[deleted]','[removed]') and d.get('author') not in ('[deleted]','AutoModerator'):
   comments.append(d)
 # Cards and spoken comments must use the identical selected comment set.
 rec={}
 selected_by_index={}
 selected_by_id={}
 state_path=ep/'master_pipeline_state.json'
 if state_path.exists():
  try:
   src=json.loads(state_path.read_text(encoding='utf-8')).get('story_sources',[])
   rec=src[story-1] if len(src)>=story else {}
   selected=rec.get('selected_comments',[])
   selected_by_index={int(x.get('index')):x for x in selected if x.get('index') is not None}
   selected_by_id={str(x.get('id')):x for x in selected if x.get('id')}
  except Exception: selected_by_index={}; selected_by_id={}
 if rec.get('selected_threads'):
  comments=_thread_card_set(ep,story,rec['selected_threads'])
 elif selected_by_id:
  # The state receipt contains the exact selected comment records used to build
  # the transcript. Use those records directly: top-level Reddit JSON may omit
  # nested replies or wrap children differently, which otherwise yields zero
  # cards despite a non-empty, TTS-backed selected-comment set.
  comments=list(selected_by_id.values())
 elif selected_by_index:
  comments=[selected_by_index[i] for i in selected_by_index]
 else:
  # Prefer the set that is actually SPOKEN (recovered from the transcript);
  # only fall back to top-scored when the transcript gives nothing.
  comments=_from_transcript(ep,story,comments) or sorted(comments,key=lambda x:int(x.get('score') or 0),reverse=True)[:3]
 out=ep/'cards'/f'story_{story:02d}'/'comments'; out.mkdir(parents=True,exist_ok=True)
 subreddit_icon=CACHE/f"{str(post.get('subreddit','')).lower()}.png"
 for i,c in enumerate(comments,1):
  im=Image.new('RGBA',(W,H),(0,0,0,0)); d=ImageDraw.Draw(im); top,bottom=1080,1360
  # Reddit desktop proportions scaled for the 2560px composition.
  f=ImageFont.truetype(FONT,30); bold=ImageFont.truetype(BOLD,28); meta=ImageFont.truetype(FONT,24)
  body=' '.join(clean_comment(c.get('body') or '').split())
  # Adaptive Reddit content width: short comments stay compact, long comments
  # expand only as far as readability requires.
  lines=wrap(d,body,f,1900)
  text_w=max([d.textbbox((0,0),line,font=f)[2] for line in lines] or [0])
  card_w=max(900,min(2200,max(text_w+224,560)))
  left=(W-card_w)//2; right=left+card_w
  lines=wrap(d,body,f,card_w-224)
  lh=42; card_h=max(220,min(360,152+len(lines)*lh)); y=H-card_h-55
  d.rounded_rectangle((left,y,right,y+card_h),radius=20,fill=(11,20,22,245))
  avp=avatar_file(c)
  if avp and avp.exists():
   a=Image.open(avp).convert('RGBA').resize((64,64)); mask=Image.new('L',(64,64),0); ImageDraw.Draw(mask).ellipse((0,0,63,63),fill=255); im.paste(a,(left+24,y+18),mask)
  else:
   d.ellipse((left+24,y+18,left+88,y+82),fill=(105,62,42,255)); d.text((left+46,y+30),(c.get('author') or '?')[:1].upper(),font=bold,fill='white')
  author=str(c.get('author') or '[deleted]'); d.text((left+112,y+20),author,font=bold,fill=(242,244,245,255));
  name_w=d.textbbox((0,0),author,font=bold)[2]
  d.text((left+112+name_w+12,y+23),f"· {age(c.get('created_utc',time.time()))}",font=meta,fill=(130,149,155,255))
  yy=y+96
  for line in lines: d.text((left+112,yy),line,font=f,fill=(225,228,232,255)); yy+=lh
  # Reddit-style bottom action row: up arrow, score, down arrow, reply,
  # award, share. Kept compact and aligned to the card's lower edge.
  # Bottom bar starts exactly at the comment text block's left edge.
  # Only a small 16px rhythm gap separates the final body line and actions.
  bar=y+96+len(lines)*lh+16; bx=left+112; muted=(130,149,155,255); strong=(225,228,232,255); barfont=ImageFont.truetype(BOLD,24)
  # Solid Heroicons-style vote glyphs, aligned to the same 20px icon box.
  score_text=str(int(c.get('score') or 0)); icon_size=28; vote_gap=18
  score_w=d.textbbox((0,0),score_text,font=barfont)[2]
  # Build the vote group from the measured score width. This keeps the score
  # centred in the actual gap for 1, 2, or 3+ digit scores.
  up_x=bx; score_center=up_x+icon_size+vote_gap+(score_w/2); dx=int(round(up_x+icon_size+vote_gap+score_w+vote_gap))
  icon_asset(im,up_x,bar,'arrow-big-up.png')
  d.text((score_center,bar+14),score_text,font=barfont,fill=strong,anchor='mm')
  icon_asset(im,dx,bar,'arrow-big-down.png')
  # Vote group ends here; each following action is its own padded group.
  icon_asset(im,bx+132,bar+1,'reply.png'); d.text((bx+170,bar+14),'Reply',font=barfont,fill=muted,anchor='lm')
  icon_asset(im,bx+292,bar+1,'award.png'); d.text((bx+330,bar+14),'Award',font=barfont,fill=muted,anchor='lm')
  icon_asset(im,bx+452,bar+1,'share-3.png'); d.text((bx+490,bar+14),'Share',font=barfont,fill=muted,anchor='lm')
  im.save(out/f'comment_{i:02d}.png')
 print('[COMMENT CARDS]',story,len(comments),out)
if __name__=='__main__':
 ap=argparse.ArgumentParser(); ap.add_argument('episode_dir'); ap.add_argument('--story',type=int,action='append',required=True); a=ap.parse_args(); [render(Path(a.episode_dir),s) for s in a.story]
