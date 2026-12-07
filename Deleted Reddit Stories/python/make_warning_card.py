from PIL import Image,ImageDraw,ImageFont
from pathlib import Path
E=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/episodes/episode_001'); text=E.joinpath('warning.txt').read_text().strip(); im=Image.new('RGB',(2560,1440),(5,5,6)); d=ImageDraw.Draw(im); f=ImageFont.truetype('C:/Windows/Fonts/arial.ttf',72); b=d.textbbox((0,0),text,font=f); d.text(((2560-(b[2]-b[0]))//2,(1440-(b[3]-b[1]))//2),text,font=f,fill='white'); im.save(E/'warning.png')
