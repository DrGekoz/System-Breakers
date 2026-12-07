import json
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont
B=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories'); E=B/'episodes/episode_004'; C=E/'cards'; C.mkdir(exist_ok=True)
W,H=2560,1440; fontp='C:/Windows/Fonts/arial.ttf'; boldp='C:/Windows/Fonts/arialbd.ttf'
font=ImageFont.truetype(fontp,42); small=ImageFont.truetype(fontp,30); titlef=ImageFont.truetype(boldp,48)
stories={i:json.loads((E/f'story_{i:02d}.json').read_text(encoding='utf-8')) for i in range(1,6)}
def wrap(d,text,f,maxw):
 out=[]; line=''
 for w in text.split():
  q=(line+' '+w).strip()
  if d.textbbox((0,0),q,font=f)[2]<=maxw: line=q
  else:
   if line: out.append(line)
   line=w
 if line: out.append(line)
 return out
m=json.loads((E/'tts_manifest.json').read_text(encoding='utf-8'))
for p in m['parts']:
 im=Image.new('RGBA',(W,H),(0,0,0,0)); d=ImageDraw.Draw(im); d.rectangle((500,160,2060,1280),fill=(32,32,32,245),outline=(95,95,95,255),width=3)
 s=stories[p['story']]; y=235
 if p['paragraph_index']==0 and p['sentence_index']==1:
  d.text((610,y),f"r/{s['subreddit']}",font=titlef,fill=(140,195,120)); y+=70
  d.text((610,y),f"u/{s['author']}",font=small,fill=(165,165,165)); y+=55
  d.text((610,y),s['title'],font=titlef,fill=(240,240,240)); y+=100
 text=p['spoken_text']; lines=wrap(d,text,font,1320); y=max(y,640-len(lines)*28)
 for line in lines: d.text((610,y),line,font=font,fill=(225,225,225)); y+=58
 out=C/f'part_{p["part"]:04d}.png'; im.save(out); p['card_path']=str(out); p['card_text']=text
(E/'tts_manifest.json').write_text(json.dumps(m,ensure_ascii=False,indent=2),encoding='utf-8'); print('CARDS',len(m['parts']))