"""Render Deleted Reddit Stories titles directly with FFmpeg drawtext.
No PNG title cards are used. Characters are revealed with per-character enable
windows; the caller supplies title TTS, click SFX, and boom SFX for the mix.
"""
import argparse, json, shlex, subprocess
from pathlib import Path

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE

def wrap_title(text, max_chars=28):
    words=text.split(); best=None
    for i in range(1,len(words)):
        a=' '.join(words[:i]); b=' '.join(words[i:])
        if len(a)<=max_chars and len(b)<=max_chars:
            score=abs(len(a)-len(b))
            if best is None or score<best[0]: best=(score,a,b)
    if best: return best[1],best[2]
    mid=max(1,len(words)//2); return ' '.join(words[:mid]),' '.join(words[mid:])

def render(title, out, tts, click, boom, font='C:/Windows/Fonts/arialbd.ttf', fps=24):
    l1,l2=wrap_title(title); reveal=max(0.05, min(2.8, len(l1+l2)*0.055)); total=max(3.0,reveal+0.6)
    filters=[f'color=c=0x030405:s=2560x1440:r={fps}:d={total:.3f}[base]']; cur='base'; visible=0
    for line,y in ((l1,650),(l2,780)):
        for ch in line:
            if ch==' ': continue
            start=visible*0.055; end=max(start+0.03,reveal+0.3); nxt=f'c{visible}'
            filters.append(f'[{cur}]drawtext=fontfile={font}:text={shlex.quote(ch)}:fontsize=86:fontcolor=white:borderw=2:bordercolor=0xAA1420:fix_bounds=true:x=(w-text_w)/2:y={y}:enable=between(t\\,{start:.3f}\\,{end:.3f})[{nxt}]'); cur=nxt; visible+=1
    fc=';'.join(filters)+f';[{cur}]format=yuv420p[v];[1:a]aloop=loop=-1:size=2e+09,volume=0.7,atrim=0:{total:.3f}[clicks];[2:a]volume=1[boom];[0:a]aresample=48000[tts];[tts][clicks][boom]amix=inputs=3:duration=first:dropout_transition=0[a]'
    cmd=[FFMPEG,'-y','-v','error','-i',str(tts),'-i',str(click),'-i',str(boom),'-filter_complex',fc,'-map','[v]','-map','[a]','-r',str(fps),'-c:v','hevc_nvenc','-preset','p7','-rc','vbr','-cq','28','-b:v','0','-c:a','aac','-b:a','192k','-shortest',str(out)]
    subprocess.run(cmd,check=True)
    Path(out).with_suffix('.json').write_text(json.dumps({'title':title,'lines':[l1,l2],'visible_characters':visible,'renderer':'ffmpeg-drawtext','tts':str(tts),'click_sfx':str(click),'boom_sfx':str(boom)},indent=2),encoding='utf-8')

if __name__=='__main__':
    ap=argparse.ArgumentParser(); ap.add_argument('title'); ap.add_argument('output',type=Path); ap.add_argument('--tts',required=True,type=Path); ap.add_argument('--click',required=True,type=Path); ap.add_argument('--boom',required=True,type=Path); a=ap.parse_args(); render(a.title,a.output,a.tts,a.click,a.boom)
