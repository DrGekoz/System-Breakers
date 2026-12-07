import json,re
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont
BASE=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories'); EP=BASE/'episodes'/'episode_003'; C=EP/'cards'; C.mkdir(exist_ok=True)
W,H=2560,1440; PANEL=(622,220,1938,1220); LEFT,RIGHT=700,1860; TOP,BOTTOM=285,1155
FONT='C:/Windows/Fonts/arial.ttf'
def clean(t): return re.sub(r'\s+',' ',re.sub(r'\*\*([^*]+)\*\*',r'\1',t or '')).strip()
def wrap(d,text,font,maxw):
 lines=[]; line=''
 for word in text.split():
  cand=(line+' '+word).strip()
  if line and d.textbbox((0,0),cand,font=font)[2]>maxw: lines.append(line); line=word
  else: line=cand
 if line: lines.append(line)
 return lines
m=json.loads((EP/'tts_manifest.json').read_text(encoding='utf-8'))
for p in m['parts']:
 text=clean(p.get('card_text') or p.get('spoken_text','')); im=Image.new('RGBA',(W,H),(0,0,0,0)); d=ImageDraw.Draw(im); d.rounded_rectangle(PANEL,radius=18,fill=(36,36,40,255),outline=(90,90,96,255),width=3); maxw=RIGHT-LEFT
 for size in range(52,23,-1):
  f=ImageFont.truetype(FONT,size); lines=wrap(d,text,f,maxw); lh=int(size*1.35)
  if len(lines)*lh<=BOTTOM-TOP: break
 y=TOP+(BOTTOM-TOP-len(lines)*lh)//2
 for line in lines: d.text((LEFT,y),line,font=f,fill=(220,224,228)); y+=lh
 if y>BOTTOM+2: raise RuntimeError(f'overflow part {p["part"]}')
 out=C/f'part_{p["part"]:02d}_qa.png'; im.save(out); p['card_path']=str(out); p['card_text']=text
(EP/'tts_manifest.json').write_text(json.dumps(m,indent=2,ensure_ascii=False),encoding='utf-8'); print('[CARDS]',len(m['parts']))
