from PIL import Image, ImageDraw, ImageFont, ImageFilter
from pathlib import Path
import math
W,H=2560,1440
im=Image.new('RGB',(W,H)); px=im.load()
# Very subtle charcoal radial glow, matching the supplied title-card reference.
for y in range(H):
  for x in range(W):
    dx=(x-W/2)/(W/2); dy=(y-H/2)/(H/2); r=min(1.0,math.sqrt(dx*dx+dy*dy))
    v=int(15*(1-r)+2*r); px[x,y]=(v,v+1,v+2)
lay=Image.new('RGBA',(W,H),(0,0,0,0)); d=ImageDraw.Draw(lay)
text='Anyone here in the market for skin?'
font=ImageFont.truetype('C:/Windows/Fonts/arial.ttf',82)
b=d.textbbox((0,0),text,font=font); x=(W-(b[2]-b[0]))//2; y=(H-(b[3]-b[1]))//2
# restrained CRT fringe, then clean white face.
for ox,col in [(-5,(255,40,55,150)),(5,(35,90,255,140))]:
 d.text((x+ox,y),text,font=font,fill=col)
d.text((x,y),text,font=font,fill=(245,245,245,255))
im=Image.alpha_composite(im.convert('RGBA'),lay).convert('RGB')
out=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/episodes/test_story_title_card_reference_style.png'); im.save(out,quality=95); print(out,im.size)
