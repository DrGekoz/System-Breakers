import json,re
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont
B=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories'); E=B/'episodes/episode_003'; C=E/'cards'; C.mkdir(exist_ok=True)
W,H=2560,1440; reg=B/'assets/thumbnail_templates/reddit-card-template.png'; logo=B/'cache/reddit-logo.png'
fontp='C:/Windows/Fonts/arial.ttf'; boldp='C:/Windows/Fonts/arialbd.ttf'
def tokens(text):
 out=[]; bold=False
 for part in re.split(r'(\*\*)',text):
  if part=='**': bold=not bold
  elif part: out.append((part,bold))
 return out
def layout(text,size,maxw):
 f=ImageFont.truetype(fontp,size); bf=ImageFont.truetype(boldp,size); lines=[]; cur=[]; width=0
 for raw,b in tokens(text):
  for word in raw.split(' '):
   if not word: continue
   ff=bf if b else f; ww=ff.getlength(word+' ')
   if cur and width+ww>maxw: lines.append(cur); cur=[]; width=0
   cur.append((word,b)); width+=ww
 if cur: lines.append(cur)
 return lines,f,bf
def draw_lines(d,lines,x,y,f,bf,lh,fill=(220,224,228)):
 for line in lines:
  xx=x
  for word,b in line:
   ff=bf if b else f; d.text((xx,y),word,font=ff,fill=fill); xx+=ff.getlength(word+' ')
  y+=lh
 return y
def make_rich_card(text,out,reddit=False):
 if reddit:
  im=Image.open(reg).convert('RGBA').resize((W,H),Image.Resampling.LANCZOS); im.alpha_composite(Image.open(logo).convert('RGBA').resize((88,88)),(295,235)); d=ImageDraw.Draw(im); maxw=1450; x=575; top=520; bottom=930
 else:
  im=Image.new('RGBA',(W,H),(12,13,16,255)); d=ImageDraw.Draw(im); maxw=1720; x=420; top=0; bottom=0
 chosen=None
 for size in range(48 if reddit else 42,17,-1):
  lines,f,bf=layout(text,size,maxw); lh=int(size*1.45); need=len(lines)*lh+30
  if reddit and need<=bottom-top: chosen=(lines,f,bf,lh); break
  if not reddit:
   panel_h=min(1220,max(260,need+130)); chosen=(lines,f,bf,lh,panel_h); break
 if reddit:
  lines,f,bf,lh=chosen; y=top+(bottom-top-len(lines)*lh)//2; draw_lines(d,lines,x,y,f,bf,lh)
 else:
  lines,f,bf,lh,panel_h=chosen; y0=(H-panel_h)//2; d.rounded_rectangle((330,y0,2230,y0+panel_h),radius=18,fill=(36,36,40,245),outline=(90,90,98,230),width=3); y=y0+(panel_h-len(lines)*lh)//2; draw_lines(d,lines,x,y,f,bf,lh)
 im.convert('RGB').save(out,quality=95)
m=json.loads((E/'tts_manifest.json').read_text())
for p in m['parts']:
 story=json.loads((E/f'story_{p["story"]:02d}.json').read_text()); text='\n\n'.join(story['card_paragraphs'][p['paragraph_start']:p['paragraph_end']+1]); p['card_text']=text; make_rich_card(text,C/f'part_{p["part"]:03d}.png',reddit=(p['paragraph_start']==0)); p['card_path']=str(C/f'part_{p["part"]:03d}.png')
(E/'tts_manifest.json').write_text(json.dumps(m,indent=2),encoding='utf-8'); print('[CARDS REDONE]',len(m['parts']))
