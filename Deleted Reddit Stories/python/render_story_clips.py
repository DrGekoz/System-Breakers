raise SystemExit("Deprecated: story clips are not generated. Use the final direct renderer.")
import json,subprocess,os
from pathlib import Path

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE
BASE=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories'); EP=BASE/'episodes/episode_001'; OUT=EP/'story_clips'; OUT.mkdir(exist_ok=True)
bgs={1:'cabin in the woods.mp4',2:'asylum patient standing creepy dolly forward glitching vcr effect.mp4',3:'tangled wires hacking hacker.mp4',4:'hallway dolly forwards of a school asylum hospital retirement home or something.mp4',5:'shadow man silhouette black smoke.mp4'}
m=json.loads((EP/'tts_manifest.json').read_text())
last={s:max(p['part'] for p in m['parts'] if p['story']==s) for s in range(1,6)}
start=int(os.environ.get('CLIP_START','1')); end=int(os.environ.get('CLIP_END',str(len(m))))
for p in m['parts']:
 if not (start <= p['part'] <= end): continue
 out=OUT/f'part_{p["part"]:02d}.mp4'
 if out.exists() and out.stat().st_size>10000: continue
 bg=BASE/'assets/backgrounds'/bgs[p['story']]; dur=float(p['duration']); fade='';
 if p['paragraph_start']==0: fade+=',fade=t=in:st=0:d=5'
 if p['part']==last[p['story']]: fade+=f',fade=t=out:st={max(0,dur-5):.3f}:d=5'
 filt=f'[0:v]scale=2560:1440:force_original_aspect_ratio=increase,crop=2560:1440{fade}[bg];[1:v]format=rgba[card];[bg][card]overlay=0:0:format=auto[v]'
 cmd=[FFMPEG,'-y','-v','error','-stream_loop','-1','-i',str(bg),'-i',p['card_path'],'-i',p['tts_path'],'-filter_complex',filt,'-map','[v]','-map','2:a','-t',f'{dur:.3f}','-c:v','hevc_nvenc','-preset','p1','-b:v','8M','-c:a','aac','-b:a','192k','-ar','48000','-shortest',str(out)]
 subprocess.run(cmd,check=True,timeout=900); print('[CLIP]',p['part'],round(dur,2),flush=True)
print('[DONE]')
