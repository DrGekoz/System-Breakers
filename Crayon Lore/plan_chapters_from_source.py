import json,re
from pathlib import Path
ROOT=Path(r'F:/aaaaaVIBECODING/System Breakers/Crayon Lore/episodes')
def main():
 for n in range(3,18):
  ep=ROOT/f'ep{n:03d}'; s=(ep/'source.md').read_text(encoding='utf-8',errors='replace'); boxes=re.findall(r'```shot_(\d+)\s*\n(.*?)```',s,re.S|re.I); count=len(boxes); chapters=[]
  for i in range(5):
   idx=min(count-1,round(i*count/5)+1); prompt=boxes[idx-1][1].strip() if count else ''
   words=re.findall(r'[A-Za-z]{3,}',prompt); title=' '.join(words[:6]).title() or f'The Story Continues {i+1}'
   chapters.append({'number':i+1,'first_shot':idx,'title':title,'status':'planned_from_source_shot'})
  out={'episode':n,'source_shot_count':count,'chapters':chapters,'spoken_marker_required':True,'status':'chapter_plan_pending_semantic_review'}
  (ep/'python'/'chapter_plan.json').write_text(json.dumps(out,indent=2),encoding='utf-8'); print(f'[OK] EP{n:03d}: {count} source shots, 5 planned chapter boundaries')
if __name__=='__main__': main()
