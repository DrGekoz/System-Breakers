import json, subprocess, hashlib
from pathlib import Path

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE
BASE=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories'); EP=BASE/'episodes/episode_004'; TTS=EP/'title_tts'; TTS.mkdir(exist_ok=True)
VOICE=Path(r'F:/aaaaaVIBECODING/System Breakers/voice_refs/split_node_joe_williams.wav')
intro="These are five real Reddit horror stories, taken directly from their original posts. A locked room with something that should never be opened. People disappearing one by one. A husband returning from the sea smelling of salt and rot. A stranger appearing on a security camera where no one should be standing. And a website that may be watching you back. These stories were posted to Reddit by people who wanted to share what happened to them. Whether you believe them or not, each one leaves the same question behind: What happens when you realise you were never alone? This is Deleted Reddit Stories, Episode 4."
items=[('intro',intro),('story_01','Kill the Babbelock'),('story_02',"People around me are vanishing and I'm scared I'm next."),('story_03','My Missing Husband Came Home Smelling of Salt and Rot'),('story_04','The man who kept showing up in my security camera!'),('story_05','Keep watching.')]
manifest={'episode':4,'intro':None,'titles':[]}
for stem,text in items:
 txt=TTS/(stem+'.txt'); wav=TTS/(stem+'.wav'); txt.write_text(text,encoding='utf-8')
 if not wav.exists() or wav.stat().st_size<10000:
  subprocess.run(['curl','-sS','--fail','-X','POST','http://127.0.0.1:8769/tts','-F',f'text=<{txt}','-F',f'voice_wav=@{VOICE}','-o',str(wav)],check=True,timeout=1200)
 r=subprocess.run([FFPROBE,'-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(wav)],capture_output=True,text=True,check=True); d=float(r.stdout.strip())
 rec={'text':text,'txt_path':str(txt),'wav_path':str(wav),'duration':round(d,3),'sha256':hashlib.sha256(text.encode()).hexdigest()}
 if stem=='intro': manifest['intro']=rec
 else: manifest['titles'].append({'story':int(stem.split('_')[1]),'title':text,**rec})
(EP/'title_and_intro_manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
print('INTRO',manifest['intro']['duration']); print('TITLES',[(x['story'],x['duration']) for x in manifest['titles']])