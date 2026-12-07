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
segdir=BASE/'assembly_segments'; norm=BASE/'normalized_segments'; norm.mkdir(exist_ok=True)
segments=sorted(segdir.glob('segment_*.mp4'))
for p in segments:
    out=norm/p.name
    if out.exists() and out.stat().st_size>100000: continue
    print('[NORMALIZE]',p.name,flush=True)
    subprocess.run([FFMPEG,'-y','-v','warning','-fflags','+genpts','-i',str(p),'-vf','setpts=PTS-STARTPTS','-af','asetpts=PTS-STARTPTS','-fps_mode','cfr','-c:v','hevc_nvenc','-preset','p1','-b:v','8M','-c:a','aac','-b:a','192k','-ar','48000',str(out)],check=True)
listfile=norm/'normalized.txt'; listfile.write_text(''.join(f"file '{p.as_posix()}'\n" for p in sorted(norm.glob('segment_*.mp4'))),encoding='utf-8')
out=BASE/'deleted_reddit_stories_episode_002.mp4'
print('[JOIN]',len(segments),flush=True)
subprocess.run([FFMPEG,'-y','-v','warning','-f','concat','-safe','0','-i',str(listfile),'-c','copy',str(out)],check=True)
print('[DONE]',flush=True)
