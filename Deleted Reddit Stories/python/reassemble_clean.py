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
for i in range(1,6):
 lines.append(E/'titles'/f'clip_{i:02d}.mp4')
 lines += [E/'story_clips'/f'part_{n:02d}.mp4' for n in range((i-1)*4+1,i*4+1)]
ins=[]; chains=[]
for i,p in enumerate(lines): ins += ['-i',str(p)]; chains.append(f'[{i}:v:0][{i}:a:0]')
filt=''.join(chains)+f'concat=n={len(lines)}:v=1:a=1[v][a]'
out=E/'episode_001_clean.mp4'; cmd=[FFMPEG,'-y','-v','error']+ins+['-filter_complex',filt,'-map','[v]','-map','[a]','-c:v','hevc_nvenc','-preset','p1','-b:v','8M','-c:a','aac','-b:a','192k','-ar','48000',str(out)]
subprocess.run(cmd,check=True,timeout=1800); print(out)
