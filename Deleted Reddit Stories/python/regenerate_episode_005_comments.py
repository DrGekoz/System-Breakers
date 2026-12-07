import json,subprocess,hashlib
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
EP=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/episodes/episode_005'); TTS=EP/'tts'; VOICE=Path(r'F:/aaaaaVIBECODING/System Breakers/voice_refs/split_node_joe_williams.wav')
for n in (1,2,3):
 raw=json.loads((EP/'reddit_raw'/f'source_{n:02d}.json').read_text(encoding='utf8')); cs=[x['data'] for x in raw[1]['data']['children'] if x.get('data',{}).get('body') not in (None,'[deleted]','[removed]')][:3]
 lines=[]
 for i,c in enumerate(cs): lines.append(('And now let\'s move to some of the top comments. ' if i==0 else '')+('A user by the name of ' if i==0 else 'Another user by the name of ')+str(c['author'])+' says, "'+str(c['body']).replace('"','')+'".')
 text='\n\n'.join(lines); (EP/f'story_{n:02d}_comments_transcript.txt').write_text(text,encoding='utf8'); paths=[]
 for i,s in enumerate(split_tts_sentences(text),1):
  s=s.strip(); t=TTS/f'comments_{n:02d}_s{i:03d}.txt'; w=TTS/f'comments_{n:02d}_s{i:03d}.wav'; t.write_text(s,encoding='utf8')
  if not w.exists() or w.stat().st_size<10000: subprocess.run(['curl','-sS','--fail','--retry','3','--retry-delay','2','-X','POST','http://127.0.0.1:8769/tts','-F',f'text=<{t}','-F',f'voice_wav=@{VOICE}','-F','emotion_style=comments','-o',str(w)],check=True,timeout=1200)
  paths.append(w)
 c=TTS/f'comments_{n:02d}_concat.txt'; c.write_text('\n'.join("file '%s'"%p.resolve().as_posix() for p in paths),encoding='utf8'); out=TTS/f'comments_{n:02d}_authoritative.wav'; subprocess.run([FFMPEG,'-y','-v','error','-f','concat','-safe','0','-i',str(c),'-ar','48000','-ac','1',str(out)],check=True)
 print(n,len(cs),out)
