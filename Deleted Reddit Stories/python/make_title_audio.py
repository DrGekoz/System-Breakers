import subprocess,shlex
from pathlib import Path

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE
base=Path(r'F:/aaaaaVIBECODING/System Breakers'); out=base/'Deleted Reddit Stories/episodes'; sounds=base/'remotion-renderer/public/cinematic_sounds'
click=sounds/'typewriter_click_single.wav'; boom=sounds/"Cinematic Hits/Cinematic - Hit - (Nikko Hunt's S.D.Essentials).wav"
subprocess.run([FFMPEG,'-y','-v','error','-i',str(sounds/'typewriter-clicks.wav'),'-ss','0.000','-t','0.075','-af','afade=t=out:st=0.045:d=0.03',str(click)],check=True)
# 34 visible characters, reveal over 2.0s; no click after final character.
text='Anyone here in the market for skin?'; times=[]
for i,ch in enumerate(text):
 if ch!=' ': times.append(round(i*2.0/(len(text)-1),3))
args=[FFMPEG,'-y','-v','error','-i',str(boom)]
for t in times: args += ['-i',str(click)]
filters=['[0:a]atrim=0:0.35,volume=1.0[b]']
labels=['[b]']
for i,t in enumerate(times,1):
 filters.append(f'[{i}:a]adelay={round(t*1000)}:all=1[c{i}]'); labels.append(f'[c{i}]')
filters.append(''.join(labels)+f'amix=inputs={len(labels)}:duration=longest:normalize=0,atrim=0:2.2,alimiter=limit=1[a]')
args += ['-filter_complex',';'.join(filters),'-map','[a]','-c:a','pcm_s16le',str(out/'test_title_card_effects.wav')]
subprocess.run(args,check=True)
print('clicks',len(times),'first_last',times[0],times[-1], 'out',out/'test_title_card_effects.wav')
