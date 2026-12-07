import subprocess,json
from pathlib import Path

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE
B=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories');E=B/'episodes/episode_001';T=E/'titles';
for i in range(1,6):
 out=T/f'clip_{i:02d}.mp4'; img=T/f'title_{i:02d}.png'; wav=T/f'title_{i:02d}.wav'
 subprocess.run([FFMPEG,'-y','-v','error','-loop','1','-i',str(img),'-i',str(wav),'-c:v','hevc_nvenc','-preset','p1','-b:v','4M','-c:a','aac','-b:a','192k','-shortest',str(out)],check=True)
print('[DONE] title clips')
