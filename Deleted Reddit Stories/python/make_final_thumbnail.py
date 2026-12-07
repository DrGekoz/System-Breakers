from PIL import Image,ImageDraw,ImageFont,ImageFilter
from pathlib import Path
import random
E=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/episodes/episode_001'); im=Image.new('RGB',(1280,720),(18,20,21)); d=ImageDraw.Draw(im)
for x in range(1280):
 for y in range(720):
  v=int(18+28*(1-y/720)); im.putpixel((x,y),(v+8,v+7,v+4))
sh=Image.new('RGBA',im.size,(0,0,0,0)); sd=ImageDraw.Draw(sh); sd.ellipse((730,90,1160,650),fill=(3,3,4,230)); sd.ellipse((795,180,850,235),fill=(210,205,180,180)); sd.ellipse((1000,180,1055,235),fill=(210,205,180,180)); im=Image.alpha_composite(im.convert('RGBA'),sh.filter(ImageFilter.GaussianBlur(8))); d=ImageDraw.Draw(im); f=ImageFont.truetype('C:/Windows/Fonts/impact.ttf',58); y=90
for line in 'THE LOST CHANNEL\nTHAT BROADCASTS\nMY REGRETS'.split('\n'): d.text((60,y),line,font=f,fill='white',stroke_width=3,stroke_fill=(20,20,20)); y+=70
d.ellipse((56,580,130,654),fill='white'); d.ellipse((72,596,90,614),fill=(25,25,25)); d.ellipse((98,596,116,614),fill=(25,25,25)); d.arc((73,600,115,635),0,180,fill=(25,25,25),width=4)
for _ in range(18000):
 x=random.randrange(1280); y=random.randrange(720); c=random.randrange(40,180); d.point((x,y),fill=(c,c,c,random.randrange(20,80)))
out=E/'thumbnail.png'; im.convert('RGB').save(out,quality=95); print(out)
