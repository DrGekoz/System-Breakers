import json
from pathlib import Path
EP=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/episodes/episode_005')
m=json.loads((EP/'tts_manifest.json').read_text(encoding='utf8'))
stories={n:json.loads((EP/f'story_{n:02d}.json').read_text(encoding='utf8'))['paragraphs'] for n in (1,2,3)}
for x in m['parts']:
 if x['kind']!='story': continue
 n=int(x['story']); t=x['text'].strip()
 x['paragraph_index']=next((i for i,p in enumerate(stories[n]) if t[:40] in p or p[:40] in t),0)
(EP/'tts_manifest.json').write_text(json.dumps(m,indent=2,ensure_ascii=False),encoding='utf8')
p=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/python/generate_reddit_cards.py')
s=p.read_text(encoding='utf8').replace("def pno(x): return int(x['text_path'].split('_p')[1].split('_')[0])","def pno(x): return int(x.get('paragraph_index',0))+1")
p.write_text(s,encoding='utf8')
print('manifest paragraph indexes added')
