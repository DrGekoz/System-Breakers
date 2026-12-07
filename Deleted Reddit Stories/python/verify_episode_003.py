import json,re,os,glob
for d in glob.glob(r'C:/Users/josep/AppData/Local/hermes/hermes-agent/venv/Lib/site-packages/nvidia/*/bin'): os.environ['PATH']=d+os.pathsep+os.environ.get('PATH','')
from faster_whisper import WhisperModel
from pathlib import Path
EP=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/episodes/episode_003'); m=json.loads((EP/'tts_manifest.json').read_text()); model=WhisperModel('small.en',device='cpu',compute_type='int8')
from difflib import SequenceMatcher
def norm(s): return re.findall(r"[a-z0-9']+",s.lower())
for p in m['parts']:
 segs,_=model.transcribe(p['tts_path'],language='en',beam_size=5,vad_filter=True); heard=' '.join(s.text for s in segs); ratio=SequenceMatcher(None,norm(p['spoken_text']),norm(heard),autojunk=False).ratio(); p['whisper_text']=heard; p['whisper_similarity']=round(ratio,4); p['tts_verified']=ratio>=.82; print('[WHISPER]',p['part'],round(ratio,3),flush=True)
(EP/'tts_manifest.json').write_text(json.dumps(m,indent=2),encoding='utf-8'); print('[DONE]',sum(1 for p in m['parts'] if p.get('tts_verified')),'/',len(m['parts']))
