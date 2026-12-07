"""Universal Deleted Reddit Stories Synctoon Geko renderer.

Generates raw Synctoon from authoritative TTS, then applies the required
post-effect stack while preserving animation and audio. Use for intro, outro,
and comment animation outputs.
"""
import argparse, subprocess, os
from pathlib import Path

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE

ROOT=Path(r"F:/aaaaaVIBECODING/System Breakers/synctoon")
CORE=ROOT/'core'

def run(cmd, cwd=None, env=None):
    print('[RUN]', ' '.join(map(str,cmd)), flush=True)
    subprocess.run([str(x) for x in cmd], cwd=str(cwd) if cwd else None, env=env, check=True)

def render_raw(script, audio, name, out_dir):
    out=Path(out_dir).resolve()/name; out.mkdir(parents=True,exist_ok=True)
    env=os.environ.copy(); env['SYNCTOON_WORK_DIR']=str(out/'synctoon_state'); env['SYNCTOON_SEGMENT_ID']=name
    run(['python','create_animation.py','--script',script,'--audio',audio,'--name',name,'--out-dir',str(out)], CORE, env=env)
    candidates=[CORE/'videos'/f'{name}.mp4', out/f'{name}.mp4', out/'output.mp4']
    for p in candidates:
        if p.exists() and p.stat().st_size>10000: return p
    raise FileNotFoundError(f'No Synctoon output found for {name}')

def apply_effects(raw, out, audio=None):
    # Effects are applied after Synctoon, not substituted for it. Audio is
    # retained from Synctoon unless an authoritative audio override is given.
    if audio:
        from audio_normalization import normalize_peak_0db
        normalized=Path(out).with_name(Path(out).stem+'_audio_0db.wav')
        normalize_peak_0db(audio,normalized)
        audio=normalized
    audio_input = ['-i', str(audio)] if audio else []
    audio_map = '1:a:0' if audio else '0:a:0'
    cmd=[FFMPEG,'-y','-v','error','-i',str(raw),*audio_input,
         '-filter_complex',
         '[0:v]scale=2560:1440:force_original_aspect_ratio=increase,crop=2560:1440,'
         'fps=30,eq=brightness=-0.06:saturation=0.82:contrast=1.06,'
         'noise=alls=8:allf=t+u,vignette=PI/5,format=rgba,'
         'drawbox=x=0:y=0:w=iw:h=ih:color=black@0.18:t=fill,'
         'drawgrid=w=iw:h=4:t=1:c=black@0.28,format=yuv420p[v]',
         '-map','[v]','-map',audio_map,'-c:v','hevc_nvenc','-preset','p7',
         '-rc','vbr','-cq','28','-b:v','0','-pix_fmt','yuv420p',
         '-c:a','aac','-b:a','192k','-ar','48000','-movflags','+faststart',str(out)]
    run(cmd)

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--script',required=True); ap.add_argument('--audio',required=True); ap.add_argument('--name',required=True); ap.add_argument('--out-dir',required=True); ap.add_argument('--raw',default=None); ap.add_argument('--effects-out',required=True)
    a=ap.parse_args(); raw=Path(a.raw) if a.raw else render_raw(a.script,a.audio,a.name,a.out_dir); apply_effects(raw,Path(a.effects_out),Path(a.audio)); print('[DONE]',a.effects_out)
if __name__=='__main__': main()
