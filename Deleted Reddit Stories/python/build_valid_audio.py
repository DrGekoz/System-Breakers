raise SystemExit("Deprecated: no per-item clips; use the final direct renderer.")
import json,subprocess
from pathlib import Path

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE
B=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories');E=B/'episodes/episode_001'; lines=[B/'rendered_video/Deleted_Reddit_Stories_Intro_1440p.mp4',E/'warning_clip.mp4',E/'black_3s.mp4']
for i in range(1,6): lines += [E/'titles'/f'clip_{i:02d}.mp4']+[E/'story_clips'/f'part_{n:02d}.mp4' for n in range((i-1)*4+1,i*4+1)]
ins=[]; f=[]; labels=[]
for i,p in enumerate(lines):
 dur=float(subprocess.check_output([FFPROBE,'-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(p)]));ins+=['-i',str(p)]; labels.append(f'a{i}');f.append(f'[{i}:a]apad,atrim=duration={dur:.6f},asetpts=N/SR/TB[a{i}]')
filt=';'.join(f)+ ';'+''.join(f'[{x}]' for x in labels)+f'concat=n={len(labels)}:v=0:a=1[a]'; out=E/'audio_timeline.m4a'; subprocess.run([FFMPEG,'-y','-v','error']+ins+['-filter_complex',filt,'-map','[a]','-c:a','aac','-b:a','192k','-ar','48000',str(out)],check=True,timeout=1800); print(out)
