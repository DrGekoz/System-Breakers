import argparse, json, subprocess, random, os
from pathlib import Path
from vj_pixabay import validate_vj

VIDEO_WIDTH = 2560
VIDEO_HEIGHT = 1440

def _probe_duration(path):
    r=subprocess.run(['ffprobe','-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(path)],capture_output=True,text=True,check=True)
    try: return float(r.stdout.strip())
    except ValueError as e: raise RuntimeError(f'could not measure mix duration: {path}') from e

def _glitch_times(ep, duration):
    """Return start plus persisted AI-DJ transition times."""
    times=[0.0]
    try:
        data=json.loads((Path(ep).parent/'mixing_plan.json').read_text(encoding='utf-8'))
        rows=data.get('mixing_plan',data if isinstance(data,list) else [])
        for row in rows:
            for key in ('start_time','transition_time','at_seconds','time'):
                if row.get(key) is not None:
                    t=float(row[key])
                    if 0<t<duration: times.append(t); break
    except (OSError,ValueError,TypeError): pass
    return sorted(set(round(x,3) for x in times))

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--mix'); ap.add_argument('--image'); ap.add_argument('--output'); ap.add_argument('--vj'); ap.add_argument('--overlay'); ap.add_argument('--glitch'); ap.add_argument('--episode'); args=ap.parse_args()
    if args.episode:
        d=json.loads(Path(args.episode).read_text(encoding='utf-8')); norm=lambda x: str(x).replace('\\\\','\\') if x else x; args.mix=norm(args.mix or d.get('mix',{}).get('audio')); args.image=norm(args.image or d.get('visuals',{}).get('parallax') or d.get('visuals',{}).get('hero')); args.overlay=norm(args.overlay or d.get('visuals',{}).get('overlay') or str(Path(args.episode).parent/'overlay_transparent_black_matte.png')); args.vj=norm(args.vj or d.get('visuals',{}).get('vj')); args.output=norm(args.output or str(Path(args.episode).with_name('dssc_final.mp4')))
        if not args.vj:
            candidates=sorted((Path(__file__).parent/'VJ Loops').glob('vj_*.mp4'))
            if candidates: args.vj=str(random.choice(candidates))
        if not args.glitch: args.glitch=norm(d.get('visuals',{}).get('glitch_selected'))
        if not args.glitch:
            clips=d.get('visuals',{}).get('glitch_library') or []
            if clips: args.glitch=norm(clips[0].get('path'))
    if not all((args.mix,args.image,args.output)): ap.error('--mix, --image, and --output are required unless --episode supplies them')
    if args.vj: validate_vj(args.vj)
    mix_duration=_probe_duration(args.mix)
    if mix_duration<=0: raise RuntimeError(f'mix has no duration: {args.mix}')
    out=Path(args.output); out.parent.mkdir(parents=True,exist_ok=True)
    size=f'{VIDEO_WIDTH}:{VIDEO_HEIGHT}'
    cmd=['ffmpeg','-y','-stream_loop','-1','-i',args.image,'-i',args.mix]
    if args.overlay: cmd += ['-loop','1','-i',args.overlay]
    if args.vj: cmd += ['-stream_loop','-1','-i',args.vj]
    if args.glitch: cmd += ['-stream_loop','-1','-i',args.glitch]
    overlay_index=2 if args.overlay else None
    vj_index=3 if args.overlay else 2
    glitch_index=(vj_index+1 if args.vj else (overlay_index+1 if args.overlay else 2))
    filt=f'[0:v]scale={size}:force_original_aspect_ratio=increase,crop={size},format=yuv420p[bg]'
    base='[bg]'
    if args.overlay:
        filt+=f';[{overlay_index}:v]scale={size}:force_original_aspect_ratio=decrease,format=rgba[ov];[bg][ov]overlay=0:0:format=auto[ov1];[ov1][ov]overlay=0:0:format=auto[baseov]'
        base='[baseov]'
    if args.vj:
        vj_speed=float(os.getenv('DSSC_VJ_SPEED','1.0'))
        if vj_speed <= 0: raise RuntimeError('DSSC_VJ_SPEED must be positive')
        filt+=f';[{vj_index}:v]setpts={vj_speed}*PTS,scale={size}:force_original_aspect_ratio=increase,crop={size},boxblur=20:10,format=rgba,colorchannelmixer=aa=0.10[vj];{base}[vj]overlay=0:0:shortest=1[basevj]'
        base='[basevj]'
    if args.glitch:
        times=_glitch_times(args.episode or args.output, mix_duration)
        enable='+'.join(f'between(t,{t:.3f},{t+1.000:.3f})' for t in times)
        filt+=f';[{glitch_index}:v]scale={size}:force_original_aspect_ratio=increase,crop={size},format=rgba[gl];{base}[gl]blend=all_mode=screen:all_opacity=1.0:enable=\'{enable}\'[v]'
        maps=['-filter_complex',filt,'-map','[v]','-map','1:a']
    elif args.vj:
        filt+=f';{base}format=yuv420p[v]'
        maps=['-filter_complex',filt,'-map','[v]','-map','1:a']
    else:
        maps=['-vf',f'scale={size}:force_original_aspect_ratio=increase,crop={size},format=yuv420p','-map','0:v','-map','1:a']
    cmd += maps+['-t',f'{mix_duration:.3f}','-c:v','hevc_nvenc','-preset','p4','-b:v','10M','-c:a','aac','-b:a','320k','-shortest',str(out)]
    subprocess.run(cmd,check=True)
    print(out)
if __name__=='__main__': main()
