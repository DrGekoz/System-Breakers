import json, subprocess, shutil
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).parent))
from tts_sentence_utils import split_tts_sentences

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE
BASE=Path(r'F:/aaaaaVIBECODING/System Breakers'); EP=BASE/'Deleted Reddit Stories/episodes/episode_004'; OUT=EP/'title_tts'; TMP=OUT/'intro_sentence_tmp'; TMP.mkdir(exist_ok=True)
VOICE=Path(r'F:/aaaaaVIBECODING/System Breakers/voice_refs/split_node_joe_williams.wav')
intro=json.loads((EP/'title_and_intro_manifest.json').read_text(encoding='utf-8'))['intro']['text']
sents=[s for s in split_tts_sentences(intro) if any(c.isalnum() for c in s)]
if len(sents)>=2 and sents[-2].rstrip().endswith('...') and sents[-1].lstrip().lower().startswith("let's dive"):
    sents[-2:]=[sents[-2].rstrip()+' '+sents[-1].lstrip()]
if sents and not sents[-1].rstrip().endswith('.'):
    sents[-1]=sents[-1].rstrip()+'.'
paths=[]
for i,s in enumerate(sents,1):
 txt=TMP/f'{i:02d}.txt'; wav=TMP/f'{i:02d}.wav'; txt.write_text(s,encoding='utf-8')
 subprocess.run(['curl','-sS','--fail','-X','POST','http://127.0.0.1:8769/tts','-F',f'text=<{txt}','-F',f'voice_wav=@{VOICE}','-F','emotion_style=story','-o',str(wav)],check=True,timeout=1200)
 paths.append(wav)
args=[FFMPEG,'-y','-v','error']
for p in paths: args+=['-i',str(p)]
fc=''.join(f'[{i}:a]' for i in range(len(paths)))+f'concat=n={len(paths)}:v=0:a=1[out]'
final=OUT/'intro.wav'
subprocess.run(args+['-filter_complex',fc,'-map','[out]','-c:a','pcm_s16le',str(final)],check=True)
r=subprocess.run([FFPROBE,'-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(final)],capture_output=True,text=True,check=True)
meta=json.loads((EP/'title_and_intro_manifest.json').read_text(encoding='utf-8')); meta['intro']['sentences']=sents; meta['intro']['sentence_count']=len(sents); meta['intro']['wav_path']=str(final); meta['intro']['duration']=round(float(r.stdout.strip()),3); meta['intro'].pop('txt_path',None); (EP/'title_and_intro_manifest.json').write_text(json.dumps(meta,ensure_ascii=False,indent=2),encoding='utf-8')
for p in TMP.iterdir(): p.unlink()
TMP.rmdir()
print('MERGED_SENTENCES',len(sents),'DURATION',meta['intro']['duration'],'FINAL',final,'TEMP_EXISTS',TMP.exists())