import json, subprocess, sys, shutil
from pathlib import Path
import os
EP=Path(r'F:\aaaaaVIBECODING\System Breakers\Crayon Lore\episodes\ep003')
R=Path(r'F:\aaaaaVIBECODING\System Breakers\remotion-renderer')
manifest=json.loads((R/'manifest_input.json').read_text(encoding='utf-8'))
manifest.pop('backgroundVideo',None)
manifest['overlayOnly']=True
manifest['audioMix']=None
# The overlay still needs its SFX assets. Keep them in the episode folder and
# stage them into Remotion's public tree for this render.
src_sfx=Path(r'F:\aaaaaVIBECODING\System Breakers\cinematic_sounds')
dst_sfx=R/'public'/'cinematic_sounds'
if src_sfx.is_dir():
    shutil.copytree(src_sfx,dst_sfx,dirs_exist_ok=True)
chap_src=EP/'parallax_chapters'
chap_dst=R/'public'/'artwork'
chap_dst.mkdir(parents=True,exist_ok=True)
if chap_src.is_dir():
    for p in chap_src.glob('chap_*.mp4'):
        shutil.copy2(p,chap_dst/p.name)
import importlib.util
spec=importlib.util.spec_from_file_location('wire',r'F:\aaaaaVIBECODING\System Breakers\Crayon Lore\remotion_wire.py')
wire=importlib.util.module_from_spec(spec); spec.loader.exec_module(wire)
overlay=EP/'video'/'remotion_overlay.webm'
final=EP/'video'/'ep003.mp4'
if overlay.exists(): overlay.unlink()
if not wire._run_remotion(manifest,str(overlay),R,transparent=True): raise SystemExit('overlay render failed')
cmd=['ffmpeg','-y','-v','error','-i',str(EP/'video'/'timeline.mp4'),'-i',str(overlay),'-i',str(EP/'audio'/'mix.wav'),'-filter_complex','[0:v][1:v]overlay=0:0:format=auto[v]','-map','[v]','-map','2:a:0','-c:v','hevc_nvenc','-preset','p7','-rc','vbr','-cq','26','-b:v','0','-c:a','aac','-b:a','192k','-shortest',str(final)]
r=subprocess.run(cmd,capture_output=True,text=True,timeout=7200)
if r.returncode: print(r.stderr[-2000:]); raise SystemExit(r.returncode)
print(final, final.stat().st_size)
