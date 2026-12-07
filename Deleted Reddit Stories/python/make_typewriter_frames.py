from PIL import Image,ImageDraw,ImageFont
from pathlib import Path
import math, shutil
out=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/episodes/title_typewriter_frames'); out.mkdir(exist_ok=True)
W,H=2560,1440; text='Anyone here in the market for skin?'; font=ImageFont.truetype('C:/Windows/Fonts/arial.ttf',82)
for i in range(72):
 im=Image.new('RGB',(W,H),(3,4,5)); d=ImageDraw.Draw(im); n=min(len(text),round(len(text)*min(1,i/48)))
 s=text[:n]; b=d.textbbox((0,0),s,font=font); x=(W-(b[2]-b[0]))//2; y=(H-(b[3]-b[1]))//2
 d.text((x-4,y),s,font=font,fill=(220,30,45)); d.text((x+4,y),s,font=font,fill=(40,80,220)); d.text((x,y),s,font=font,fill=(245,245,245))
 im.save(out/f'{i:04d}.png')
print(out)
