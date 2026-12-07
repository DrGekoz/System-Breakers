"""Run Synctoon with a looping video plate behind transparent Geko layers."""
import argparse, os, shutil, subprocess, tempfile, json, time, csv
from pathlib import Path
from drs_episode_kind import is_original_drgekoz_episode

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE

INTRO_KEYWORD_SFX_VERSION = 1
INTRO_KEYWORD_SWOOSH_LEAD_S = 0.0  # title-card swoosh and boom both fire on the reveal frame
INTRO_KEYWORD_SWOOSH_ASSET = "reddit_ep3/whoosh.mp3"
INTRO_KEYWORD_BOOM_ASSET = "reddit_ep3/boom.wav"
INTRO_KEYWORD_SWOOSH_VOLUME = 0.72  # same as RedditTitleCard.tsx
INTRO_KEYWORD_BOOM_VOLUME = 0.45    # same as RedditTitleCard.tsx
# Spoken hook adjectives that are valid intro cue words when the configured
# list cannot be aligned against the delivered narration.
INTRO_KEYWORD_FALLBACK_TERMS = ("disturbing", "unsettling", "horrific", "terrifying",
                                "grim", "shocking", "eerie", "creepy", "haunting", "dark")


def _intro_keyword_terms(configured, tokens):
    """Pick four distinct spoken intro keyword terms.

    The configured cue list wins whenever it still matches the narration. A
    rewritten intro that no longer speaks one of its configured words used to
    abort the whole episode at the render stage, so the remaining cues are
    drawn from the canonical hook adjectives this intro actually says - the
    timing stays word-exact because every cue is still aligned to the
    delivered alignment tokens. Fewer than four usable words still raises.
    """
    spoken = {token for token in tokens if token}
    candidates = []
    for term in [str(w).strip() for w in (configured or [])] + list(INTRO_KEYWORD_FALLBACK_TERMS):
        key = term.casefold()
        if not key or key in {c[0] for c in candidates} or key not in spoken:
            continue
        candidates.append((key, term, tokens.index(key)))
    candidates.sort(key=lambda row: row[2])
    return [term for _, term, _ in candidates[:4]]


def ensure_original_keyword_cues(ep, alignment_path):
    """Build four word-synced cues and exact paired sound-event metadata."""
    cfg=json.loads((ep/"narrative_config.json").read_text(encoding="utf-8"))
    aligned=json.loads(Path(alignment_path).read_text(encoding="utf-8")).get("words",[])
    import re
    words=(cfg.get("intro_keyword_cues") or {}).get("keywords") or ["disturbing","unsettling","horrific","terrifying"]
    norm=lambda x:re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)?",str(x).casefold())
    tokens=[(norm(w.get("word")) or [""])[0] for w in aligned];cursor=0;cues=[]
    for term in words:
        target=(norm(term) or [""])[0]
        try:i=next(i for i in range(cursor,len(tokens)) if tokens[i]==target)
        except StopIteration:raise RuntimeError(f"intro keyword {term!r} missing from fresh alignment")
        cues.append({"text":str(term).upper(),"startSeconds":float(aligned[i]["start"]),"endSeconds":float(aligned[i]["end"]),"wordIndex":i});cursor=i+1
    events=[]
    for j,cue in enumerate(cues):
        for effect,asset,volume in (("swoosh",INTRO_KEYWORD_SWOOSH_ASSET,INTRO_KEYWORD_SWOOSH_VOLUME),("boom",INTRO_KEYWORD_BOOM_ASSET,INTRO_KEYWORD_BOOM_VOLUME)):
            events.append({"cueIndex":j,"text":cue["text"],"effect":effect,"startSeconds":cue["startSeconds"],"asset":asset,"volume":volume})
    path=ep/"intro_keyword_timing.json"
    path.write_text(json.dumps({"version":INTRO_KEYWORD_SFX_VERSION,"verified":len(cues)==4,"source_alignment":str(alignment_path),"cues":cues,"sound_effects":{"contract":"story_title_swoosh_plus_boom_per_keyword","cue_count":len(cues),"event_count":len(events),"swoosh_lead_seconds":0.0,"events":events}},indent=2),encoding="utf-8")
    return path


