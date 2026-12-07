import json,subprocess,shutil
from pathlib import Path
from PIL import Image,ImageDraw,ImageFont

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE
B=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories'); E=B/'episodes/episode_004'; OUT=E/'story_full'; OUT.mkdir(exist_ok=True); TMP=E/'story_full_tmp'; TMP.mkdir(exist_ok=True)
bgs={1:'cabin in the woods.mp4',2:'snow winter street lamp light eerie.mp4',3:'ocean waves.mp4',4:'shadow man silhouette black smoke.mp4',5:'rain on a window close up.mp4'}
m=json.loads((E/'tts_manifest.json').read_text()); titles=json.loads((E/'title_and_intro_manifest.json').read_text())['titles']
font=ImageFont.truetype('C:/Windows/Fonts/arialbd.ttf',96)
def run(c): subprocess.run(c,check=True,timeout=1800)
for s in range(1,6):
 parts=[p for p in m['parts'] if int(p['story'])==s]; seg=[]
 title=titles[s-1]['title']; ti=TMP/f'title_{s}.png'; im=Image.new('RGB',(2560,1440),(12,12,18)); d=ImageDraw.Draw(im); box=d.textbbox((0,0),title,font=font); d.text(((2560-(box[2]-box[0]))//2,650),title,font=font,fill='white'); im.save(ti)
 titlewav=E/'title_tts'/f'story_{s:02d}.wav'; aud=TMP/f's{ s }_audio.txt'; aud.write_text('\n'.join("file '"+str(p['tts_path']).replace("'","'\\''")+"'" for p in parts),encoding='utf-8'); joined=TMP/f'story_{s}_audio.wav'; run([FFMPEG,'-y','-v','error','-f','concat','-safe','0','-i',str(aud),'-c:a','pcm_s16le',str(joined)])
 # card segments use each adaptive card once, duration equals its mapped TTS parts
 groups=[]
 for gid in sorted({p['card_group'] for p in parts}):
  ps=[p for p in parts if p['card_group']==gid]; groups.append((ps[0]['card_path'],sum(float(p['duration']) for p in ps),ps))
 base=B/'assets/backgrounds'/bgs[s]; inputs=[FFMPEG,'-y','-v','error','-stream_loop','-1','-i',str(base),'-loop','1','-i',str(ti)]
 filt='[0:v]scale=2560:1440:force_original_aspect_ratio=increase,crop=2560:1440[bg];[1:v]format=rgba[t];[bg][t]overlay=0:0[v]'; titleout=TMP/f'title_{s}.mp4'; run(inputs+['-i',str(titlewav),'-filter_complex',filt,'-map','[v]','-map','2:a','-t',str(float(titles[s-1]['duration'])),'-c:v','hevc_nvenc','-preset','p1','-b:v','8M','-c:a','aac','-shortest',str(titleout)])
 for i,(card,dur,ps) in enumerate(groups):
  o=TMP/f's{s}_g{i}.mp4'; ga=TMP/f's{s}_g{i}.txt'; ga.write_text('\n'.join("file '"+str(p['tts_path']).replace("'","'\\''")+"'" for p in ps),encoding='utf-8'); wav=TMP/f's{s}_g{i}.wav'; run([FFMPEG,'-y','-v','error','-f','concat','-safe','0','-i',str(ga),'-c:a','pcm_s16le',str(wav)]); run([FFMPEG,'-y','-v','error','-stream_loop','-1','-i',str(base),'-i',card,'-i',str(wav),'-filter_complex','[0:v]scale=2560:1440:force_original_aspect_ratio=increase,crop=2560:1440[bg];[1:v]format=rgba[c];[bg][c]overlay=0:0[v]','-map','[v]','-map','2:a','-t',str(dur),'-c:v','hevc_nvenc','-preset','p1','-b:v','8M','-c:a','aac','-shortest',str(o)])
  seg.append(o)
 allseg=[titleout]+seg; fl=TMP/f's{s}_list.txt'; fl.write_text('\n'.join("file '"+str(x).replace("'","'\\''")+"'" for x in allseg),encoding='utf-8'); final=OUT/f'story_{s:02d}.mp4'; run([FFMPEG,'-y','-v','error','-f','concat','-safe','0','-i',str(fl),'-c','copy',str(final)]); print('[STORY]',s,final,flush=True)
print('[DONE] 5 full story assets')