"""Build complete story JSON and card-ready paragraph structure from raw Reddit JSON."""
import json,re,sys,time
from pathlib import Path

MAX_SENTENCE_CHARS = 320


def _hard_split(sentence, limit=MAX_SENTENCE_CHARS):
    """Break a wall-of-text sentence at natural boundaries.

    A post written without sentence-final punctuation splits into ONE element
    here. That becomes a single multi-thousand character TTS clip and a card
    that cannot fit at any font size. Split on commas or semicolons first, then
    on word boundaries, so both the narration and the card stay usable.
    """
    if len(sentence) <= limit:
        return [sentence]
    out = []
    remaining = sentence
    while len(remaining) > limit:
        window = remaining[:limit]
        cut = max(window.rfind(", "), window.rfind("; "), window.rfind(" - "))
        if cut < limit // 2:
            cut = window.rfind(" ")
        if cut <= 0:
            cut = limit
        piece = remaining[:cut].rstrip(" ,;-")
        if piece and piece[-1] not in ".!?":
            piece += "."
        out.append(piece)
        remaining = remaining[cut:].lstrip(" ,;-")
    if remaining.strip():
        out.append(remaining.strip())
    return [p for p in out if p]


def sentences(text):
    parts = [x.strip() for x in re.split(r'(?<=[.!?])\s+(?=[A-Z0-9"\'])', text.strip()) if x.strip()]
    out = []
    for part in parts:
        out.extend(_hard_split(part))
    return out

def format_paragraphs(text):
    out=[]
    for original in re.split(r'\n\s*\n+', text.replace('\r\n','\n')):
        ss=sentences(re.sub(r'\s+',' ',original))
        for i in range(0,len(ss),3): out.append(' '.join(ss[i:i+3]))
    return [x for x in out if x]

def age_label(created, now=None):
    if now is None:
        now = time.time()
    h = max(1, int((float(now) - float(created)) / 3600))
    return f'{h}h ago' if h < 24 else f'{h//24}d ago'

def _canonical_icon(ep, post):
    """The subreddit icon path, from the canonical scraper (Arctic Shift).

    Uses cache_subreddit_icons so the filename matches what the cache actually writes
    (`_safe()` on the subreddit) and the icon is fetched rather than assumed.
    """
    if post.get('subreddit_icon_path') and Path(post['subreddit_icon_path']).exists():
        return post['subreddit_icon_path']
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import cache_subreddit_icons as _icons
    return str(_icons.fetch(str(post.get('subreddit') or ''))[0])


def build(ep):
    made=[]
    # CreepyPasta Fandom Wiki episodes carry their source in a
    # fandom_raw/source_*.json sidecar written by the ingestion
    # step (the same shape the Reddit lane uses: a list whose
    # [0]['data'] holds the story). The fandom sidecar stores
    # {title, url, story, notes} instead of a Reddit post, so
    # we branch on it here and write the SAME story_NN.json
    # shape the rest of the pipeline reads - source_url becomes
    # the individual wiki story link (so it lands in the YouTube
    # description), paragraphs become the TTS narration, and
    # `notes` (author/side notes) is carried as INTRO-PHASE
    # CONTEXT ONLY - it is never read aloud (Joe, 2026-10-15).
    for rp in sorted((ep/'fandom_raw').glob('source_*.json')):
        n=int(rp.stem.split('_')[1]); payload=json.loads(rp.read_text(encoding='utf-8'))
        rec = payload if isinstance(payload, dict) else (payload[0] if payload else {})
        story = rec.get('story') or ''
        if not story.strip():
            raise RuntimeError(f'Empty fandom story text: {rp}')
        paras = format_paragraphs(story)
        notes = rec.get('notes') or ''
        data = {
            'story': n,
            'post_id': rec.get('title',''),
            'source_url': rec.get('url',''),
            'title': rec.get('title',''),
            'author': 'CreepyPasta Wiki',
            'subreddit': 'creepypasta',
            'created_utc': rec.get('created_utc', 0),
            'age_label': rec.get('age_label','CreepyPasta'),
            'source_provenance': 'creepypasta-fandom-wiki',
            'video_type': 'creepypasta_fandom_wiki',
            'original_work': False,
            'source_char_count': len(story),
            'source_paragraph_count': len(re.split(r'\n\s*\n+', story.replace('\r\n','\n'))),
            'paragraphs': paras,
            # Intro-phase CONTEXT ONLY - the LLM may read this to
            # frame the intro; the TTS narration uses `paragraphs`
            # only, so side-notes / author-notes are NEVER spoken.
            'notes': notes,
        }
        (ep/f'story_{n:02d}.json').write_text(json.dumps(data,indent=2,ensure_ascii=False),encoding='utf-8'); made.append(data)
    for rp in sorted((ep/'reddit_raw').glob('source_*.json')):
        n=int(rp.stem.split('_')[1]); payload=json.loads(rp.read_text(encoding='utf-8')); post=payload[0]['data']['children'][0]['data']; source=post.get('selftext') or ''
        if not source.strip(): raise RuntimeError(f'Empty full selftext: {rp}')
        paras=format_paragraphs(source)
        source_meta=post.get('_meta') or {}
        original_drgekoz=bool(source_meta.get('original_work') or source_meta.get('provenance')=='original-drgekoz')
        data={'story':n,'post_id':post['id'],'source_url':'https://www.reddit.com'+post.get('permalink',''),'title':post.get('title',''),'author':post.get('author'),'subreddit':post.get('subreddit'),'created_utc':post.get('created_utc'),'age_label':'written for Split Node' if original_drgekoz else age_label(post.get('created_utc'),time.time()),'source_provenance':'original-drgekoz' if original_drgekoz else source_meta.get('provenance','reddit'),'original_work':original_drgekoz,'subreddit_icon_path':_canonical_icon(ep, post),'source_char_count':len(source),'source_paragraph_count':len(re.split(r'\n\s*\n+',source.replace('\r\n','\n'))),'paragraphs':paras}
        (ep/f'story_{n:02d}.json').write_text(json.dumps(data,indent=2,ensure_ascii=False),encoding='utf-8'); made.append(data)
    return made
if __name__=='__main__':
    ep=Path(sys.argv[1] if len(sys.argv)>1 else r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/episodes/episode_005'); print('created',len(build(ep)),'complete story json files')
