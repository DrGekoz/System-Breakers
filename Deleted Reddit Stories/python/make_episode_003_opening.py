from PIL import Image,ImageDraw,ImageFont
from pathlib import Path
import subprocess,json

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE
E=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/episodes/episode_003'); warning='WARNING: This video contains fictional horror, disturbing themes, and brief slight gore. Viewer discretion is advised.'; (E/'warning.txt').write_text(warning)
im=Image.new('RGB',(2560,1440),(5,5,6)); d=ImageDraw.Draw(im); f=ImageFont.truetype('C:/Windows/Fonts/arial.ttf',64); words=warning.split(); lines=[]; cur=''
for w in words:
 if d.textbbox((0,0),cur+' '+w,font=f)[2]>2100: lines.append(cur); cur=w
 else: cur=(cur+' '+w).strip()
lines.append(cur); y=(1440-len(lines)*90)//2
for line in lines: d.text(((2560-d.textbbox((0,0),line,font=f)[2])//2,y),line,font=f,fill='white'); y+=90
im.save(E/'warning.png'); subprocess.run([FFMPEG,'-y','-v','error','-loop','1','-i',str(E/'warning.png'),'-t','8','-c:v','hevc_nvenc','-preset','p1','-b:v','8M','-an',str(E/'warning_video.mp4')],check=True)
T=E/'titles'; T.mkdir(exist_ok=True)
for i in range(1,6):
 title=json.loads((E/f'story_{i:02d}.json').read_text())['title']; out=T/f'clip_{i:02d}.mp4';
 subprocess.run([FFMPEG,'-y','-v','error','-f','lavfi','-i','color=c=black:s=2560x1440:r=30','-t','5','-vf',f"drawtext=fontfile='C\\:/Windows/Fonts/arialbd.ttf':text='{title.replace(chr(39),chr(92)+chr(39))}':fontcolor=white:fontsize=64:x=(w-text_w)/2:y=(h-text_h)/2",'-c:v','hevc_nvenc','-preset','p1','-b:v','8M','-an',str(out)],check=True)
print('[DONE] warning and title cards')
