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
B=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories');E=B/'episodes/episode_001'; raw=E/'episode_001_clean.mp4'; music=B/'cache/music/everything_is_dead-dark-ambient-horror-581263.mp3'; out=E/'Deleted_Reddit_Stories_Episode_001.mp4'
# Music begins after intro + black, runs under story/title content, -18 dB.
cmd=[FFMPEG,'-y','-v','error','-i',str(raw),'-stream_loop','-1','-i',str(music),'-filter_complex','[1:a]volume=-18dB,adelay=54093|54093,atrim=duration=3283[m];[0:a][m]amix=inputs=2:duration=first:dropout_transition=5[a]','-map','0:v','-map','[a]','-c:v','copy','-c:a','aac','-b:a','192k','-shortest',str(out)]
subprocess.run(cmd,check=True,timeout=900); print(out)
