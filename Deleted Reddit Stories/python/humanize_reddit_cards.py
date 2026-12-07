"""Universal visual card humanizer. Never changes stories or TTS.
Generated/original cards get light rushed-typing imperfections. linked-real cards stay exact.
"""
import argparse,json,re
from pathlib import Path

def humanize(text,index):
    s=text.replace('—','.').replace('–','.')
    # Deterministic, light imperfections that preserve meaning.
    s=re.sub(r'\b(wasn\'t|didn\'t|couldn\'t|wouldn\'t|isn\'t|I\'m|I\'ve|I\'ll|can\'t)\b', lambda m:m.group(0).replace("'",''), s, count=1) if index%3==0 else s
    if index%4==0:
        s=re.sub(r'(?m)(^|(?<=[.!?])\s+)([A-Z])', lambda m:m.group(1)+m.group(2).lower(), s, count=1)
    if index%5==0:
        s=re.sub(r'\b(really|just|suddenly|quietly|slowly)\b', lambda m:m.group(0)[:-1] if len(m.group(0))>4 else m.group(0), s, count=1, flags=re.I)
    if index%6==0:
        s=re.sub(r',(?=\s)', '', s, count=1)
    return s

def run(ep,mode):
    mp=ep/'tts_manifest.json'; m=json.loads(mp.read_text(encoding='utf-8'))
    if mode=='linked-real':
        print('[HUMANIZE] linked-real: skipped, exact source preserved'); return
    for i,item in enumerate(m['parts'],1):
        source=item.get('card_text') or item.get('spoken_text','')
        item['card_text']=humanize(source,i)
    mp.write_text(json.dumps(m,indent=2,ensure_ascii=False),encoding='utf-8')
    print('[HUMANIZE]',ep,len(m['parts']),'visual cards only')
if __name__=='__main__':
    a=argparse.ArgumentParser(); a.add_argument('episode_dir'); a.add_argument('--source-mode',required=True,choices=['original','linked-real']); x=a.parse_args(); run(Path(x.episode_dir),x.source_mode)
