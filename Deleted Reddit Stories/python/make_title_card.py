from PIL import Image,ImageDraw,ImageFont,ImageFilter
from pathlib import Path
p=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/episodes')
W,H=2560,1440; im=Image.new('RGB',(W,H),'black');
font=ImageFont.truetype('C:/Windows/Fonts/impact.ttf',150); text='THE DOOR WAS LOCKED FROM THE INSIDE'
lay=Image.new('RGBA',(W,H),(0,0,0,0)); d=ImageDraw.Draw(lay); b=d.textbbox((0,0),text,font=font); x=(W-(b[2]-b[0]))//2; y=(H-(b[3]-b[1]))//2
for off,col,a in [((-10,0),(255,0,0),210),((10,0),(0,90,255),170)]: d.text((x+off[0],y),text,font=font,fill=(*col,a),stroke_width=5,stroke_fill=(*col,a))
lay=lay.filter(ImageFilter.GaussianBlur(10)); im=Image.alpha_composite(im.convert('RGBA'),lay); d=ImageDraw.Draw(im); d.text((x,y),text,font=font,fill='white',stroke_width=4,stroke_fill=(120,0,0,255))
out=p/'test_story_title_card_crt.png'; im.convert('RGB').save(out,quality=95); print(out)
