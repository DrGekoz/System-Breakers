import json, subprocess
from pathlib import Path

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE

B = Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories')
E = B / 'episodes/episode_001'
M = json.loads((E/'tts_manifest.json').read_text())
OUT = E/'rerendered_segments'
OUT.mkdir(exist_ok=True)

# Rebuild every story visual from the existing card PNG and TTS WAV assets.
bgs = {
  1:'cabin in the woods.mp4',
  2:'asylum patient standing creepy dolly forward glitching vcr effect.mp4',
  3:'tangled wires hacking hacker.mp4',
  4:'hallway dolly forwards of a school asylum hospital retirement home or something.mp4',
  5:'shadow man silhouette black smoke.mp4',
}
last = {s:max(p['part'] for p in M['parts'] if p['story']==s) for s in range(1,6)}
parts=[]
for p in M['parts']:
    n=p['part']; out=OUT/f'story_{n:02d}.mp4'; dur=float(p['duration'])
    bg=B/'assets/backgrounds'/bgs[p['story']]
    fade=''
    if p['paragraph_start']==0: fade += ',fade=t=in:st=0:d=5'
    if n==last[p['story']]: fade += f',fade=t=out:st={max(0,dur-5):.3f}:d=5'
    vf=f'[0:v]scale=2560:1440:force_original_aspect_ratio=increase,crop=2560:1440{fade},fps=24,setpts=PTS-STARTPTS[bg];[1:v]format=rgba[card];[bg][card]overlay=0:0:format=auto,fps=24,setpts=PTS-STARTPTS[v]'
    cmd=[FFMPEG,'-y','-v','error','-stream_loop','-1','-i',str(bg),'-loop','1','-i',str(p['card_path']),'-i',str(p['tts_path']),'-filter_complex',vf,'-map','[v]','-map','2:a:0','-t',f'{dur:.3f}','-fps_mode','cfr','-c:v','hevc_nvenc','-preset','p5','-tune','hq','-rc','vbr','-cq','18','-b:v','0','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-ar','48000','-af','aresample=async=1:first_pts=0','-shortest',str(out)]
    print('[STORY]',n,flush=True); subprocess.run(cmd,check=True,timeout=1200); parts.append(out)

# Existing intro/title/warning clips are already generated from the approved text/audio assets.
seq=[B/'rendered_video/Deleted_Reddit_Stories_Intro_1440p.mp4', E/'warning_clip.mp4']
for i in range(1,6):
    seq += [E/'titles'/f'clip_{i:02d}.mp4']
    seq += [OUT/f'story_{n:02d}.mp4' for n in range((i-1)*4+1,i*4+1)]

# Normalize timestamps before concat. This is the critical fix: the previous pass
# concatenated source files with inherited non-zero/VFR timestamps, then remuxed them.
ins=[]; vf=[]; af=[]
for i,p in enumerate(seq):
    ins += ['-i',str(p)]
    vf.append(f'[{i}:v:0]settb=AVTB,setpts=PTS-STARTPTS,fps=24[v{i}]')
    af.append(f'[{i}:a:0]aresample=async=1:first_pts=0,asetpts=PTS-STARTPTS[a{i}]')
concat=''.join(f'[v{i}][a{i}]' for i in range(len(seq)))+f'concat=n={len(seq)}:v=1:a=1[v][a]'
cmd=[FFMPEG,'-y','-v','error']+ins+['-filter_complex',';'.join(vf+af+[concat]),'-map','[v]','-map','[a]','-fps_mode','cfr','-c:v','hevc_nvenc','-preset','p7','-tune','hq','-rc','vbr','-cq','28','-b:v','0','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-ar','48000','-movflags','+faststart','-t',f'{sum(float(x["duration"]) for x in M["parts"])+65:.3f}',str(E/'Deleted_Reddit_Stories_Episode_001_rebuilt.mp4')]
print('[FINAL]',flush=True); subprocess.run(cmd,check=True,timeout=3600)
print('[DONE]',E/'Deleted_Reddit_Stories_Episode_001_rebuilt.mp4')
