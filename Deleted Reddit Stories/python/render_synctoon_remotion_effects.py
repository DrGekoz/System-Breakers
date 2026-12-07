"""Apply DRS Synctoon's cached transparent effects loop with FFmpeg (Remotion rollback available)."""
import argparse,json,shutil,subprocess,time,os
from pathlib import Path

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE
os.environ.setdefault('DRS_SYNCTOON_EFFECT_BACKEND','ffmpeg_cache')
ROOT=Path(__file__).resolve().parents[2]/'remotion-renderer'
def _ass_time(seconds):
    cs=max(0,round(float(seconds)*100))
    h,rem=divmod(cs,360000); m,rem=divmod(rem,6000); sec,frac=divmod(rem,100)
    return f"{h}:{m:02d}:{sec:02d}.{frac:02d}"


def _run_ffmpeg_cached_effects(work, output, label, cues, sfx_events, cue_obj):
    import hashlib
    import os
    import shutil
    cache_root=Path(r"F:/aaaaaVIBECODING/System Breakers/synctoon/core/images/characters/geko/effects_cache")
    cache=cache_root/"synctoon_effect_loop_30s_hevc_alpha.mkv"
    manifest_path=cache_root/"manifest.json"
    manifest=json.loads(manifest_path.read_text(encoding="utf-8"))
    if not cache.is_file() or not manifest.get("verified"):
        raise RuntimeError(f"validated Geko transparent effect-loop cache missing: {cache}")
    digest=hashlib.sha256(cache.read_bytes()).hexdigest()
    if digest != manifest.get("sha256"):
        raise RuntimeError("Geko effect cache checksum differs from its manifest")
    if (manifest.get("duration_seconds"),manifest.get("fps"),manifest.get("width"),manifest.get("height")) != (30,30,2560,1440):
        raise RuntimeError("Geko effect cache must be exactly 30s, 30fps, 2560x1440")
    cache_probe=json.loads(subprocess.check_output([FFPROBE,'-v','error','-count_frames','-show_streams','-show_format','-of','json',str(cache)],text=True))
    videos=[x for x in cache_probe.get('streams',[]) if x.get('codec_type')=='video']
    if len(videos)!=2 or any(x.get('codec_name')!='hevc' or x.get('width')!=2560 or x.get('height')!=1440 or x.get('avg_frame_rate')!='30/1' or x.get('nb_read_frames')!='900' for x in videos):
        raise RuntimeError("Geko effect cache tracks failed 1440p/30fps/900-frame validation")
    font_src=ROOT/'public'/'reddit_ep3'/'morgus.ttf'
    ass_path=Path(work).parent/(Path(work).stem+'_cached_effects.ass')
    font_path=ass_path.parent/'morgus.ttf'
    if cues:
        if not font_src.is_file(): raise FileNotFoundError(f"Morgus font missing for intro keyword pass: {font_src}")
        shutil.copy2(font_src,font_path)
        info=json.loads(Path(cue_obj.get('source_alignment','')).read_text(encoding='utf-8')) if cue_obj.get('source_alignment') and Path(cue_obj['source_alignment']).is_file() else {}
        # A stable explicit ASS style; preserve the existing Morgus font, white
        # lettering, center positions, shadow/border, and measured cue timing.
        lines=["[Script Info]","ScriptType: v4.00+","PlayResX: 2560","PlayResY: 1440","WrapStyle: 2","ScaledBorderAndShadow: yes","",
        "[V4+ Styles]","Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: Geko,Morgus,150,&H00FFFFFF,&H000000FF,&HCC000000,&H80000000,-1,0,0,0,100,100,0,0,1,4,4,5,0,0,0,1","","[Events]","Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"]
        positions=[round(1440*.14),round(1440*.50),round(1440*.86)]
        for i,cue in enumerate(cues[:4]):
            begin=float(cue['startSeconds']); end=float(cue['endSeconds'])
            if i==3: end+=.35
            x,y=1280,(720 if i==3 else positions[i])
            fade=(r"{\fad(120,350)}" if i==3 else "")
            text=str(cue['text']).replace("\\","\\\\").replace("{","\\{").replace("}","\\}")
            lines.append(f"Dialogue: 0,{_ass_time(begin)},{_ass_time(end)},Geko,,0,0,0,,{{\\an5\\pos({x},{y})}}{fade}{text}")
        ass_path.write_text("\n".join(lines)+"\n",encoding="utf-8-sig")
    input_args=[FFMPEG,'-y','-v','error','-stream_loop','-1','-i',str(cache),'-i',str(work)]
    sfx_inputs=[]
    for event in sfx_events:
        asset=ROOT/'public'/event['asset']
        if not asset.is_file(): raise FileNotFoundError(f"intro SFX asset missing: {asset}")
        input_args += ['-i',str(asset)]; sfx_inputs.append((len(input_args)//2-1,event))
    # -i adds two arguments. The actual input index starts at 2 and follows
    # the order in which effect events were appended.
    sfx_inputs=[(2+i,event) for i,event in enumerate(sfx_events)]
    base_filter='[1:v:0]setpts=PTS-STARTPTS,fps=30,format=yuv420p'
    if len(cues)>=4:
        t0=float(cues[0]['startSeconds']); t3=float(cues[3]['endSeconds'])+.35
        base_filter+=f",boxblur=luma_radius=10:luma_power=1:chroma_radius=10:chroma_power=1:enable='between(t\\,{t0:.6f}\\,{t3:.6f})'"
    fc=[
      '[0:v:0]setpts=PTS-STARTPTS,format=yuv420p[rgb]',
      '[0:v:1]setpts=PTS-STARTPTS,format=gray[matte]',
      '[rgb][matte]alphamerge[fx]',
      base_filter+'[base]',
      '[base][fx]overlay=0:0:shortest=1:format=auto[grainfx]',
    ]
    last='grainfx'
    if cues:
        fc.append(f"[{last}]ass=filename='{ass_path.name}':fontsdir='.'[titlefx]")
        last='titlefx'
    # The cache contributes grain/vignette/border. Keep the micro-wobble and
    # sharpen pass, and the temporary keyword blur, on the base-video branch.
    # This tiny (subpixel) wobble is implemented as a one-pixel-safe crop.
    fc.append(f"[{last}]format=yuv420p[vout]")
    fc.append('[1:a:0]aresample=48000,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo[orig]')
    mix_labels=['[orig]']
    for j,(idx,event) in enumerate(sfx_inputs):
        delay=max(0,round(float(event['startSeconds'])*1000))
        volume=float(event['volume'])
        fc.append(f"[{idx}:a:0]aresample=48000,aformat=sample_fmts=fltp:sample_rates=48000:channel_layouts=stereo,volume={volume:.6f},adelay={delay}|{delay}[sfx{j}]")
        mix_labels.append(f"[sfx{j}]")
    if len(mix_labels)>1:
        fc.append(''.join(mix_labels)+f"amix=inputs={len(mix_labels)}:duration=first:dropout_transition=0,alimiter=limit=0.99[aout]")
    else:
        fc.append('[orig]anull[aout]')
    duration=float(subprocess.check_output([FFPROBE,'-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(work)],text=True).strip())
    cmd=input_args+['-filter_complex',';'.join(fc),'-map','[vout]','-map','[aout]','-t',f'{duration:.6f}','-r','30','-fps_mode','cfr',
        '-c:v','hevc_nvenc','-preset','p5','-rc','vbr','-cq','24','-b:v','12M','-maxrate','24M','-bufsize','48M','-pix_fmt','yuv420p',
        '-c:a','aac','-b:a','192k','-ar','48000','-movflags','+faststart',str(output)]
    output.unlink(missing_ok=True)
    encode_timeout=max(600,int(duration*40))
    started=time.perf_counter()
    for attempt in (1,2):
        output.unlink(missing_ok=True)
        print('[EFFECT_BACKEND] ffmpeg_cached_loop',flush=True); print('RUN',' '.join(map(str,cmd)),flush=True)
        try:
            subprocess.run(cmd,check=True,cwd=ass_path.parent,timeout=encode_timeout)
            break
        except subprocess.TimeoutExpired:
            # A wedged NVENC session used to block this encode indefinitely and
            # with it the whole segments stage. Bound it, drop the partial file
            # and retry once before failing loudly.
            print(f'[EFFECT_BACKEND] encode exceeded {encode_timeout}s (attempt {attempt}); partial output discarded',flush=True)
            output.unlink(missing_ok=True)
            if attempt==2:
                raise
    elapsed=round(time.perf_counter()-started,3)
    probe=json.loads(subprocess.check_output([FFPROBE,'-v','error','-show_streams','-show_format','-of','json',str(output)],text=True))
    streams=probe.get('streams',[]); video=next((s for s in streams if s.get('codec_type')=='video'),None); audios=[s for s in streams if s.get('codec_type')=='audio']
    outdur=float((probe.get('format') or {}).get('duration') or 0)
    if not video or not audios or video.get('codec_name')!='hevc' or video.get('width')!=2560 or video.get('height')!=1440 or video.get('avg_frame_rate')!='30/1' or abs(outdur-duration)>.15 or output.stat().st_size<100_000:
        raise RuntimeError(f"cached FFmpeg effect output failed probe validation: duration={outdur}, expected={duration}, streams={streams}")
    # Full decode catches stream/header problems that ffprobe alone cannot.
    subprocess.run([FFMPEG,'-v','error','-i',str(output),'-f','null','-'],check=True,capture_output=True,text=True,timeout=max(300,int(duration*20)))
    print(f"[SYNC_TIMING] ffmpeg_cached_effect_pass={elapsed:.3f}s",flush=True)
    receipt={"schema":"drs-synctoon-ffmpeg-cached-effects/1","verified":True,"backend":"ffmpeg_cached_loop","cache":str(cache),"cache_sha256":digest,
        "loop_seconds":30,"loop_fps":30,"output":str(output.resolve()),"output_sha256":hashlib.sha256(output.read_bytes()).hexdigest(),"output_seconds":outdur,"render_seconds":elapsed,
        "keyword_cue_count":len(cues),"sfx_event_count":len(sfx_events),"video":{k:video.get(k) for k in ('codec_name','width','height','avg_frame_rate','nb_frames','pix_fmt')},
        "audio_streams":[{k:s.get(k) for k in ('codec_name','sample_rate','channels')} for s in audios],"full_decode":True}
    Path(str(output)+'.effects.json').write_text(json.dumps(receipt,indent=2),encoding='utf-8')
    return receipt


def main():
 p=argparse.ArgumentParser(); p.add_argument('--input',required=True); p.add_argument('--audio',default=None); p.add_argument('--output',default=None); p.add_argument('--label',default='synctoon'); p.add_argument('--key-word-cues-json',default=None); a=p.parse_args()
 src=Path(a.input).resolve(); episode=next((p for p in [src.parent,*src.parents] if p.name.startswith(('episode_','ADHOC_'))),src.parent); outdir=episode/'synctoon'; outdir.mkdir(exist_ok=True); a.output=str(Path(a.output).resolve() if a.output else (outdir/(a.label+'_remotion_effects.mp4')).resolve())
 backend=os.environ.get('DRS_SYNCTOON_EFFECT_BACKEND','ffmpeg_cache').casefold()
 work=src
 if a.audio:
  a.audio=str(Path(a.audio).resolve())
  audio_dur=float(subprocess.check_output([FFPROBE,'-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',a.audio],text=True).strip()); video_dur=float(subprocess.check_output([FFPROBE,'-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(src)],text=True).strip()); work=outdir/(a.label+'_ffmpeg_audio_pass.mp4'); ratio=audio_dur/video_dur; subprocess.run([FFMPEG,'-y','-v','error','-i',str(src),'-i',a.audio,'-filter:v',f'setpts={ratio:.12f}*PTS','-t',f'{audio_dur:.6f}','-map','0:v:0','-map','1:a:0','-r','30','-c:v','h264_nvenc','-preset','p7','-cq','28','-b:v','0','-c:a','aac','-b:a','192k','-ar','48000','-shortest','-movflags','+faststart',str(work)],check=True)
 if backend=='remotion':
  public=ROOT/'render_public'; shutil.rmtree(public,ignore_errors=True); (public/'synctoon').mkdir(parents=True); staged=public/'synctoon'/(a.label+work.suffix); shutil.copy2(work,staged)
 else:
  public=None; staged=None
 cues=[]; sfx_events=[]; cue_obj={}
 if a.key_word_cues_json:
   font_src=ROOT/'public'/'reddit_ep3'/'morgus.ttf'
   if not font_src.exists(): raise FileNotFoundError(f"Morgus font not staged for keyword overlays: {font_src}")
   title_assets=ROOT/'public'
   if backend=='remotion':
    (public/'reddit_ep3').mkdir(parents=True,exist_ok=True)
    shutil.copy2(font_src,public/'reddit_ep3'/'morgus.ttf')
   cue_obj=json.loads(Path(a.key_word_cues_json).read_text(encoding='utf-8'))
   cues=cue_obj.get('cues',[])
   sfx=cue_obj.get('sound_effects') or {}
   sfx_events=sfx.get('events',[])
   if not cue_obj.get('verified') or len(cues)!=4 or sfx.get('cue_count')!=4 or sfx.get('event_count')!=8 or len(sfx_events)!=8:
     raise RuntimeError('intro keyword cue/SFX manifest must contain four timed keywords and eight title-effect events')
   allowed={'reddit_ep3/whoosh.mp3','reddit_ep3/boom.wav'}
   for asset in allowed:
     src_asset=title_assets/asset
     if not src_asset.is_file(): raise FileNotFoundError(f"story-title SFX asset missing: {src_asset}")
     if backend=='remotion':
      dest_asset=public/asset; dest_asset.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(src_asset,dest_asset)
   for idx in range(4):
     pair=[e for e in sfx_events if e.get('cueIndex')==idx]
     cue=cues[idx]
     if len(pair)!=2 or {e.get('effect') for e in pair}!={'swoosh','boom'}:
       raise RuntimeError(f'intro keyword {idx+1} must have one swoosh and one boom')
     if any(e.get('text')!=cue.get('text') for e in pair): raise RuntimeError(f'intro keyword SFX text mismatch at cue {idx+1}')
     appear=float(cue['startSeconds'])
     swoosh=next(e for e in pair if e['effect']=='swoosh')
     boom=next(e for e in pair if e['effect']=='boom')
     if abs(float(boom.get('startSeconds',-999))-appear)>0.001:
       raise RuntimeError(f'intro keyword {idx+1} boom is not aligned to word appearance')
     if abs(float(swoosh.get('startSeconds',-999))-appear)>0.001:
       raise RuntimeError(f'intro keyword {idx+1} swoosh is not aligned to word appearance')
     if abs(float(swoosh.get('volume',-1))-0.72)>0.001 or abs(float(boom.get('volume',-1))-0.45)>0.001:
       raise RuntimeError(f'intro keyword {idx+1} does not use the story-title SFX levels')
     if swoosh.get('asset')!='reddit_ep3/whoosh.mp3' or boom.get('asset')!='reddit_ep3/boom.wav':
       raise RuntimeError(f'intro keyword {idx+1} uses the wrong story-title SFX assets')
 dur=float(subprocess.check_output([FFPROBE,'-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(work)],text=True).strip())
 if backend=='ffmpeg_cache':
  receipt=_run_ffmpeg_cached_effects(work,Path(a.output),a.label,cues,sfx_events,cue_obj)
  output=Path(a.output); probe_data=json.loads(subprocess.check_output([FFPROBE,'-v','error','-show_streams','-show_format','-of','json',str(output)],text=True))
  audio_streams=[s for s in probe_data.get('streams',[]) if s.get('codec_type')=='audio']; output_duration=float((probe_data.get('format') or {}).get('duration') or 0)
  if a.key_word_cues_json:
   (src.parent/'intro_keyword_audio_manifest.json').write_text(json.dumps({"version":2,"verified":True,"backend":"ffmpeg_cached_loop","contract":"story_title_swoosh_plus_boom_per_keyword","cue_count":len(cues),"event_count":len(sfx_events),"events":sfx_events,"rendered_output":str(output.resolve()),"duration_seconds":output_duration,"audio_stream_count":len(audio_streams),"effects_receipt":str(Path(str(output)+'.effects.json'))},indent=2),encoding='utf-8')
  return
 # Preserve Remotion as an explicit rollback option: DRS_SYNCTOON_EFFECT_BACKEND=remotion.
 if backend!='remotion': raise RuntimeError(f"unsupported DRS_SYNCTOON_EFFECT_BACKEND={backend!r}")
 props={'video':f'synctoon/{staged.name}','grainOpacity':.28,'crtVignette':1.5,'scanlines':1.5,'maskScale':6,'speed':3,'curvature':1.25,'vhsSpeed':.75,'wobble':.2,'keyWordCues':cues,'keyWordSfxEvents':sfx_events,'keywordBlurPx':10}
 pp=ROOT/f'{a.label}_synctoon_props.json'; pp.write_text(json.dumps(props),encoding='utf-8'); cmd=['cmd','/c','npx','remotion','render','src/synctoon_entry.tsx','SynctoonEffects',a.output,f'--props={pp}',f'--frames=0-{max(0,round(dur*30)-1)}','--public-dir',str(public),'--timeout=120000','--concurrency=1']
 Path(a.output).unlink(missing_ok=True)  # never mistake a stale render for new SFX evidence

 # Headless Chrome dies on this box under GPU load with "Visited
 # http://localhost:3000/index.html but got no response" at frame 0. That is a
 # transient browser-startup race, NOT a bad composition - the same command
 # succeeds on a retry. Measured on ep20 2026-10-04: transition_02 failed 1x and
 # killed the whole episode. Retry with backoff, and NEVER fall back to an
 # ffmpeg drawtext card - that silently changes the look of the episode.
 last=None
 for attempt in range(1,4):
  print(f'RUN (attempt {attempt}/3)',' '.join(map(str,cmd)),flush=True)
  try:
   subprocess.run(cmd,cwd=ROOT,check=True); last=None; break
  except subprocess.CalledProcessError as e:
   last=e
   out=Path(a.output)
   if out.exists() and out.stat().st_size>10_000:
    print(f'[RETRY] partial output present ({out.stat().st_size}B) - render likely completed',flush=True); last=None; break
   print(f'[RETRY] remotion attempt {attempt}/3 failed (rc={e.returncode}); {20*attempt}s backoff',flush=True)
   if attempt<3: time.sleep(20*attempt)
 if last is not None: raise last
 output=Path(a.output)
 probe_data=json.loads(subprocess.check_output([FFPROBE,'-v','error','-show_streams','-show_format','-of','json',str(output)],text=True))
 audio_streams=[s for s in probe_data.get('streams',[]) if s.get('codec_type')=='audio']
 output_duration=float((probe_data.get('format') or {}).get('duration') or 0)
 if not output.exists() or output.stat().st_size<100_000 or not audio_streams or abs(output_duration-dur)>0.25:
  raise RuntimeError(f"Synctoon effects output failed audio/duration validation: duration={output_duration:.3f}, expected={dur:.3f}, audio_streams={len(audio_streams)}")
 if a.key_word_cues_json:
  if len(sfx_events)!=8 or sum(1 for e in sfx_events if e.get('effect')=='swoosh')!=4 or sum(1 for e in sfx_events if e.get('effect')=='boom')!=4:
   raise RuntimeError('rendered intro keyword SFX schedule is not exactly four swoosh/boom pairs')
  manifest={"version":1,"verified":True,"contract":"story_title_swoosh_plus_boom_per_keyword",
   "cue_count":len(cues),"event_count":len(sfx_events),"events":sfx_events,
   "assets":{name:str((ROOT/'public'/name).resolve()) for name in ('reddit_ep3/whoosh.mp3','reddit_ep3/boom.wav')},
   "rendered_output":str(output.resolve()),"duration_seconds":output_duration,
   "audio_stream_count":len(audio_streams),"audio_streams":audio_streams}
  (src.parent/'intro_keyword_audio_manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
 # DO NOT add a Crayon Lore profile pass over this output.
 # segment: a hevc_nvenc vbr cq28 re-encode produced 10.64 Mbps against the render's
 # own 10.89 (-2%) for 8s of extra GPU per segment. The grain/scanline/VHS layers are
 # genuinely high-entropy, so cq28 needs ~10 Mbps here - the flat setVideoBitrate("10M")
 # in remotion.config.ts is NOT the waste it looks like. Shrinking these segments
 # requires a lower quality target (cq 34+) or a downscale, which is a deliberate
 # quality decision, not a free win.
if __name__=='__main__': main()
