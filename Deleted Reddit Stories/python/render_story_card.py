from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
import re

BASE=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories')
text=(BASE/'episodes/test_story_part_01.txt').read_text(encoding='utf-8').strip()
paras=[p.strip().replace('\n',' ') for p in re.split(r'\n\s*\n',text) if p.strip()]
W,H=2560,1440
im=Image.new('RGBA',(W,H),(0,0,0,0)); d=ImageDraw.Draw(im)
card=(622,220,1938,1220); d.rectangle(card,fill=(36,36,36,255))
def font(sz,b=False): return ImageFont.truetype('/Windows/Fonts/arialbd.ttf' if b else '/Windows/Fonts/arial.ttf',sz)
def wrap(s,f,maxw):
    out=[]; line=''
    for word in s.split():
        test=(line+' '+word).strip()
        if d.textbbox((0,0),test,font=f)[2] <= maxw: line=test
        else:
            if line: out.append(line)
            line=word
    if line: out.append(line)
    return out

d.text((700,300),'r/nosleep',font=font(30),fill=(118,168,91))
d.text((700,350),'[deleted] · posted 9 years ago',font=font(27),fill=(146,152,158))
body=font(30); y=445; maxw=1100
for para in paras:
    for line in wrap(para,body,maxw):
        d.text((700,y),line,font=body,fill=(213,217,220)); y += 45
    y += 22
assert y <= 1180, (y, len(text))
out=BASE/'episodes/test_story_part_01.png'; im.save(out)
print(out, im.size, 'chars=',len(text),'paras=',len(paras),'bottom=',y)
