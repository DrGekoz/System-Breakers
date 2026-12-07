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
B=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories');E=B/'episodes/episode_001'; m=json.loads((E/'tts_manifest.json').read_text()); intro=46.093+3; t= intro; chapters=[]
for s in range(1,6):
 title=json.loads((E/f'story_{s:02d}.json').read_text())['title']; td=float(subprocess.check_output([FFPROBE,'-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(E/'titles'/f'clip_{s:02d}.mp4')]))
 chapters.append((t,title)); t+=td
 for p in [x for x in m['parts'] if x['story']==s]: t+=float(p['duration'])
def ts(x):
 x=int(x); return f'{x//3600:02d}:{x%3600//60:02d}:{x%60:02d}' if x>=3600 else f'{x//60:02d}:{x%60:02d}'
text='''Welcome to Deleted Reddit Stories.

Tonight's episode brings five unsettling stories about impossible reflections, sleep paralysis, isolation, hidden doors, and a television broadcast that seems to know exactly what you regret.

These stories are fictional dramatisations created for entertainment. Headphones recommended.

CHAPTERS
'''+ '\n'.join(f'{ts(t)} {title}' for t,title in chapters)+'''\n\nSubscribe for more dark internet stories and unsettling narrations.

Join the community on Discord: https://discord.gg/gekz

Check out our other channels:
Split Node: https://www.youtube.com/@SplitNodeYouTube
Crayon Diet: https://www.youtube.com/@TheCrayonDiet
Crayon Lore: https://www.youtube.com/@CrayonLore

#scarystories #redditstories #horrorstories #creepystories #darkstories'''
(E/'description.txt').write_text(text,encoding='utf-8'); json.dump({'title':'5 Scary Stories That Will Make You Check the Locks Twice','chapters':chapters,'duration':t,'description':text},open(E/'metadata.json','w'),indent=2); print(text)
