"""Episode-agnostic final renderer for Deleted Reddit Stories.
No per-sentence/card/story video files are written. Cards and backgrounds are
composited as inputs to one final filter graph.
"""
from __future__ import annotations
import argparse, json, subprocess
from pathlib import Path

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE

B=Path(__file__).resolve().parents[1]
BGS=sorted((B/'assets'/'backgrounds').glob('*.mp4'))

def probe(p):
 r=subprocess.run([FFPROBE,'-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(p)],capture_output=True,text=True,check=True)
 return float(r.stdout.strip())

def cached_duration(p):
 r=subprocess.run([FFPROBE,'-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(p)],capture_output=True,text=True,check=True)
 return float(r.stdout.strip())

STAGE=None
_STAGE_MAP={}
def short_path(p):
 p=Path(p); key=str(p.resolve())
 if STAGE is not None and p.exists():
  if key not in _STAGE_MAP:
   name=f'i{len(_STAGE_MAP):05d}{p.suffix}'
   dst=STAGE/name
   if not dst.exists():
    try: dst.hardlink_to(p)
    except OSError: dst.write_bytes(p.read_bytes())
   _STAGE_MAP[key]=dst
  return str(_STAGE_MAP[key])
 s=key.replace('\\\\','/')
 roots=[('F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories','R:'),('F:/aaaaaVIBECODING/System Breakers','S:')]
 for root,drive in roots:
  if s.lower().startswith(root.lower()): return drive+s[len(root):]
 return s

def esc(p): return short_path(p).replace('\\','/').replace("'","\\'").replace(':','\\:')

def main():
 ap=argparse.ArgumentParser(); ap.add_argument('--episode',required=True); a=ap.parse_args(); ep=Path(a.episode); man=json.loads((ep/'render_manifest.json').read_text(encoding='utf8'))
 timeline=man.get('timeline',[])
 if not timeline: raise RuntimeError('render_manifest has no timeline')
 filters=[]; pairs=[]; durations=[]
 def fpath(p): return "'"+esc(Path(p)).replace("'","\\'")+"'"
 for n,item in enumerate(timeline):
  d=float(item.get('duration') or 0); audio=Path(item['audio'])
  if item['kind']!='story_card':
   # Pre-rendered title/Synctoon/comment/transition/outro videos are
   # authoritative: their measured duration and embedded audio define the
   # timeline. The manifest audio path is metadata only for these items.
   cached=Path(item['video']); d=cached_duration(cached); audio=cached
  if not audio.exists(): raise FileNotFoundError(f'missing authoritative audio: {audio}')
  af=f'amovie={fpath(audio)},aresample=48000,atrim=duration={d:.3f},asetpts=PTS-STARTPTS[a{n}]'
  if item['kind']=='story_card':
   card=Path(item['card']); bg=BGS[(int(item.get('story',1))-1)%len(BGS)]
   if not card.exists(): raise FileNotFoundError(card)
   filters.append(f'movie={fpath(bg)}:loop=1,scale=2560:1440:force_original_aspect_ratio=increase,crop=2560:1440,trim=duration={d:.3f},setpts=PTS-STARTPTS,fps=30,settb=AVTB[bg{n}];movie={fpath(card)},format=rgba,trim=duration={d:.3f},setpts=PTS-STARTPTS,fps=30,settb=AVTB[card{n}];[bg{n}][card{n}]overlay=0:0:format=auto,format=yuv420p,fps=30,settb=AVTB[v{n}];{af}')
  else:
   video=Path(item['video'])
   if not video.exists(): raise FileNotFoundError(video)
   # Every pre-rendered segment is forced to the authoritative WAV duration.
   # Without this, a tiny video/audio duration mismatch shifts every later
   # concat item even though each source file is individually synchronized.
   filters.append(f'movie={fpath(video)},setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration={d:.3f},trim=duration={d:.3f},setpts=PTS-STARTPTS,fps=30,settb=AVTB,format=yuv420p[v{n}];{af}')
  pairs.append((f'v{n}',f'a{n}')); durations.append(d)
 vl=''.join('['+x[0]+']' for x in pairs); al=''.join('['+x[1]+']' for x in pairs)
 filters.append(f'{vl}concat=n={len(pairs)}:v=1:a=0[vout];{al}concat=n={len(pairs)}:v=0:a=1[aout0]')
 music=next((p for p in sorted((B/'cache'/'music').glob('*.mp3')) if 'INTRO' not in p.name.upper()),None)
 if not music: raise FileNotFoundError('No non-intro music bed found in cache/music')
 filters.append(f'amovie={fpath(music)},aresample=48000,volume=-18dB,atrim=duration={sum(durations)+3:.3f},asetpts=PTS-STARTPTS[music];[aout0][music]amix=inputs=2:duration=first:dropout_transition=5,alimiter=limit=0dB[aout]')
 out=Path(man.get('final_video') or ep/f'{ep.name}_final.mp4'); out.parent.mkdir(parents=True,exist_ok=True)
 ff=ep/'render_filter_complex.txt'; ff.write_text(';'.join(filters),encoding='utf8')
 cmd=[FFMPEG,'-y','-v','error','-filter_complex_threads','1','-filter_threads','1','-threads','1','-filter_complex_script',str(ff),'-map','[vout]','-map','[aout]','-c:v','hevc_nvenc','-preset','p7','-rc','vbr','-cq','28','-b:v','0','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-ar','48000','-movflags','+faststart',str(out)]
 subprocess.run(cmd,check=True,timeout=21600); subprocess.run([FFMPEG,'-v','error','-i',str(out),'-f','null','-'],check=True)
 print(json.dumps({'final':str(out),'duration_target':round(sum(durations),3),'timeline_items':len(pairs)}))
if __name__=='__main__': main()
