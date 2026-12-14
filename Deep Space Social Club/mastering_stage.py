"""DSSC mastering adapter using the bitwize-music-studio mastering engine."""
from __future__ import annotations
import os, subprocess, sys
from pathlib import Path
HERE=Path(__file__).resolve().parent
VENDOR=HERE/'vendor_mastering'
sys.path.insert(0,str(VENDOR))
from master_tracks import master_track, load_genre_presets

def _genre_key(value):
    s=str(value or 'electronic').lower().replace('_','-').replace(' ','-')
    aliases={'dnb':'drum-and-bass','drum-n-bass':'drum-and-bass','drum-and-bass':'drum-and-bass'}
    return aliases.get(s,s)

def apply_mastering(episode_dir, reference=None, manifest_name='mastering_manifest.json'):
    ep=Path(episode_dir); src=ep/'tracks'; out=src/'mastered'; out.mkdir(parents=True,exist_ok=True)
    genre=_genre_key(os.getenv('DSSC_MASTERING_GENRE','electronic'))
    presets=load_genre_presets(); preset=presets.get(genre) or presets.get('electronic') or {}
    rows=[]
    for source in sorted(src.glob('*.mp3'))+sorted(src.glob('*.wav')):
        if source.parent==out or source.name.endswith('.safe.wav'): continue
        wav=src/(source.stem+'.source.wav')
        if source.suffix.lower()!='.wav':
            subprocess.run(['ffmpeg','-y','-v','error','-i',str(source),'-ar','44100','-ac','2',str(wav)],check=True)
        else: wav=source
        target=out/(source.stem+'.wav')
        result=master_track(wav,target,preset=preset,ceiling_db=-1.0)
        rows.append({'index':len(rows)+1,'input':str(source),'output':str(target),'engine':'bitwize-music-studio','genre':genre,'metrics':result})
    if not rows: raise RuntimeError(f'No DSSC audio tracks found in {src}')
    manifest={'engine':'bitwize-music-studio','genre':genre,'reference':str(reference) if reference else None,'tracks':rows}
    (ep/manifest_name).write_text(__import__('json').dumps(manifest,indent=2)+'\n',encoding='utf-8')
    return manifest
