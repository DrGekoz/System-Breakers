#!/usr/bin/env python3
"""DSSC adapter for AI-DJ-Mixing-System.
Converts generated Aria WAVs to MP3, runs the upstream DJ pipeline, and copies
its mix artifacts into the DSSC episode directory.
"""
import argparse, json, os, shutil, subprocess
from pathlib import Path

HERE=Path(__file__).resolve().parent
DJ=HERE/'AI-DJ-Mixing-System'


def _tool(name):
    """Return an executable path that Windows Python can launch reliably.

    WinGet exposes FFmpeg through a symlink in WinGet/Links.  Bash can execute
    that link, but CreateProcess used by Python 3.11 can raise WinError 2 for
    it.  Resolve the link to the real .exe before spawning child processes.
    """
    found=shutil.which(name)
    if not found:
        raise RuntimeError(f'{name} is not available on PATH')
    path=Path(found)
    try:
        resolved=Path(os.path.realpath(path))
    except OSError:
        resolved=path
    if resolved.is_file():
        return str(resolved)
    return str(path)

FFMPEG=_tool('ffmpeg')
FFPROBE=_tool('ffprobe')

def _duration(path):
    out=subprocess.check_output([FFPROBE,'-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(path)],text=True)
    return float(out.strip())

def _input_wavs(ep,allow_unmastered=False):
    if not allow_unmastered:
        contract=json.loads((ep/'episode.json').read_text(encoding='utf-8')) if (ep/'episode.json').is_file() else {}
        rows=(contract.get('mastering') or {}).get('tracks') or []
        if not rows: raise RuntimeError('AI-DJ requires DSSC mastering outputs from the bitwize-music-studio engine')
        rows=sorted(rows,key=lambda x:int(x['index']))
        wavs=[Path(str(x.get('output'))) for x in rows]
        wavs=[p if p.is_absolute() else ep/p for p in wavs]
        if any(not p.is_file() for p in wavs): raise RuntimeError('AI-DJ mastering output missing: '+','.join(str(p) for p in wavs if not p.is_file()))
        return wavs
    # Even when the caller allows unmastered input (resume/skip-mastering),
    # prefer the verified mastered directory. Never mix .source files or both
    # a source and its mastered counterpart.
    mastered=sorted((ep/'tracks'/'mastered').glob('*.wav'))
    mastered=[p for p in mastered if not p.name.endswith('.source.wav') and p.stat().st_size >= 1000]
    if mastered:
        return mastered
    wavs=sorted(p for p in (ep/'tracks').glob('*.wav') if not p.name.endswith('.source.wav'))
    wavs += sorted((ep/'tracks').glob('*.mp3'))
    if not wavs: raise RuntimeError('No DSSC Suno tracks found')
    return wavs

def simple_crossfade(ep, wavs, fade_seconds=5.0):
    """Create a continuous mix with each mastered input played exactly once.

    The legacy acrossfade path shortened the set and, during resume runs,
    could make source/mastered duplication hard to detect. DSSC duration is
    authoritative, so concatenate the verified mastered files without replay
    or implicit looping.
    """
    out=ep/'continuous_mix.mp3'
    manifest=ep/'continuous_mix_inputs.txt'
    manifest.write_text(''.join("file '"+str(p).replace('\\\\','/')+"'"+chr(10) for p in wavs),encoding='utf-8')
    subprocess.run([FFMPEG,'-y','-f','concat','-safe','0','-i',str(manifest),'-vn','-codec:a','libmp3lame','-b:a','320k',str(out)],check=True)
    return out

def main():
    ap=argparse.ArgumentParser(); ap.add_argument('--episode',required=True); ap.add_argument('--title',required=True); ap.add_argument('--python',default='python'); ap.add_argument('--allow-unmastered',action='store_true'); ap.add_argument('--mixing-style',choices=['ffmpeg-crossfade','ai-mixing'],default='ffmpeg-crossfade'); ap.add_argument('--ai-mixing',action='store_true'); args=ap.parse_args()
    ep=Path(args.episode); songs=DJ/'songs'; songs.mkdir(exist_ok=True); out=DJ/'output'; out.mkdir(exist_ok=True)
    for old in list(songs.glob('track_*.mp3'))+list(songs.glob('dssc_*.mp3')):
        old.unlink()
    for old in ('mix.mp3','final_mix.mp3','analyzed_setlist.json','mixing_plan.json','structure_data.json'):
        p=out/old
        if p.exists(): p.unlink()
    wavs=_input_wavs(ep,args.allow_unmastered)
    if not args.ai_mixing and args.mixing_style != 'ai-mixing':
        simple_crossfade(ep,wavs,5.0)
        print(ep/'continuous_mix.mp3')
        return
    source_manifest=[]
    for n,wav in enumerate(wavs,1):
        mp3=songs/(f'track_{n:02d}.mp3'); subprocess.run([FFMPEG,'-y','-i',str(wav),'-codec:a','libmp3lame','-q:a','2',str(mp3)],check=True,capture_output=True); source_manifest.append({'index':n,'wav':str(wav),'mp3':str(mp3)})
    (ep/'mix_input_manifest.json').write_text(json.dumps({'mastered':not args.allow_unmastered,'tracks':source_manifest},indent=2)+'\n',encoding='utf-8')
    prompt=f'Create a continuous long-form mix from all DSSC tracks for: {args.title}. Preserve the supplied track order, use phrase-aware beat-grid transitions, harmonic compatibility, gradual energy flow, and tasteful echo-out transitions.'
    r=subprocess.run([args.python,'run_pipeline.py'],cwd=DJ,input=prompt+'\n',text=True,capture_output=True,timeout=86400)
    (ep/'ai_dj_stdout.log').write_text(r.stdout+'\n'+r.stderr,encoding='utf-8')
    if r.returncode: raise SystemExit(r.returncode)
    out=DJ/'output'; mix=next((p for p in [out/'mix.mp3',out/'final_mix.mp3'] if p.exists()),None)
    if not mix: raise SystemExit('AI-DJ completed without output/mix.mp3')
    source_seconds=sum(_duration(w) for w in wavs); mix_seconds=_duration(mix)
    if len(wavs)==1 and mix_seconds < source_seconds*0.95: raise SystemExit(f'AI-DJ mix truncated single track: source={source_seconds:.3f}s mix={mix_seconds:.3f}s')
    plan_path=out/'mixing_plan.json'
    if not plan_path.is_file(): raise SystemExit('AI-DJ completed without mixing_plan.json')
    plan=json.loads(plan_path.read_text(encoding='utf-8')).get('mixing_plan') or []
    allowed={f'track_{i:02d}' for i in range(1,len(wavs)+1)}
    refs={str(x.get('to_track')) for x in plan}|{str(x.get('from_track')) for x in plan if x.get('from_track')}
    if not refs.issubset(allowed): raise SystemExit(f'AI-DJ mixing plan references stale tracks: {sorted(refs-allowed)}')
    shutil.copy2(mix,ep/'continuous_mix.mp3')
    for name in ('analyzed_setlist.json','mixing_plan.json','structure_data.json'):
        src=out/name
        if src.exists(): shutil.copy2(src,ep/name)
    print(ep/'continuous_mix.mp3')

if __name__=='__main__': main()
