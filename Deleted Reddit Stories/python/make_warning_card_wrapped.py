from PIL import Image,ImageDraw,ImageFont
from pathlib import Path
E=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/episodes/episode_001'); text=E.joinpath('warning.txt').read_text().strip(); im=Image.new('RGB',(2560,1440),(5,5,6)); d=ImageDraw.Draw(im); f=ImageFont.truetype('C:/Windows/Fonts/arial.ttf',64); words=text.split(); lines=[]; cur=''
for w in words:
 t=(cur+' '+w).strip()
 if d.textbbox((0,0),t,font=f)[2] <= 1900: cur=t
 else: lines.append(cur); cur=w
lines.append(cur); gap=25; heights=[d.textbbox((0,0),x,font=f)[3] for x in lines]; y=(1440-(sum(heights)+gap*(len(lines)-1)))//2
for line,h in zip(lines,heights):
 b=d.textbbox((0,0),line,font=f); d.text(((2560-(b[2]-b[0]))//2,y),line,font=f,fill='white'); y+=h+gap
im.save(E/'warning.png'); print(lines)
