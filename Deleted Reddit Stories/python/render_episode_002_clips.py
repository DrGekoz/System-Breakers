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
BASE=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories')
EP=BASE/'episodes'/'episode_002'; OUT=EP/'story_clips'; OUT.mkdir(exist_ok=True)
B=BASE/'assets'/'backgrounds'
BG_NAMES={1:'cabin in the woods.mp4',2:'forest night sky looking up at the moon and clouds.mp4',3:'tangled wires hacking hacker.mp4',4:'ocean waves.mp4',5:'shadow man silhouette black smoke.mp4',6:'rainy bedroom.mp4',7:'hallway dolly forwards of a school asylum hospital retirement home or something.mp4',8:'snow winter street lamp light eerie.mp4',9:'crime scene at night with a police car.mp4'}
m=json.loads((EP/'tts_manifest.json').read_text(encoding='utf-8'))
start=int(os.environ.get('CLIP_START','1')); end=int(os.environ.get('CLIP_END',str(len(m['parts']))))
for p in m['parts']:
    n=p['part']
    if not start<=n<=end: continue
    out=OUT/f'part_{n:03d}.mp4'
    if out.exists() and out.stat().st_size>10000: continue
    bg=B/BG_NAMES[p['story']]
    if not bg.exists(): raise FileNotFoundError(bg)
    dur=float(p['duration'])
    filt='[0:v]scale=2560:1440:force_original_aspect_ratio=increase,crop=2560:1440[bg];[1:v]format=rgba[card];[bg][card]overlay=0:0:format=auto[v]'
    cmd=[FFMPEG,'-y','-v','error','-stream_loop','-1','-i',str(bg),'-i',p['card_path'],'-i',p['tts_path'],'-filter_complex',filt,'-map','[v]','-map','2:a','-t',f'{dur:.3f}','-c:v','hevc_nvenc','-preset','p1','-b:v','8M','-c:a','aac','-b:a','192k','-ar','48000','-shortest',str(out)]
    subprocess.run(cmd,check=True,timeout=900)
    print(f'[CLIP] {n} story {p["story"]} {dur:.2f}s',flush=True)
print('[DONE]')
