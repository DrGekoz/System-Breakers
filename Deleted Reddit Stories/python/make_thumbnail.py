from PIL import Image, ImageDraw, ImageFont, ImageFilter
from pathlib import Path
import math

base=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories')
template=Image.open(base/'assets/thumbnail_templates/reddit-card-template.png').convert('RGBA')
W,H=template.size
# Reddit logo in the blank avatar circle identified from template analysis.
logo=Image.open(base/'cache/reddit-logo.png').convert('RGBA').resize((112,112),Image.Resampling.LANCZOS)
# Preserve logo transparency and place over the avatar placeholder.
template.alpha_composite(logo,(396,168))

text='THE DOOR WAS LOCKED\nFROM THE INSIDE'
font_path='C:/Windows/Fonts/impact.ttf'
if not Path(font_path).exists(): font_path='C:/Windows/Fonts/arialbd.ttf'
font=ImageFont.truetype(font_path,92)
# Text box: centered within the analyzed blank content area, horizontal (no extra rotation).
box=(345,315,1370,620)
layer=Image.new('RGBA',(W,H),(0,0,0,0)); d=ImageDraw.Draw(layer)
lines=text.splitlines(); widths=[d.textbbox((0,0),x,font=font)[2] for x in lines]
line_h=100; total=line_h*len(lines)
y=box[1]+(box[3]-box[1]-total)//2
# Red glow, then crisp white foreground.
for xline in lines:
    tw=d.textbbox((0,0),xline,font=font)[2]
    x=box[0]+(box[2]-box[0]-tw)//2
    for r,a in [(18,170),(10,220),(4,255)]:
        glow=Image.new('RGBA',(W,H),(0,0,0,0)); gd=ImageDraw.Draw(glow)
        gd.text((x,y),xline,font=font,fill=(255,0,0,a),stroke_width=5,stroke_fill=(255,0,0,a))
        glow=glow.filter(ImageFilter.GaussianBlur(r)); layer.alpha_composite(glow)
    d.text((x,y),xline,font=font,fill='white',stroke_width=3,stroke_fill=(120,0,0,255))
    y+=line_h
template.alpha_composite(layer)
out=base/'episodes/test_thumbnail_reddit_logo_text.png'; template.convert('RGB').save(out,quality=95)
print(out, template.size)
