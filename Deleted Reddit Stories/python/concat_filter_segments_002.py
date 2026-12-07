import subprocess
from pathlib import Path

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE
BASE=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/episodes/episode_002')
files=sorted((BASE/'normalized_segments').glob('segment_*.mp4'))
if len(files)!=32: raise SystemExit(f'expected 32 normalized segments, found {len(files)}')
out=BASE/'deleted_reddit_stories_episode_002.mp4'
args=[FFMPEG,'-y','-v','warning']
for p in files: args += ['-i',str(p)]
parts=[]
for i in range(len(files)): parts.append(f'[{i}:v:0]fps=30000/1001,setpts=PTS-STARTPTS[v{i}];[{i}:a:0]asetpts=PTS-STARTPTS[a{i}]')
ins=''.join(f'[v{i}][a{i}]' for i in range(len(files)))
flt=';'.join(parts)+f';{ins}concat=n={len(files)}:v=1:a=1[v][a]'
args += ['-filter_complex',flt,'-map','[v]','-map','[a]','-c:v','hevc_nvenc','-preset','p1','-bf','0','-fps_mode','cfr','-b:v','8M','-c:a','aac','-b:a','192k','-ar','48000','-movflags','+faststart',str(out)]
print('[FILTER JOIN]',len(files),flush=True)
subprocess.run(args,check=True)
print('[DONE]',flush=True)
