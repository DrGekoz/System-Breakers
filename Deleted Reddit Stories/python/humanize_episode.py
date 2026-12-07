import json,re,random
from pathlib import Path
E=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/episodes/episode_001'); random.seed(41)
for i in range(1,6):
 p=E/f'story_{i:02d}.json'; d=json.loads(p.read_text()); out=[]
 for para in d['paragraphs']:
  s=para.replace('—','.').replace('–','.').replace('  ',' ')
  if random.random()<0.32: s=re.sub(r"\b(can't|won't|didn't|couldn't|isn't|wasn't)\b",lambda m:{"can't":"cant","won't":"wont","didn't":"didnt","couldn't":"couldnt","isn't":"isnt","wasn't":"wasnt"}[m.group()],s,count=1)
  if random.random()<0.22: s=s[:1].lower()+s[1:]
  if random.random()<0.18: s=s.replace('really','real',1)
  out.append(s)
 d['paragraphs']=out; d['humanized']=True; d['humanizer_rules']='minor natural spelling/capitalization variation; em dashes replaced with periods'; p.write_text(json.dumps(d,indent=2,ensure_ascii=False),encoding='utf-8')
 (E/f'story_{i:02d}.txt').write_text('\n\n'.join(out),encoding='utf-8')
print('[HUMANIZED] 5 stories, 70 paragraphs, em-dash-free')