def _align_intro_keyword_cues(ep, alignment_path):
    cfg=json.loads((ep/"narrative_config.json").read_text(encoding="utf-8"))
    meta={}
    try: meta=json.loads((ep/"description_meta.json").read_text(encoding="utf-8"))
    except Exception: pass
    words=(cfg.get("intro_keyword_cues") or {}).get("keywords",[])
    if meta.get("source_mode")=="original-drgekoz":
        aligned=json.loads(Path(alignment_path).read_text(encoding="utf-8")).get("words",[])
        import re
        words=["disturbing","unsettling","horrific","terrifying"]
        norm=lambda x:re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)?",str(x).casefold())
        tokens=[(norm(w.get("word")) or [""])[0] for w in aligned]; cursor=0; cues=[]
        for cue in words:
            target=norm(cue)[0]
            try:i=next(i for i in range(cursor,len(tokens)) if tokens[i]==target)
            except StopIteration: raise RuntimeError(f"intro keyword {cue!r} not present in fresh TTS alignment")
            cues.append({"text":cue.upper(),"startSeconds":float(aligned[i]["start"]),"endSeconds":float(aligned[i]["end"]),"wordIndex":i}); cursor=i+1
        events=[]
        for j,cue in enumerate(cues):
            events.extend([{"cueIndex":j,"text":cue["text"],"effect":"swoosh","startSeconds":cue["startSeconds"],"asset":INTRO_KEYWORD_SWOOSH_ASSET,"volume":INTRO_KEYWORD_SWOOSH_VOLUME},
                           {"cueIndex":j,"text":cue["text"],"effect":"boom","startSeconds":cue["startSeconds"],"asset":INTRO_KEYWORD_BOOM_ASSET,"volume":INTRO_KEYWORD_BOOM_VOLUME}])
        path=ep/"intro_keyword_timing.json"
        path.write_text(json.dumps({"version":INTRO_KEYWORD_SFX_VERSION,"verified":True,"source_alignment":str(alignment_path),"cues":cues,"sound_effects":{"contract":"story_title_swoosh_plus_boom_per_keyword","cue_count":4,"event_count":8,"swoosh_lead_seconds":0.0,"events":events}},indent=2),encoding="utf-8")
        return path
    aligned=json.loads(Path(alignment_path).read_text(encoding="utf-8")).get("words",[])
    import re
    norm=lambda x:re.findall(r"[a-z0-9]+(?:'[a-z0-9]+)?",str(x).casefold())
    tokens=[(norm(w.get("word")) or [""])[0] for w in aligned]
    words=_intro_keyword_terms(words,tokens)
    if len(words)!=4 or len({str(x).casefold() for x in words})!=4:
        raise RuntimeError("intro requires exactly four distinct timed keyword cues")
    cursor=0; cues=[]
    for cue in words:
        target=norm(cue)
        if len(target)!=1: raise RuntimeError(f"keyword cue must be a single word: {cue!r}")
        try:i=next(i for i in range(cursor,len(tokens)) if tokens[i]==target[0])
        except StopIteration: raise RuntimeError(f"keyword {cue!r} not found in actual intro word alignment")
        cues.append({"text":str(cue).upper(),"startSeconds":float(aligned[i]["start"]),"endSeconds":float(aligned[i]["end"]),"wordIndex":i}); cursor=i+1
    sound_events=[]
    for cue_index,cue in enumerate(cues):
        appear=float(cue["startSeconds"])
        sound_events.extend([
            {"cueIndex":cue_index,"text":cue["text"],"effect":"swoosh",
             "startSeconds":max(0.0,appear-INTRO_KEYWORD_SWOOSH_LEAD_S),
             "asset":INTRO_KEYWORD_SWOOSH_ASSET,"volume":INTRO_KEYWORD_SWOOSH_VOLUME},
            {"cueIndex":cue_index,"text":cue["text"],"effect":"boom",
             "startSeconds":appear,"asset":INTRO_KEYWORD_BOOM_ASSET,
             "volume":INTRO_KEYWORD_BOOM_VOLUME},
        ])
    sound_events.sort(key=lambda event:(event["startSeconds"],event["cueIndex"],0 if event["effect"]=="swoosh" else 1))
    out=ep/"intro_keyword_timing.json"
    out.write_text(json.dumps({"version":INTRO_KEYWORD_SFX_VERSION,"source_alignment":str(alignment_path),"cues":cues,
        "sound_effects":{"contract":"story_title_swoosh_plus_boom_per_keyword","cue_count":4,
        "event_count":len(sound_events),"swoosh_lead_seconds":INTRO_KEYWORD_SWOOSH_LEAD_S,
        "events":sound_events},"verified":True},indent=2),encoding="utf-8")
    return out



