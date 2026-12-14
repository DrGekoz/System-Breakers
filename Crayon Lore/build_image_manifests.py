import json,re
from pathlib import Path
ROOT=Path(r'F:/aaaaaVIBECODING/System Breakers/Crayon Lore/episodes')
def box(s,kind,n):
 m=re.search(rf'```{kind}_{n}\s*\n(.*?)```',s,re.S|re.I); return m.group(1).strip() if m else ''
def main():
 for n in range(3,18):
  ep=ROOT/f'ep{n:03d}'; s=(ep/'source.md').read_text(encoding='utf-8',errors='replace'); nums=[int(x) for x in re.findall(r'```shot_(\d+)',s,re.I)]; rows=[]
  for x in sorted(set(nums)):
   refs=[z.strip() for z in box(s,'image_refs',x).splitlines() if z.strip()]; rows.append({'shot':x,'prompt':box(s,'shot',x),'refs':refs,'location':box(s,'location',x),'status':'source_boxes_extracted'})
  out={'episode':n,'shots':rows,'shot_count':len(rows),'batch_size':5,'backend':'codex_cli','status':'image_manifest_ready'}
  (ep/'python'/'image_manifest.json').write_text(json.dumps(out,indent=2,ensure_ascii=False),encoding='utf-8'); print(f'[OK] EP{n:03d}: {len(rows)} contiguous source shot records')
if __name__=='__main__': main()
