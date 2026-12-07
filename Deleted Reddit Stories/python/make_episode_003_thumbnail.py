from PIL import Image,ImageDraw,ImageFont,ImageFilter
from pathlib import Path
B=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories'); E=B/'episodes/episode_003'; t=B/'assets/thumbnail_templates/reddit-card-template.png'; im=Image.open(t).convert('RGBA'); logo=Image.open(B/'cache/reddit-logo.png').convert('RGBA').resize((112,112)); im.alpha_composite(logo,(396,168)); text='THE FOG\nWAS BREATHING'; font=ImageFont.truetype('C:/Windows/Fonts/impact.ttf',92); d=ImageDraw.Draw(im); layer=Image.new('RGBA',im.size,(0,0,0,0)); ld=ImageDraw.Draw(layer); y=340
for line in text.splitlines():
 x=345+(1025-ld.textbbox((0,0),line,font=font)[2])//2
 for r,a in [(18,170),(10,220),(4,255)]:
  g=Image.new('RGBA',im.size,(0,0,0,0)); gd=ImageDraw.Draw(g); gd.text((x,y),line,font=font,fill=(255,0,0,a),stroke_width=5,stroke_fill=(255,0,0,a)); layer.alpha_composite(g.filter(ImageFilter.GaussianBlur(r)))
 ld.text((x,y),line,font=font,fill='white',stroke_width=3,stroke_fill=(120,0,0,255)); y+=100
im.alpha_composite(layer); out=E/'thumbnail.png'; im.convert('RGB').save(out,quality=95); print(out)
