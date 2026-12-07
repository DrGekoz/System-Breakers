import argparse,json,subprocess
from pathlib import Path

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE
p=argparse.ArgumentParser(); p.add_argument('--base',required=True); p.add_argument('--output',required=True); p.add_argument('--timings',required=True); p.add_argument('--card',action='append',default=[]); a=p.parse_args()
t=json.loads(Path(a.timings).read_text()); cmd=[FFMPEG,'-y','-v','error','-i',a.base]
filters=[]; labels=[]
for i,c in enumerate(a.card):
 cmd += ['-i',c]; labels.append(f'[{i+1}:v]format=rgba[c{i}]')
last='[0:v]'; filters += labels
for i,x in enumerate(t):
 start=float(x['start']); end=float(x['end']); out=f'[o{i}]'; filters.append(f'{last}[c{i}]overlay=0:0:enable=\'between(t,{start},{end})\'{out}'); last=out
cmd += ['-filter_complex',';'.join(filters),'-map',last,'-map','0:a?','-c:v','hevc_nvenc','-c:a','copy',a.output]
subprocess.run(cmd,check=True)
print(a.output)