import subprocess, json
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
clips=[str(BASE/'story_clips'/f'part_{i:03d}.mp4') for i in range(1,320)]
inputs=[]; filters=[]; concat=[]
for i,p in enumerate(clips):
    inputs += ['-i',p]
    filters += [f'[{i}:v]setpts=PTS-STARTPTS[v{i}]', f'[{i}:a]asetpts=PTS-STARTPTS[a{i}]']
    concat += [f'[v{i}][a{i}]']
filters.append(''.join(concat)+f'concat=n={len(clips)}:v=1:a=1[outv][outa]')
args=[FFMPEG,'-y','-v','warning',*inputs,'-filter_complex',';'.join(filters),'-map','[outv]','-map','[outa]','-c:v','hevc_nvenc','-preset','p1','-b:v','8M','-c:a','aac','-b:a','192k','-ar','48000',str(BASE/'deleted_reddit_stories_episode_002.mp4')]
print('[ASSEMBLY] inputs',len(clips),flush=True)
subprocess.run(args,check=True)
print('[ASSEMBLY] DONE',flush=True)
