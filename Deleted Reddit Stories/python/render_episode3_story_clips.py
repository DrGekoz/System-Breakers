raise SystemExit("Deprecated: story clips are not generated. Use direct_render_episode_003.py final render.")
import json, subprocess, os
from pathlib import Path

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE
BASE=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories')
EP=BASE/'episodes/episode_003'; OUT=EP/'story_clips'; OUT.mkdir(exist_ok=True)
BGS={1:'woman getting scared freaked out hands pushing the wall and the wall stretching or something.mp4',2:'giant shadow man emerges from the fog.mp4',3:'dolly sideways flickering lights staircase stairs asylum school or something.mp4',4:'tangled wires hacking hacker.mp4',5:'shadow man silhouette black smoke.mp4'}
m=json.loads((EP/'tts_manifest.json').read_text(encoding='utf-8')); parts=m['parts']
last={s:max(p['part'] for p in parts if p['story']==s) for s in range(1,6)}
for n,p in enumerate(parts,1):
    out=OUT/f'part_{p["part"]:04d}.mp4'
    if out.exists() and out.stat().st_size>10000: continue
    bg=BASE/'assets/backgrounds'/BGS[p['story']]; card=BASE/p['card_path'] if not Path(p['card_path']).is_absolute() else Path(p['card_path'])
    if not card.exists(): card=EP/'cards'/Path(p['card_path']).name
    wav=Path(p['tts_path']); dur=float(p['duration']); fade=''
    if p['paragraph_start']==0: fade+=',fade=t=in:st=0:d=1'
    if p['part']==last[p['story']]: fade+=f',fade=t=out:st={max(0,dur-1):.3f}:d=1'
    filt=f'[0:v]scale=2560:1440:force_original_aspect_ratio=increase,crop=2560:1440{fade}[bg];[1:v]format=rgba[card];[bg][card]overlay=0:0:format=auto[v]'
    cmd=[FFMPEG,'-y','-v','error','-stream_loop','-1','-i',str(bg),'-loop','1','-i',str(card),'-i',str(wav),'-filter_complex',filt,'-map','[v]','-map','2:a','-t',f'{dur:.3f}','-c:v','hevc_nvenc','-preset','p1','-b:v','8M','-c:a','aac','-b:a','192k','-ar','48000','-shortest',str(out)]
    subprocess.run(cmd,check=True,timeout=900)
    if p['part']%25==0: print(f'[CLIPS] {p["part"]}/{len(parts)}',flush=True)
for s in range(1,6):
    listing=EP/f'story_{s:02d}_clips.txt'; rows=[]
    for p in parts:
        if p['story']==s:
            clip=OUT/f"part_{p['part']:04d}.mp4"
            rows.append("file '"+clip.as_posix()+"'")
    listing.write_text('\n'.join(rows),encoding='utf-8')
    out=EP/f'story_{s:02d}_full.mp4'
    subprocess.run([FFMPEG,'-y','-v','error','-f','concat','-safe','0','-i',str(listing),'-c','copy','-movflags','+faststart',str(out)],check=True)
print('[DONE] story clips and five story videos')
