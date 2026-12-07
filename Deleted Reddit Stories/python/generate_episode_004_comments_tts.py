import json,subprocess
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
B=Path(r'F:/aaaaaVIBECODING/System Breakers'); E=B/'Deleted Reddit Stories/episodes/episode_004'; O=E/'comment_tts'; O.mkdir(exist_ok=True); V=B/'voice_refs/split_node_joe_williams.wav'
sel=json.loads((E/'reddit_raw/selected_comments.json').read_text(encoding='utf-8')); out=[]
for i,c in enumerate(sel,1):
 text=('And now let\'s move to some of the top comments. ' if i==1 else '')+('A user by the name of ' if i==1 else 'Another user by the name of ')+c['author']+' says, "'+c['body'].replace('"','')+'".'
 chunks=[x for x in split_tts_sentences(text) if any(ch.isalnum() for ch in x)]
 tmp=O/f'tmp_{i}'; tmp.mkdir(exist_ok=True); paths=[]
 for j,s in enumerate(chunks,1):
  t=tmp/f'{j:02d}.txt'; w=tmp/f'{j:02d}.wav'; t.write_text(s,encoding='utf-8'); subprocess.run(['curl','-sS','--fail','-X','POST','http://127.0.0.1:8769/tts','-F',f'text=<{t}','-F',f'voice_wav=@{V}','-o',str(w)],check=True,timeout=1200); paths.append(w)
 args=[FFMPEG,'-y','-v','error']; [args.extend(['-i',str(x)]) for x in paths]; filt=''.join(f'[{j}:a]' for j in range(len(paths)))+f'concat=n={len(paths)}:v=0:a=1[out]'; final=O/f'comment_{i:02d}.wav'; subprocess.run(args+['-filter_complex',filt,'-map','[out]','-c:a','pcm_s16le',str(final)],check=True); out.append({'post_id':c['post_id'],'author':c['author'],'text':text,'wav_path':str(final)}); [x.unlink() for x in tmp.iterdir()]; tmp.rmdir()
(E/'comment_tts_manifest.json').write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding='utf-8'); print('COMMENTS_TTS',len(out))