def validate_frame_cache_receipt(state_dir: Path, cache_root: Path, info: dict) -> dict:
    """Fail closed unless each segment index maps to a durable shared-cache PNG."""
    path = state_dir / "frame_cache_manifest.json"
    if not path.is_file():
        raise RuntimeError(f"adaptive Geko frame cache receipt missing: {path}")
    receipt = json.loads(path.read_text(encoding="utf-8"))
    if receipt.get("schema") != "drs-synctoon-adaptive-frame-cache/1" or not receipt.get("verified"):
        raise RuntimeError(f"adaptive Geko frame cache receipt invalid: {path}")
    expected_root = cache_root.resolve()
    recorded_root = Path(receipt.get("cache_root", "")).resolve()
    if recorded_root != expected_root:
        raise RuntimeError(f"Synctoon used unexpected Geko frame cache: {recorded_root} != {expected_root}")
    frame_map = {str(k): str(v) for k, v in (info.get("frame_key") or {}).items()}
    if receipt.get("frame_index_to_cache_key") != frame_map:
        raise RuntimeError("frame cache receipt does not match the authoritative frame index map")
    entries = receipt.get("entries") or {}
    if len(entries) != int(receipt.get("unique_cached_frames", -1)):
        raise RuntimeError("frame cache unique-entry count does not match its receipt")
    if len(frame_map) != int(receipt.get("frame_count", -1)):
        raise RuntimeError("frame cache frame count does not match the timeline map")
    if sum(int(item.get("timeline_uses", 0)) for item in entries.values()) != len(frame_map):
        raise RuntimeError("frame cache per-key timeline usage does not sum to the frame count")
    segment_frames = (state_dir / "video_frames").resolve()
    for key, item in entries.items():
        cache_png = Path(item.get("cache_png", "")).resolve()
        local_png = Path(item.get("segment_png", "")).resolve()
        if cache_png.parent != expected_root or not cache_png.is_file() or cache_png.stat().st_size <= 0:
            raise RuntimeError(f"missing/invalid shared frame cache PNG for {key}: {cache_png}")
        if not local_png.is_relative_to(segment_frames) or not local_png.is_file() or local_png.stat().st_size <= 0:
            raise RuntimeError(f"missing segment-local frame reference for {key}: {local_png}")
        if not cache_png.with_suffix(".json").is_file():
            raise RuntimeError(f"cache identity sidecar missing for {key}: {cache_png}")
        if item.get("segment_link_method") == "hardlink" and not os.path.samefile(cache_png, local_png):
            raise RuntimeError(f"segment frame is not hard-linked to cache entry {key}")
    unknown = sorted(set(frame_map.values()) - set(entries))
    if unknown:
        raise RuntimeError(f"frame map references cache keys absent from receipt: {unknown[:5]}")
    return receipt


def duration(p):
    return float(subprocess.check_output([FFPROBE,"-v","error","-show_entries","format=duration","-of","default=nw=1:nk=1",str(p)],text=True).strip())

# Geko renders at 2560x1440 (synctoon CharacterManager OUT_W/OUT_H). The plate is
# scaled to exactly that and the transparent QTRLE layer overlays 1:1, so the frames,
# the transparent intermediate, this mux and the FFmpeg cached-effects pass (whose
# composition is already 2560x1440) all stay at 1440p. Keep these in step with the
# compositor - a mismatch here silently letterboxes or crops the character.
SEGMENT_W, SEGMENT_H = 2560, 1440

