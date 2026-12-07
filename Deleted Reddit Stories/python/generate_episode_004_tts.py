import json, subprocess, wave, hashlib, sys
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
EP=BASE/'episodes/episode_004'; TTS=EP/'tts'; TTS.mkdir(exist_ok=True)
VOICE=Path(r'F:/aaaaaVIBECODING/System Breakers/voice_refs/split_node_joe_williams.wav')
manifest={'episode':4,'source_mode':'linked-real','parts':[]}
for sp in sorted(EP.glob('story_*.json')):
    story=json.loads(sp.read_text(encoding='utf-8')); num=int(sp.stem.split('_')[1])
    for para_idx, paragraph in enumerate(story['paragraphs']):
        if not any(ch.isalnum() for ch in paragraph):
            continue
        for sentence_index, text in enumerate(split_tts_sentences(paragraph), 1):
            if not any(ch.isalnum() for ch in text):
                continue
            part=len(manifest['parts'])+1
            stem=f'story_{num:02d}_p{para_idx+1:03d}_s{sentence_index:02d}'
            txt=TTS/(stem+'.txt'); wav=TTS/(stem+'.wav'); txt.write_text(text,encoding='utf-8')
            if not wav.exists() or wav.stat().st_size<10000:
                subprocess.run(['curl','-sS','--fail','-X','POST','http://127.0.0.1:8769/tts','-F',f'text=<{txt}','-F',f'voice_wav=@{VOICE}','-o',str(wav)],check=True,timeout=1200)
            r=subprocess.run([FFPROBE,'-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(wav)],capture_output=True,text=True,check=True)
            dur=float(r.stdout.strip())
            manifest['parts'].append({'part':part,'story':num,'post_id':story['post_id'],'source_url':story['source_url'],'paragraph_index':para_idx,'sentence_index':sentence_index,'text_path':str(txt),'tts_path':str(wav),'spoken_text':text,'sha256':hashlib.sha256(text.encode()).hexdigest(),'duration':round(dur,3)})
            print('[TTS]',part,'story',num,'paragraph',para_idx+1,'sentence',sentence_index,'duration',round(dur,2),flush=True)
(EP/'tts_manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
print('[DONE]',len(manifest['parts']),'parts',round(sum(p['duration'] for p in manifest['parts'])/60,2),'minutes')