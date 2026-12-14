import json,re
from pathlib import Path
ROOT=Path(r'F:/aaaaaVIBECODING/System Breakers/Crayon Lore/episodes')
REG=ROOT/'python'/'global_voice_assignments.json'
def key(s): return re.sub(r'\s+',' ',s.lower().replace('_',' ').strip())
def canon(k): return {'big-tony':'Big Tony Mozarella','big tony':'Big Tony Mozarella','tonio':'Tonio','duck-pope':'Duck Pope','duck pope':'Duck Pope','broccolini-biceps':'Broccolini Biceps','broccolini biceps':'Broccolini Biceps','bro-tech':'Bro-Tech','bro tech':'Bro-Tech','skibidi-sarah':'Skibidi Sarah','skibidi sarah':'Skibidi Sarah','frog-overlord':'Frog Overlord','matteo':'Don Matteo','rat-king':'Rat King','malachi':'Malachi','sarah':'Skibidi Sarah'}.get(k,k.title())
def main():
 reg=json.loads(REG.read_text()); assignments=reg['assignments']; used={}
 for name,a in assignments.items():
  p=a.get('path','')
  if a.get('reserved'): continue
  if a.get('status')=='verified' or (p and Path(p).is_file()): used[p]=name
 all_missing=set()
 for n in range(3,18):
  missing=set(); ep=ROOT/f'ep{n:03d}'; m=json.loads((ep/'python'/'narration_plan.json').read_text()); decisions={}
  for u in m['units']:
   tags=[]
   for raw in u.get('voice_tags',[]):
    k=key(raw)
    if k in ('narrator','narration'): continue
    name=canon(k); a=assignments.get(name)
    if not a or not a.get('path') or not Path(a.get('path','')).is_file(): missing.add(name); continue
    path=a['path']; owner=used.get(path)
    if owner and owner!=name and name not in ('Skibidi Sarah',): raise SystemExit(f'VOICE COLLISION: {path} assigned to {owner} and {name}')
    used[path]=name; tags.append({'tag':raw,'character':name,'voice':path,'kind':a.get('type','clone')})
   decisions[str(u['index'])]={'narrator_voice':assignments['Narrator']['path'],'dialogue':tags}
  all_missing.update(missing); out={'episode':n,'assignments':decisions,'unresolved':sorted(missing),'registry':str(REG),'status':'blocked_missing_unique_clones' if missing else 'voice_plan_ready_for_tts'}
  (ep/'python'/'voice_plan.json').write_text(json.dumps(out,indent=2,ensure_ascii=False)); print(f'[OK] EP{n:03d}: missing_unique_clones={len(missing)}')
 print('MISSING UNIQUE CLONES:',', '.join(sorted(all_missing)) or 'none'); raise SystemExit(2 if all_missing else 0)
if __name__=='__main__': main()
