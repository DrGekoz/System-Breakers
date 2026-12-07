import json,re,sys
from pathlib import Path
import os,glob
# ctranslate2 needs CUDA 12 DLLs bundled in the Hermes venv, not Torch CUDA 13.
for d in glob.glob(r'C:/Users/josep/AppData/Local/hermes/hermes-agent/venv/Lib/site-packages/nvidia/*/bin'):
 os.environ['PATH']=d+os.pathsep+os.environ.get('PATH','')
from faster_whisper import WhisperModel
EP=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/episodes/episode_001')
m=json.loads((EP/'tts_manifest.json').read_text())
model=WhisperModel('small.en',device='cpu',compute_type='int8')
def norm(s): return re.findall(r"[a-z0-9']+",s.lower())
def dup(words): return any(words[i]==words[i+1]==words[i+2] for i in range(len(words)-2))
start=int(os.environ.get('VERIFY_START','1')); end=int(os.environ.get('VERIFY_END',str(len(m['parts']))) )
for p in m['parts']:
 if not (start <= p['part'] <= end): continue
 try:
  segs,_=model.transcribe(p['tts_path'],language='en',beam_size=5,vad_filter=True)
  heard=' '.join(s.text for s in segs); a=norm(p['spoken_text']); b=norm(heard)
  from difflib import SequenceMatcher
  ratio=SequenceMatcher(None,a,b,autojunk=False).ratio(); p['whisper_text']=heard; p['whisper_similarity']=round(ratio,4); p['whisper_duplicate_run']=dup(b); p['tts_verified']=ratio>=0.82 and not p['whisper_duplicate_run']
  print('[WHISPER]',p['part'],round(ratio,3),'duplicate=',p['whisper_duplicate_run'],'ok=',p['tts_verified'],flush=True)
 except Exception as e:
  p['verification_error']=repr(e); print('[ERROR]',p['part'],repr(e),flush=True)
 (EP/'tts_manifest.json').write_text(json.dumps(m,indent=2),encoding='utf-8')
