import hashlib,json,subprocess
from pathlib import Path
import sys

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE
sys.path.insert(0,str(Path(__file__).parent)); from tts_sentence_utils import split_tts_sentences
BASE=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories'); EP=BASE/'episodes/episode_005'; OUT=EP/'title_tts'; OUT.mkdir(exist_ok=True); VOICE=Path(r'F:/aaaaaVIBECODING/System Breakers/voice_refs/split_node_joe_williams.wav')
def make(stem,text):
 chunks=split_tts_sentences(text); paths=[]
 for i,s in enumerate(chunks,1):
  s=s.strip();
  if not any(c.isalnum() for c in s): continue
  t=OUT/f'{stem}_s{i:03d}.txt'; w=OUT/f'{stem}_s{i:03d}.wav'; t.write_text(s,encoding='utf8')
  if not w.exists() or w.stat().st_size<10000: subprocess.run(['curl','-sS','--fail','--retry','3','--retry-delay','2','-X','POST','http://127.0.0.1:8769/tts','-F',f'text=<{t}','-F',f'voice_wav=@{VOICE}','-o',str(w)],check=True,timeout=1200)
  paths.append(w)
 out=EP/f'{stem}_authoritative.wav'; c=OUT/f'{stem}_concat.txt'; c.write_text('\n'.join("file '%s'"%x.resolve().as_posix() for x in paths),encoding='utf8'); subprocess.run([FFMPEG,'-y','-v','error','-f','concat','-safe','0','-i',str(c),'-ar','48000','-ac','1',str(out)],check=True)
 return {'text':text,'audio':str(out.resolve()),'voice':str(VOICE.resolve()),'sha256':hashlib.sha256(text.encode()).hexdigest()}
posts=[json.loads((EP/f'story_{n:02d}.json').read_text(encoding='utf8')) for n in (1,2,3)]
warning='Warning: This episode contains disturbing horror, graphic descriptions, and themes involving violence and death. Viewer discretion is advised.'
intro='These are three connected Reddit horror stories from the same author, following one terrifying call that refuses to end. The updates grow darker with every new message, and the final part reveals what the caller was really asking for. This is Deleted Reddit Stories, Episode 5.'
items={'warning':make('warning',warning),'intro':make('intro',intro)}
for i,p in enumerate(posts,1): items[f'title_{i:02d}']=make(f'title_{i:02d}',p['title'])
(EP/'titles.json').write_text(json.dumps({'titles':[p['title'] for p in posts]},indent=2,ensure_ascii=False),encoding='utf8')
(EP/'title_and_intro_manifest.json').write_text(json.dumps(items,indent=2,ensure_ascii=False),encoding='utf8')
(EP/'warning.txt').write_text(warning,encoding='utf8')
print('packaging tts complete')