def validate_background(path):
    """Fail closed on a plate that is missing or has no decodable video stream.

    The plate is the only background the segment will ever get, and a bad one
    silently produces a black or frozen composite that still probes "fine", so it
    is checked here rather than discovered in review.
    """
    p = Path(path)
    if not p.exists():
        hint = ''
        try:
            import sys as _sys
            _sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'synctoon' / 'core' / 'tools'))
            import background_registry as _reg
            hint = '\nAvailable plates: ' + ', '.join(_reg.plate_names())
        except Exception:
            pass
        raise FileNotFoundError(f'--background does not exist: {p}{hint}')
    probe = json.loads(subprocess.check_output([FFPROBE,'-v','error','-select_streams','v:0',
        '-show_entries','stream=width,height,codec_name','-of','json',str(p)],text=True)
        or '{"streams":[]}')
    streams = probe.get('streams') or []
    if not streams:
        raise RuntimeError(f'--background has no video stream: {p}')
    w = int(streams[0].get('width') or 0); h = int(streams[0].get('height') or 0)
    if w < 1280 or h < 720:
        raise RuntimeError(f'--background is too small to composite ({w}x{h}): {p}')
    return {'path': str(p), 'width': w, 'height': h,
            'codec': streams[0].get('codec_name'), 'plate': p.stem}


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument('--script',required=True); ap.add_argument('--audio',required=True)
    ap.add_argument('--background',required=True); ap.add_argument('--name',required=True)
    ap.add_argument('--out-dir',required=True); ap.add_argument('--fps',type=int,default=24)
    ap.add_argument('--effects-output', help='absolute final Remotion-effects output path')
    ap.add_argument('--temp-dir', help='episode-local temporary directory for transient encode files')
    ap.add_argument('--fresh-lipsync', action='store_true', help='discard/rebuild this segment\'s alignment and frame data')
    ap.add_argument('--skip-core',action='store_true')
    a=ap.parse_args(); root=Path(__file__).resolve().parents[2]/'synctoon'/'core'
    run_started=time.perf_counter(); timings={}; current_stage='preflight'; run_error=None; frame_cache_receipt=None; target=None; info=None
    def mark_stage(name, started):
        elapsed=round(time.perf_counter()-started,3)
        timings[name]=elapsed
        print(f"[SYNC_TIMING] {name}={elapsed:.3f}s",flush=True)
    a.script=str(Path(a.script).resolve()); a.audio=str(Path(a.audio).resolve()); source_audio=a.audio; a.background=str(Path(a.background).resolve()); a.out_dir=str(Path(a.out_dir).resolve())
    # A plate that does not exist / has no video stream must fail here, before any
    # Geko frames are generated - not after a wasted 3-minute alignment run.
    background_info=validate_background(a.background)
    print('BACKGROUND_PLATE',json.dumps(background_info))
    segment_dir=Path(a.out_dir)/a.name
    if a.fresh_lipsync and segment_dir.exists():
        # A normal rerun must not inherit an old alignment, CSV, frame map or
        # cached PNGs.  Upstream transcripts/cards/audio remain outside this
        # segment directory and are preserved.
        shutil.rmtree(segment_dir)
    segment_dir.mkdir(parents=True,exist_ok=True)
    state_dir=segment_dir/'synctoon_state'; state_dir.mkdir(parents=True,exist_ok=True)
    if not a.effects_output: a.effects_output=str(segment_dir/f'{a.name}_final_remotion_effects.mp4')
    frame_root=Path(a.temp_dir).resolve() if a.temp_dir else Path(os.environ.get('TMPDIR') or tempfile.gettempdir())
    frame_root.mkdir(parents=True,exist_ok=True)
    frame_dir=Path(tempfile.mkdtemp(prefix='synctoon_bg_',dir=str(frame_root)))
    def checkpoint(stage, **extra):
        data={"segment":a.name,"stage":stage,"updated":time.time(),**extra}
        tmp=state_dir/'render_checkpoint.json.tmp'; tmp.write_text(json.dumps(data,indent=2),encoding='utf-8'); tmp.replace(state_dir/'render_checkpoint.json')
    checkpoint('background_video_direct_no_extraction', background=str(a.background), audio=str(a.audio))
    try:
        from audio_normalization import normalize_peak_0db
        current_stage='audio_normalization'; stage_started=time.perf_counter()
        normalized_audio=segment_dir/f'{a.name}_audio_0db.wav'
        norm_manifest=segment_dir/'audio_normalization.json'
        norm=normalize_peak_0db(a.audio,normalized_audio)
        norm_manifest.write_text(json.dumps(norm,indent=2),encoding='utf-8')
        a.audio=str(normalized_audio)
        mark_stage("audio_normalization",stage_started)
        current_stage='audio_duration_probe'; stage_started=time.perf_counter()
        target=duration(a.audio)
        mark_stage("audio_duration_probe",stage_started)
        # Do not extract the looping background into PNGs. Ep3 method keeps the
        # background as a video input and composites it later with FFmpeg.
        env=os.environ.copy(); env['FFMPEG']=FFMPEG; env['FFPROBE']=FFPROBE; env['SYNCTOON_TRANSPARENT']='1'; env['SYNCTOON_SEGMENT_ID']=a.name; env['SYNCTOON_WORK_DIR']=str(state_dir); env['SYNCTOON_BACKGROUND_FRAMES']=''; env['SYNCTOON_BLINK']='1'; env['SYNCTOON_GEKO_FRAME_CACHE_DIR']=str((root/'images'/'characters'/'geko'/'frame_cache').resolve()); env['PYTHONPATH']=str(root)+os.pathsep+env.get('PYTHONPATH','')
        if a.fresh_lipsync:
            env['SYNCTOON_FORCE_FRESH_ALIGNMENT']='1'
        # Whisper alignment defaults to CPU/int8 for EVERY segment, not just
        # comments. This box has 8 GB of VRAM and Gemma 4 routinely holds
        # several GB, so a CUDA whisper init inside core.py fails to allocate and
        # dies with 0xC0000409 (STATUS_STACK_BUFFER_OVERRUN) BEFORE printing
        # anything - which looks like a crash in our own code and is not. The
        # CPU/int8 path is the stable one; a segment is only 10-20 seconds of
        # speech, so the cost is negligible.
        #
        # NOTE: this used to also set SYNCTOON_NEUTRAL_VISUALS=1, which pinned
        # every segment to emotion=happy, body=explain and gaze=M. Every episode
        # rendered that way, so no gesture or emotion ever reached the screen and
        # the whole sad mouth family was dead. The whisper device is a MEMORY
        # decision and has nothing to do with the visual pass - do not re-couple
        # them. Neutral visuals now only happen if the caller asks for them, or
        # per field via core.py's own _safe_visual fallback when Gemma 4 cannot answer.
        if 'WHISPER_DEVICE' not in env:
            env['WHISPER_DEVICE']='cpu'; env['WHISPER_COMPUTE_TYPE']='int8'
        if 'WHISPER_MODEL' not in env:
            env['WHISPER_MODEL']='base.en'
        cmd=[os.environ.get('SYNCTOON_PYTHON',r'F:/ComfyUI_windows_portable/python_embeded/python.exe'),str(root/'create_animation.py'),'--script',a.script,'--audio',a.audio,'--name',a.name,'--out-dir',str(segment_dir),'--fps',str(a.fps),'--skip-video']
        if a.skip_core: cmd.append('--skip-core')
        print('RUN',' '.join(cmd)); current_stage='synctoon_alignment_and_frame_generation'; stage_started=time.perf_counter(); subprocess.run(cmd,cwd=root,env=env,check=True); mark_stage("synctoon_alignment_and_frame_generation",stage_started)
        checkpoint('geko_frames_generated', state_dir=str(state_dir))
        generated=root/'videos'/f'{a.name}.mp4'
        lipsync_dir=segment_dir/'lipsync'; lipsync_dir.mkdir(parents=True,exist_ok=True)
        required_state = [state_dir/artifact for artifact in ('output_test.json','frameCreationInfo.json','video_frames_info.csv','frame_timing_manifest.json','alignment_manifest.json','frame_cache_manifest.json')]
        missing = [str(p) for p in required_state if not p.exists()]
        if missing:
            raise RuntimeError('FAIL-CLOSED: segment-local Synctoon state missing: ' + ', '.join(missing))
        info=json.loads((state_dir/'frameCreationInfo.json').read_text(encoding='utf-8'))
        frame_cache_receipt=validate_frame_cache_receipt(state_dir,root/'images'/'characters'/'geko'/'frame_cache',info)
        for src_art in required_state:
            shutil.copy2(src_art,lipsync_dir/src_art.name)
        alignment_path=segment_dir/'whisper.alignment.json'
        if not alignment_path.exists():
            raise RuntimeError(f'FAIL-CLOSED: fresh segment alignment missing: {alignment_path}')
        shutil.copy2(alignment_path,lipsync_dir/'whisper.alignment.json')
        if (root/'output_test.json').exists() or (root/'frameCreationInfo.json').exists() or (root/'video_frames_info.csv').exists():
            print('SEGMENT_ISOLATION_OK: shared root state is ignored')
        current_stage='frame_map_and_numbered_png_staging'; stage_started=time.perf_counter()
        # Rebuild a true transparent Synctoon intermediate from the verified
        # frame map. Segment PNGs are hard links to globally cached images.
        alpha_dir=frame_dir/'alpha'; alpha_dir.mkdir()
        for idx in sorted(info['frame_key'], key=lambda x:int(x)):
            key=info['frame_key'][idx]
            src=state_dir/'video_frames'/f'{key}.png'
            if not src.is_file(): raise RuntimeError(f'frame map points to missing cached image: {src}')
            shutil.copy2(src, alpha_dir/f'{int(idx):06d}.png')
        mark_stage("frame_map_and_numbered_png_staging",stage_started)
        alpha=frame_dir/'synctoon_transparent.mov'
        raw_frame_duration=len(info['frame_key'])/a.fps
        alpha_ratio=target/raw_frame_duration
        current_stage='ffmpeg_transparent_qtrle_encode'; stage_started=time.perf_counter()
        subprocess.run([FFMPEG,'-y','-v','error','-framerate',str(a.fps),'-i',str(alpha_dir/'%06d.png'),'-vf',f'setpts={alpha_ratio:.12f}*PTS','-t',f'{target:.6f}','-c:v','qtrle','-pix_fmt','argb',str(alpha)],check=True)
        mark_stage("ffmpeg_transparent_qtrle_encode",stage_started)
        final=segment_dir/f'{a.name}.mp4'; final.parent.mkdir(parents=True,exist_ok=True)
        durable_alpha=final.with_name(final.stem+'_transparent.mov')
        # Atomic + verified copy. QuickTime writes its moov atom LAST, so a copy
        # that is interrupted (kill, sharing violation, disk hiccup) leaves a
        # file that looks plausible by size but cannot be opened - and the
        # failure then surfaces 5+ minutes later in the composite as a bare
        # "moov atom not found", with the real cause lost. Stage to .tmp,
        # compare byte counts, probe the duration, then swap in atomically.
        _tmp_alpha=durable_alpha.with_name(durable_alpha.name+'.tmp')
        try:
            shutil.copy2(alpha,_tmp_alpha)
            src_bytes=alpha.stat().st_size; dst_bytes=_tmp_alpha.stat().st_size
            if src_bytes!=dst_bytes:
                raise RuntimeError(f'transparent alpha copy truncated: {dst_bytes} of {src_bytes} bytes')
            _tmp_dur=duration(_tmp_alpha)
            if not (_tmp_dur>0):
                raise RuntimeError(f'transparent alpha copy has no readable duration: {_tmp_dur}')
            os.replace(_tmp_alpha,durable_alpha)
        except Exception:
            try: _tmp_alpha.unlink()
            except OSError: pass
            raise
        print(f'TRANSPARENT_ALPHA_OK {durable_alpha} {src_bytes} bytes {_tmp_dur:.3f}s',flush=True)
        intro_sfx_manifest=None
        episode_dir=Path(a.out_dir).resolve().parent
        custom_original=is_original_drgekoz_episode(episode_dir)
        # Loop/crop the video plate and overlay transparent Synctoon in the
        # same FFmpeg pass that muxes the authoritative audio.
        fc=f'[0:v]scale={SEGMENT_W}:{SEGMENT_H}:force_original_aspect_ratio=increase,crop={SEGMENT_W}:{SEGMENT_H},trim=duration={target:.6f},setpts=PTS-STARTPTS[bg];[1:v]trim=duration={target:.6f},setpts=PTS-STARTPTS[geko];[bg][geko]overlay=0:0:shortest=1,format=yuv420p[v]'
        current_stage='ffmpeg_background_audio_composite'; stage_started=time.perf_counter()
        subprocess.run([FFMPEG,'-y','-v','error','-stream_loop','-1','-i',a.background,'-i',str(alpha),'-i',a.audio,'-filter_complex',fc,'-map','[v]','-map','2:a:0','-t',f'{target:.6f}','-r',str(a.fps),'-c:v','h264_nvenc','-preset','p7','-cq','28','-b:v','0','-c:a','aac','-b:a','192k','-ar','48000','-shortest','-movflags','+faststart',str(final)],check=True)
        mark_stage("ffmpeg_background_audio_composite",stage_started)
        print('TRANSPARENT_INTERMEDIATE',durable_alpha)
        print('FINAL',final)
        if a.effects_output:
            effects=Path(a.effects_output).resolve(); effects.parent.mkdir(parents=True,exist_ok=True)
            before=effects.stat().st_mtime_ns if effects.exists() else 0
            effects_script=Path(__file__).with_name('render_synctoon_remotion_effects.py')
            cues_json=None
            if a.name=="intro" and not custom_original:
                episode_root=Path(a.out_dir).resolve().parent
                cues_json=_align_intro_keyword_cues(episode_root,alignment_path)
                cues= json.loads(Path(cues_json).read_text(encoding='utf-8')).get('cues',[])
                if len(cues)!=4: raise RuntimeError('intro requires exactly four distinct timed keyword cues')
            elif a.name=="intro" and custom_original:
                cues_json=ensure_original_keyword_cues(Path(a.out_dir).resolve().parent,alignment_path)
                required='written by split node'
                transcript_spoken=Path(a.script).read_text(encoding='utf-8').casefold()
                if required not in transcript_spoken: raise RuntimeError('original intro attribution must state written by Split Node')
            fxcmd=[os.environ.get('SYNCTOON_PYTHON',r'F:/ComfyUI_windows_portable/python_embeded/python.exe'),str(effects_script),'--input',str(final),'--output',str(effects),'--label',a.name+'_effects']
            if cues_json: fxcmd += ['--key-word-cues-json',str(cues_json)]
            current_stage='ffmpeg_cached_effect_pass'; stage_started=time.perf_counter()
            subprocess.run(fxcmd,check=True,cwd=effects_script.parent)
            mark_stage("ffmpeg_cached_effect_pass",stage_started)
            if not effects.exists() or effects.stat().st_mtime_ns <= before:
                raise RuntimeError(f'FFmpeg cached-effects output was not replaced: {effects}')
            effects_receipt=json.loads(Path(str(effects)+'.effects.json').read_text(encoding='utf-8'))
            if not effects_receipt.get('verified') or effects_receipt.get('backend')!='ffmpeg_cached_loop':
                raise RuntimeError('FFmpeg cached-effects receipt missing or invalid')
            intro_sfx_manifest=None
            if a.name=="intro" and custom_original:
                keyword_manifest=Path(a.out_dir).resolve().parent/"intro_keyword_timing.json"
                kw=json.loads(keyword_manifest.read_text(encoding="utf-8"))
                if not kw.get("verified") or len(kw.get("cues",[]))!=4 or (kw.get("sound_effects") or {}).get("event_count")!=8:
                    raise RuntimeError("original intro word-synced keyword cue manifest failed validation")
                (segment_dir/"original_intro_keyword_evidence.json").write_text(json.dumps({"verified":True,"cue_count":4,"event_count":8,"alignment":kw.get("source_alignment"),"overlay_disabled":"text-card intro; no keyword overlay requested"},indent=2),encoding="utf-8")
            if a.name=="intro" and not custom_original:
                intro_sfx_manifest=segment_dir/'intro_keyword_audio_manifest.json'
                if not intro_sfx_manifest.exists(): raise RuntimeError('intro keyword SFX audio evidence manifest missing')
                proof=json.loads(intro_sfx_manifest.read_text(encoding='utf-8'))
                if not proof.get('verified') or proof.get('cue_count')!=4 or proof.get('event_count')!=8 or proof.get('audio_stream_count',0)<1:
                    raise RuntimeError('intro SFX audio evidence did not verify four synchronized swoosh/boom pairs')
            print('EFFECTS_FINAL',effects)
        timing_manifest=json.loads((state_dir/'frame_timing_manifest.json').read_text(encoding='utf-8'))
        checklist={"segment":a.name,"transcript":a.script,"authoritative_audio":source_audio,"normalized_audio":a.audio,"audio_normalization":str(norm_manifest),"background":a.background,"background_plate":background_info["plate"],"background_info":background_info,"work_dir":str(state_dir),"fresh_alignment":bool(a.fresh_lipsync),"alignment_manifest":str(state_dir/'alignment_manifest.json'),"alignment_json":str(alignment_path),"frame_timing_manifest":str(state_dir/'frame_timing_manifest.json'),"blink_enabled":env.get('SYNCTOON_BLINK','1')=='1',"blink_rows_inserted":timing_manifest.get('blink',{}).get('inserted_rows'),"transparent_intermediate":str(durable_alpha),"background_composite":str(final),"effects_pass":str(a.effects_output),"effects_backend":"ffmpeg_cached_loop","effects_receipt":str(Path(str(a.effects_output)+'.effects.json')),"audio_mux_same_pass":True,"adaptive_frame_cache_manifest":str(state_dir/'frame_cache_manifest.json'),"frame_cache":{"schema":frame_cache_receipt.get('schema'),"renderer_version":frame_cache_receipt.get('renderer_version'),"cache_root":frame_cache_receipt.get('cache_root'),"unique_frames":frame_cache_receipt.get('unique_cached_frames'),"timeline_frames":frame_cache_receipt.get('frame_count'),"hits":frame_cache_receipt.get('cache_hits'),"misses":frame_cache_receipt.get('cache_misses'),"hardlinks":frame_cache_receipt.get('segment_hardlinks'),"verified":frame_cache_receipt.get('verified')},"timing_manifest":str(segment_dir/'segment_timing.json'),"stage_timings_seconds":dict(timings),"independent_segment_directory":str(segment_dir),"verified":True}
        if intro_sfx_manifest:
            checklist.update({"intro_keyword_timing":str(Path(a.out_dir).resolve().parent/'intro_keyword_timing.json'),
                              "intro_keyword_audio_manifest":str(intro_sfx_manifest),
                              "intro_keyword_sfx_pairs":4,"intro_keyword_sfx_events":8})
        # Record which mouth engine ran and what it actually selected, so an audit
        # can prove the Rhubarb pass reached this segment and that no retired or
        # rest-only shape leaked into the render. Derived from the frame timeline
        # core.py wrote, so it is evidence rather than a claim.
        frame_csv=state_dir/'video_frames_info.csv'
        shapes={}; mouth_emotions={}
        if frame_csv.exists():
            with frame_csv.open(encoding='utf-8') as fh:
                for row in csv.DictReader(fh):
                    n=row.get('Mouth_Name','') or ''
                    shapes[n]=shapes.get(n,0)+1
                    e=row.get('Mouth_Emotion','') or ''
                    mouth_emotions[e]=mouth_emotions.get(e,0)+1
        valid={'A','B','C','D','E','F','G','H','X','TH','th'}
        seen=sorted({n.rsplit('_',1)[0] for n in shapes})
        checklist.update({
            "lipsync_engine": "rhubarb-lip-sync" if seen and all(s in valid for s in seen) else "arpabet",
            "mouth_shapes": dict(sorted(shapes.items())),
            "mouth_emotions": mouth_emotions,
            "mouth_shapes_unexpected": sorted(s for s in seen if s not in valid),
            "idle_shape_frames": shapes.get('X_h',0)+shapes.get('X_s',0),
        })
        (segment_dir/'segment_checklist.json').write_text(json.dumps(checklist,indent=2),encoding='utf-8')
    except BaseException as exc:
        run_error=f"{type(exc).__name__}: {exc}"
        raise
    finally:
        total_seconds=round(time.perf_counter()-run_started,3)
        timing_path=segment_dir/'segment_timing.json'
        timing_payload={"schema":"drs-synctoon-stage-timing/1","segment":a.name,
                        "status":"failed" if run_error else "complete","failure_stage":current_stage if run_error else None,
                        "error":run_error,"total_seconds":total_seconds,"stage_seconds":dict(timings),
                        "audio_duration_seconds":target,"fps":a.fps,
                        "frame_count":len((info or {}).get('frame_key',{})),
                        "frame_cache":({k:frame_cache_receipt.get(k) for k in ("cache_root","frame_count","unique_cached_frames","cache_hits","cache_misses","segment_hardlinks","segment_copy_fallbacks","verified")} if frame_cache_receipt else None),
                        "outputs":{"transparent_intermediate":str(segment_dir/f'{a.name}_transparent.mov'),
                                   "background_composite":str(segment_dir/f'{a.name}.mp4'),
                                   "effects_pass":str(Path(a.effects_output).resolve()),"effects_receipt":str(Path(str(a.effects_output)+'.effects.json').resolve())}}
        timing_tmp=timing_path.with_name(timing_path.name+f'.{os.getpid()}.tmp')
        try:
            timing_tmp.write_text(json.dumps(timing_payload,indent=2),encoding='utf-8')
            os.replace(timing_tmp,timing_path)
            print(f"[SYNC_TIMING] total={total_seconds:.3f}s status={timing_payload['status']} manifest={timing_path}",flush=True)
        except Exception as timing_exc:
            timing_tmp.unlink(missing_ok=True)
            if run_error is None:
                raise
            print(f"[SYNC_TIMING] failed to write timing receipt: {timing_exc}",flush=True)
        # Windows can briefly retain an image2 handle after ffmpeg exits.
        # Retry cleanup so transient alpha PNGs never become episode assets.
        import gc
        gc.collect()
        for _ in range(5):
            shutil.rmtree(frame_dir,ignore_errors=True)
            if not frame_dir.exists():
                break
            time.sleep(1)
        if frame_dir.exists():
            print('WARN transient cleanup pending:',frame_dir,flush=True)

if __name__=='__main__': main()
