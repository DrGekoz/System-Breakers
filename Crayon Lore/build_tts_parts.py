import json,re
from pathlib import Path
ROOT=Path(r'F:/aaaaaVIBECODING/System Breakers/Crayon Lore/episodes')
def main():
 for n in range(3,18):
  ep=ROOT/f'ep{n:03d}'; src=json.loads((ep/'python'/'tts_plan.json').read_text()); parts=[]
  for row in src['shots']:
   text=re.sub(r'[*_`#]','',row['spoken_text']); text=re.sub(r'<[^>]+>','',text); text=re.sub(r'\s+',' ',text).strip()
   tags=[x for x in re.findall(r'\[([^\]]+)\]',text) if not x.startswith('/') and not x.lower().startswith('crayon lore')]
   spoken=re.sub(r'\[/?[^\]]+\]','',text); spoken=re.sub(r'\s+',' ',spoken).strip()
   parts.append({'shot':row['shot'],'parts':[{'speaker':(tags[0] if tags else 'narrator'),'text':spoken}],'source_text':row['spoken_text'],'status':'ready_for_tts'})
  out={'episode':n,'items':parts,'concat_rule':'concatenate all generated parts in source order per shot','duration_method':'FFprobe','status':'tts_parts_ready'}
  (ep/'python'/'tts_parts_manifest.json').write_text(json.dumps(out,indent=2,ensure_ascii=False),encoding='utf-8'); print(f'[OK] EP{n:03d}: {len(parts)} TTS part groups')
if __name__=='__main__': main()
