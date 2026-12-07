import subprocess, os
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
CLIPDIR=BASE/'story_clips'; TMP=BASE/'assembly_segments'; TMP.mkdir(exist_ok=True)
clips=[CLIPDIR/f'part_{i:03d}.mp4' for i in range(1,320)]
segments=[]
for gi in range(0,len(clips),10):
    group=clips[gi:gi+10]; out=TMP/f'segment_{gi//10:03d}.mp4'; segments.append(out)
    if out.exists() and out.stat().st_size>100000: continue
    args=[FFMPEG,'-y','-v','warning']; filters=[]; con=[]
    for i,p in enumerate(group):
        args += ['-i',str(p)]
        filters += [f'[{i}:v]setpts=PTS-STARTPTS[v{i}]',f'[{i}:a]asetpts=PTS-STARTPTS[a{i}]']
        con.append(f'[v{i}][a{i}]')
    filters.append(''.join(con)+f'concat=n={len(group)}:v=1:a=1[v][a]')
    args += ['-filter_complex',';'.join(filters),'-map','[v]','-map','[a]','-c:v','hevc_nvenc','-preset','p1','-b:v','8M','-c:a','aac','-b:a','192k','-ar','48000',str(out)]
    print('[SEGMENT]',gi+1,'-',gi+len(group),flush=True); subprocess.run(args,check=True)
concatfile=TMP/'segments.txt'; concatfile.write_text(''.join(f"file '{p.as_posix()}'\n" for p in segments),encoding='utf-8')
out=BASE/'deleted_reddit_stories_episode_002.mp4'
print('[FINAL]',len(segments),flush=True)
subprocess.run([FFMPEG,'-y','-v','warning','-fflags','+genpts','-f','concat','-safe','0','-i',str(concatfile),'-fps_mode','vfr','-c:v','hevc_nvenc','-preset','p1','-b:v','8M','-c:a','aac','-b:a','192k','-ar','48000','-af','aresample=async=1:first_pts=0',str(out)],check=True)
print('[DONE]',flush=True)
