import json,subprocess
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont
B=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories'); E=B/'episodes/episode_001'; T=E/'titles'; T.mkdir(exist_ok=True); voice=Path(r'F:/aaaaaVIBECODING/System Breakers/voice_refs/split_node_joe_williams.wav')
for i in range(1,6):
 d=json.loads((E/f'story_{i:02d}.json').read_text()); title=d['title']; display_title=title.lower(); (T/f'title_{i:02d}.txt').write_text(title,encoding='utf-8')
 wav=T/f'title_{i:02d}.wav'
 subprocess.run(['curl','-sS','--fail','-X','POST','http://127.0.0.1:8769/tts','-F',f'text=<{T/f"title_{i:02d}.txt"}','-F',f'voice_wav=@{voice}','-o',str(wav)],check=True,timeout=1200)
 im=Image.new('RGB',(2560,1440),(3,4,5)); px=im.load(); cx,cy=1280,720
 for y in range(1440):
  for x in range(2560):
   r=min(1,((x-cx)/(1280))**2+((y-cy)/(720))**2); v=int(15*(1-r)+2*r); px[x,y]=(v,v+1,v+2)
 d2=ImageDraw.Draw(im); f=ImageFont.truetype('C:/Windows/Fonts/arial.ttf',72); b=d2.textbbox((0,0),display_title,font=f); x=(2560-(b[2]-b[0]))//2; y=(1440-(b[3]-b[1]))//2
 d2.text((x-4,y),display_title,font=f,fill=(220,30,45)); d2.text((x+4,y),display_title,font=f,fill=(40,80,220)); d2.text((x,y),display_title,font=f,fill=(245,245,245)); im.save(T/f'title_{i:02d}.png')
 print('[TITLE]',i,title)
