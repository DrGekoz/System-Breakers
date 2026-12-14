import json,re
from pathlib import Path
ROOT=Path(r'F:/aaaaaVIBECODING/System Breakers/Crayon Lore/episodes')
def main():
 for n in range(3,18):
  ep=ROOT/f'ep{n:03d}'; s=(ep/'source.md').read_text(encoding='utf-8',errors='replace'); rows=[]
  starts=list(re.finditer(r'```shot_(\d+)\s*\n',s,re.I))
  for i,m in enumerate(starts):
   num=int(m.group(1)); end=starts[i+1].start() if i+1<len(starts) else len(s); block=s[m.start():end]
   lm=re.search(r'```location_'+str(num)+r'\s*\n(.*?)```',block,re.S|re.I)
   if not lm: continue
   spoken=block[lm.end():].strip(); spoken=re.sub(r'```.*?```','',spoken,flags=re.S); spoken=re.sub(r'\s+',' ',spoken).strip()
   spoken=re.sub(r'^\*\*|\*\*$', '',spoken).strip()
   if not spoken: continue
   rows.append({'shot':num,'spoken_text':spoken,'prompt':re.search(r'```shot_'+str(num)+r'\s*\n(.*?)```',block,re.S|re.I).group(1).strip(),'refs':[x.strip() for x in (re.search(r'```image_refs_'+str(num)+r'\s*\n(.*?)```',block,re.S|re.I).group(1) if re.search(r'```image_refs_'+str(num)+r'\s*\n(.*?)```',block,re.S|re.I) else '').splitlines() if x.strip()],'location':lm.group(1).strip()})
  out={'episode':n,'shots':rows,'shot_count':len(rows),'audio_required_before_parallax':True,'status':'tts_plan_ready'}
  (ep/'python'/'tts_plan.json').write_text(json.dumps(out,indent=2,ensure_ascii=False),encoding='utf-8'); print(f'[OK] EP{n:03d}: {len(rows)} shot TTS units')
if __name__=='__main__': main()
