from pathlib import Path
import json,re
from PIL import Image,ImageDraw,ImageFont
BASE=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories'); EP=BASE/'episodes/episode_001'; CARDS=EP/'cards'; CARDS.mkdir(exist_ok=True)
W,H=2560,1440
manifest=json.loads((EP/'tts_manifest.json').read_text())
font_path='C:/Windows/Fonts/arial.ttf'
def wrap(draw,s,font,maxw):
 out=[]; line=''
 for w in s.split():
  t=(line+' '+w).strip()
  if draw.textbbox((0,0),t,font=font)[2]<=maxw: line=t
  else:
   if line: out.append(line)
   line=w
 if line: out.append(line)
 return out
for p in manifest['parts']:
 im=Image.new('RGBA',(W,H),(0,0,0,0)); d=ImageDraw.Draw(im); d.rectangle((622,220,1938,1220),fill=(36,36,36,255))
 y=300
 if p['story']==1 and p['paragraph_start']==0:
  d.text((700,y),'r/nosleep',font=ImageFont.truetype('C:/Windows/Fonts/arial.ttf',30),fill=(118,168,91)); y+=50
  d.text((700,y),'[deleted] · posted 9 years ago',font=ImageFont.truetype('C:/Windows/Fonts/arial.ttf',27),fill=(146,152,158)); y+=95
 maxw=1100; body_paras=p['spoken_text'].split('\n\n')
 for size in range(30,13,-1):
  f=ImageFont.truetype(font_path,size); lh=int(size*1.45); yy=y
  for para in body_paras:
   yy += len(wrap(d,para,f,maxw))*lh + int(size*.7)
  if yy <= 1190: break
 if yy>1190: raise RuntimeError(f'card overflow part {p["part"]}: {yy}')
 y0=y
 for para in body_paras:
  for line in wrap(d,para.lower(),f,maxw): d.text((700,y0),line,font=f,fill=(213,217,220)); y0+=lh
  y0+=int(size*.7)
 p['font_size']=size
 out=CARDS/f'part_{p["part"]:02d}.png'; im.save(out); p['card_path']=str(out)
(EP/'tts_manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
print('[CARDS]',len(manifest['parts']))
