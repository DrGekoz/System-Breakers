"""Universal FFmpeg renderer for Deleted Reddit Stories titles and warnings."""
import argparse, subprocess
from pathlib import Path

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE

def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--text',required=True); ap.add_argument('--tts',required=True)
    ap.add_argument('--click',required=True); ap.add_argument('--boom',required=True)
    ap.add_argument('--out',required=True); ap.add_argument('--seconds-per-char',type=float,default=.055)
    a=ap.parse_args(); text=a.text.replace('\r','').replace('\n',' ').strip()
    words=text.split(); lines=[]; cur=''
    for word in words:
        if len(cur)+len(word)+1>52 and cur: lines.append(cur); cur=word
        else: cur=(cur+' '+word).strip()
    if cur: lines.append(cur)
    lines=lines[:2]
    flat=' '.join(lines); visible=sum(c!=' ' for c in flat)
    reveal=max(2.2,visible*a.seconds_per_char+0.25); fade=reveal+0.4
    out=Path(a.out); td=out.with_suffix('.title_stages'); td.mkdir(exist_ok=True)
    font='C\\:/Windows/Fonts/arial.ttf'
    # Cumulative textfile stages preserve font kerning and punctuation. Each
    # stage replaces the previous complete text, rather than positioning chars.
    stages=[]; n=0; current=''
    for c in flat:
        current+=c
        if c!=' ':
            n+=1; f=td/f'{n:03d}.txt'; f.write_text(current,encoding='utf-8'); stages.append((n,f))
    vf='[0:v]format=rgba,vignette=PI/4,'
    for j,(n,f) in enumerate(stages):
        tf=str(f).replace('\\','/').replace(':','\\:'); start=(n-1)*a.seconds_per_char
        end=(n*a.seconds_per_char) if j < len(stages)-1 else fade
        gate=f"between(t,{start:.3f},{end:.3f})" if j < len(stages)-1 else f"gte(t,{start:.3f})"
        vf+=f"drawtext=fontfile='{font}':textfile='{tf}':x=(w-text_w)/2:y=(h-text_h)/2:fontsize=86:fontcolor=0xeeeeee:borderw=2:bordercolor=0x111111:enable='{gate}',"
    vf+=f'fade=t=out:st={fade:.3f}:d=0.35,format=yuv420p[v]'
    tts_duration=float(subprocess.check_output([FFPROBE,'-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',a.tts],text=True).strip())
    total=max(fade+0.35,tts_duration+0.05)
    inputs=['-f','lavfi','-t',f'{total:.3f}','-i','color=c=0x242424:s=2560x1440:r=30','-i',a.tts,'-i',a.click,'-i',a.boom]
    filters=[vf]
    filters.append(f'[2:a]asplit={visible}'+''.join(f'[s{i}]' for i in range(visible)))
    labels=[]
    for i in range(visible):
        filters.append(f'[s{i}]adelay={int(i*a.seconds_per_char*1000)}:all=1,volume=0.20[c{i}]'); labels.append(f'[c{i}]')
    filters.append(f'[1:a]aresample=48000,adelay=0:all=1[tts];[3:a]aresample=48000,adelay={int(reveal*1000)}:all=1,volume=0.45[boom]')
    filters.append('[tts][boom]'+''.join(labels)+f'amix=inputs={2+visible}:duration=longest:normalize=0,aresample=48000,alimiter=limit=0.98[a]')
    cmd=[FFMPEG,'-y','-v','error',*inputs,'-filter_complex',';'.join(filters),'-map','[v]','-map','[a]','-c:v','hevc_nvenc','-preset','p7','-rc','vbr','-cq','28','-b:v','0','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-ar','48000','-movflags','+faststart',str(out)]
    script=out.with_suffix('.filter_complex.txt'); script.write_text(';'.join(filters),encoding='utf-8')
    cmd=[FFMPEG,'-y','-v','error',*inputs,'-filter_complex_script',str(script),'-map','[v]','-map','[a]','-c:v','hevc_nvenc','-preset','p7','-rc','vbr','-cq','28','-b:v','0','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-ar','48000','-movflags','+faststart',str(out)]
    subprocess.run(cmd,check=True); print('[TITLE]',out,'clicks',visible,'click_db',-14,'boom_db',-7)
if __name__=='__main__': main()
