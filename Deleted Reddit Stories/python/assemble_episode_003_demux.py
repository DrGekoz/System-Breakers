raise SystemExit("Deprecated: use master_episode_pipeline.py --assemble; final renderer consumes tts_manifest directly.")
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
B=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories'); E=B/'episodes/episode_003'; m=json.loads((E/'tts_manifest.json').read_text()); lines=[B/'rendered_video/Deleted_Reddit_Stories_Intro_1440p.mp4',E/'warning_video.mp4',E/'black_3s.mp4']
for s in range(1,6):
 lines.append(E/'titles'/f'clip_{s:02d}.mp4'); lines += [E/'story_clips'/f'part_{p["part"]:03d}.mp4' for p in m['parts'] if p['story']==s]
lst=E/'concat.txt'; lst.write_text('\n'.join("file '"+str(p).replace("'","'\\''")+"'" for p in lines),encoding='utf-8'); out=E/'episode_003_clean.mp4'
subprocess.run([FFMPEG,'-y','-v','error','-f','concat','-safe','0','-i',str(lst),'-c:v','hevc_nvenc','-preset','p1','-b:v','8M','-c:a','aac','-b:a','192k','-ar','48000','-movflags','+faststart',str(out)],check=True,timeout=3600); print('[DONE]',out)
