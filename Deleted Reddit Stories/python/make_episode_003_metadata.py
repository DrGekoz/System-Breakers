import json,subprocess
from pathlib import Path
E=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/episodes/episode_003'); m=json.loads((E/'tts_manifest.json').read_text()); t=0; chapters=[]
intro=0
for s in range(1,6):
 if s==1: t+=8
 t+=5; title=json.loads((E/f'story_{s:02d}.json').read_text())['title']; chapters.append((t,title)); t+=sum(float(p['duration']) for p in m['parts'] if p['story']==s)
lines=['Welcome to Deleted Reddit Stories.','',"Tonight's episode contains five original fictional horror stories written exclusively for this episode. Each story is designed to build slowly from ordinary life into something deeply wrong.",'','WARNING: This video contains fictional horror, disturbing themes, and brief slight gore. Viewer discretion is advised.','', 'CHAPTERS']
def ts(x): return f'{int(x)//3600:02d}:{int(x)%3600//60:02d}:{int(x)%60:02d}'
lines += [f'{ts(t)} {title}' for t,title in chapters]
lines += ['', 'All stories in this episode are original fiction created for Deleted Reddit Stories.','', 'Subscribe for more dark internet horror stories and unsettling narrations.','', 'Join the Split Node community on Discord: https://discord.gg/gekz','', 'Split Node: https://www.youtube.com/@SplitNodeYouTube','Crayon Diet: https://www.youtube.com/@TheCrayonDiet','Crayon Lore: https://www.youtube.com/@CrayonLore','', '#scarystories #horrorstories #creepystories #darkstories #redditstylehorror']
title='5 Original Horror Stories That Should Never Have Been Found'
text='\n'.join(lines); (E/'description.txt').write_text(text,encoding='utf-8'); json.dump({'title':title,'chapters':chapters,'duration':t,'description':text},open(E/'metadata.json','w'),indent=2); print('[META]',title,round(t/60,2),'minutes')
