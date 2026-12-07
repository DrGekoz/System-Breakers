import json, hashlib, requests, subprocess, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
from tts_sentence_utils import split_tts_sentences

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE
BASE=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories')
EP=BASE/'episodes/episode_002'; TTS=EP/'tts'; TTS.mkdir(exist_ok=True)
VOICE=Path(r'F:/aaaaaVIBECODING/System Breakers/voice_refs/split_node_joe_williams.wav')
comments=json.loads((EP/'comments_narration.json').read_text(encoding='utf-8'))
manifest={'episode':2,'parts':[]}
def duration(path):
 r=subprocess.run([FFPROBE,'-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(path)],capture_output=True,text=True,check=True)
 return round(float(r.stdout.strip()),3)
part=0
for sp in sorted(EP.glob('story_*.json')):
 story=json.loads(sp.read_text(encoding='utf-8')); num=story['story_number']; paras=story['paragraphs']; pid=story['post_id']
 for start in range(0,len(paras),4):
  batch=paras[start:start+4]
  for para_offset, paragraph in enumerate(batch):
   for sentence_index, text in enumerate(split_tts_sentences(paragraph), 1):
    part+=1; stem=f'story_{num:02d}_p{start+para_offset+1:03d}_s{sentence_index:02d}'; txt=TTS/(stem+'.txt'); wav=TTS/(stem+'.wav'); txt.write_text(text,encoding='utf-8')
    if not wav.exists() or wav.stat().st_size<10000:
     with txt.open('rb') as f, VOICE.open('rb') as vf:
      r=requests.post('http://127.0.0.1:8769/tts',data={'text':f.read()},files={'voice_wav':(VOICE.name,vf,'audio/wav')},timeout=600); r.raise_for_status(); wav.write_bytes(r.content)
    manifest['parts'].append({'part':part,'story':num,'post_id':pid,'kind':'story','paragraph_start':start+para_offset,'paragraph_end':start+para_offset,'sentence_index':sentence_index,'text_path':str(txt),'tts_path':str(wav),'spoken_text':text,'sha256':hashlib.sha256(text.encode()).hexdigest(),'duration':duration(wav)})
    print('[TTS]',part,'story',num,'sentence',sentence_index,flush=True)
 cs=comments.get(pid,{}).get('comments',[])
 if cs:
  lines=["And now let's move to some of the top comments."]
  for i,c in enumerate(cs):
   lead='A user by the name of' if i==0 else 'Another user by the name of'
   lines.append(f'{lead} {c["author"]} says, "{c["body"].strip()}".')
  text=' '.join(lines); part+=1; stem=f'story_{num:02d}_comments';txt=TTS/(stem+'.txt');wav=TTS/(stem+'.wav');txt.write_text(text,encoding='utf-8')
  if not wav.exists() or wav.stat().st_size<10000:
   with txt.open('rb') as f,VOICE.open('rb') as vf:
    r=requests.post('http://127.0.0.1:8769/tts',data={'text':f.read()},files={'voice_wav':(VOICE.name,vf,'audio/wav')},timeout=600);r.raise_for_status();wav.write_bytes(r.content)
  manifest['parts'].append({'part':part,'story':num,'post_id':pid,'kind':'comments','hold_final_card':True,'comment_count':len(cs),'text_path':str(txt),'tts_path':str(wav),'spoken_text':text,'sha256':hashlib.sha256(text.encode()).hexdigest(),'duration':duration(wav)})
  print('[COMMENTS TTS]',num,len(cs),flush=True)
(EP/'tts_manifest.json').write_text(json.dumps(manifest,indent=2,ensure_ascii=False),encoding='utf-8')
print('[DONE]',len(manifest['parts']),'parts',round(sum(p['duration'] for p in manifest['parts'])/60,2),'minutes')
