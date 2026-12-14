import json
from pathlib import Path
ROOT=Path(r'F:/aaaaaVIBECODING/System Breakers/Crayon Lore/episodes')
def main():
 for n in range(3,18):
  ep=ROOT/f'ep{n:03d}'; m=json.loads((ep/'python'/'narration_plan.json').read_text()); chunks=[]
  for u in m['units']:
   if chunks and chunks[-1]['source_paragraph']==u['source_paragraph']:
    chunks[-1]['text']+=' '+u['text']; chunks[-1]['unit_end']=u['index']; chunks[-1]['voice_tags']+=u['voice_tags']
   else: chunks.append({'chunk':len(chunks),'source_paragraph':u['source_paragraph'],'unit_start':u['index'],'unit_end':u['index'],'text':u['text'],'voice_tags':list(u['voice_tags']),'chapter':u['chapter']})
  for c in chunks: c['voice_tags']=sorted(set(c['voice_tags']))
  out={'episode':n,'chunks':chunks,'chunk_count':len(chunks),'timing_source':'measured TTS FFprobe durations','status':'chunk_manifest_ready'}
  (ep/'python'/'chunk_manifest.json').write_text(json.dumps(out,indent=2,ensure_ascii=False),encoding='utf-8'); print(f'[OK] EP{n:03d}: {len(chunks)} paragraph chunks')
if __name__=='__main__': main()
