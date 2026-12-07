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
BASE=Path(r'F:/aaaaaVIBECODING/System Breakers'); EP=BASE/'Deleted Reddit Stories/episodes/episode_004'; out=EP/'title_effects'; out.mkdir(exist_ok=True)
sounds=BASE/'remotion-renderer/public/cinematic_sounds'; click=sounds/'typewriter_click_single.wav'; boom=sounds/"Cinematic Hits/Cinematic - Hit - (Nikko Hunt's S.D.Essentials).wav"
titles={1:'Kill the Babbelock',2:"People around me are vanishing and I'm scared I'm next.",3:'My Missing Husband Came Home Smelling of Salt and Rot',4:'The man who kept showing up in my security camera!',5:'Keep watching.'}
for n,text in titles.items():
    chars=[i for i,c in enumerate(text) if c!=' ']
    reveal=2.0 if len(chars)>1 else 0.5
    times=[round(i*reveal/(len(text)-1),3) for i,c in enumerate(text) if c!=' ']
    args=[FFMPEG,'-y','-v','error','-i',str(boom)]
    for _ in times: args += ['-i',str(click)]
    filters=['[0:a]atrim=0:0.35,volume=1.0[b]']; labels=['[b]']
    for i,t in enumerate(times,1):
        filters.append(f'[{i}:a]adelay={round(t*1000)}:all=1[c{i}]'); labels.append(f'[c{i}]')
    filters.append(''.join(labels)+f'amix=inputs={len(labels)}:duration=longest:normalize=0,atrim=0:{reveal+0.2},alimiter=limit=1[a]')
    outwav=out/f'story_{n:02d}_title_effects.wav'
    subprocess.run(args+['-filter_complex',';'.join(filters),'-map','[a]','-c:a','pcm_s16le',str(outwav)],check=True)
    print(n,len(times),outwav)
