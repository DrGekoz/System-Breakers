raise SystemExit("Deprecated: use master_episode_pipeline.py --assemble; final renderer consumes tts_manifest directly.")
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
B=Path(r'F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories'); E=B/'episodes/episode_003'; tmp=E/'_assembly_inputs'; tmp.mkdir(exist_ok=True)
m=json.loads((E/'tts_manifest.json').read_text(encoding='utf-8')); warning=E/'warning_video.mp4'; intro=E/'synctoon/episode_003_intro_effects.mp4'; black=E/'black_3s_sfx.mp4'; music=B/'cache/music/everything_is_dead-dark-ambient-horror-581263.mp3'
lines=[warning,intro,black]
for s in range(1,6):
 lines.append(E/'titles'/f'clip_{s:02d}.mp4'); lines += [E/'story_clips'/f'part_{p["part"]:03d}.mp4' for p in m['parts'] if p['story']==s]
norm=[]
for i,p in enumerate(lines):
 q=tmp/f'{i:03d}.mp4'; has_audio=bool(subprocess.run([FFPROBE,'-v','error','-select_streams','a:0','-show_entries','stream=index','-of','csv=p=0',str(p)],capture_output=True,text=True).stdout.strip())
 cmd=[FFMPEG,'-y','-v','error','-i',str(p)]
 if not has_audio: cmd += ['-f','lavfi','-i','anullsrc=r=48000:cl=stereo']
 cmd += ['-map','0:v:0','-map',('0:a:0' if has_audio else '1:a:0'),'-vf','scale=2560:1440:force_original_aspect_ratio=decrease,pad=2560:1440:(ow-iw)/2:(oh-ih)/2,format=yuv420p,fps=30','-c:v','hevc_nvenc','-preset','p1','-b:v','8M','-c:a','aac','-b:a','192k','-ar','48000','-shortest',str(q)]
 subprocess.run(cmd,check=True,timeout=900); norm.append(q)
lf=E/'episode_003_concat.txt'; lf.write_text(''.join(f"file '{str(p)}'\n" for p in norm),encoding='utf-8'); inter=E/'episode_003_concat.mp4'; out=E/'episode_003_final.mp4'
subprocess.run([FFMPEG,'-y','-v','error','-f','concat','-safe','0','-i',str(lf),'-c','copy',str(inter)],check=True,timeout=1800)
subprocess.run([FFMPEG,'-y','-v','error','-i',str(inter),'-stream_loop','-1','-i',str(music),'-filter_complex','[0:a]aresample=48000[voice];[1:a]aresample=48000,volume=0.16[music];[voice][music]amix=inputs=2:duration=first:dropout_transition=2[a]','-map','0:v','-map','[a]','-c:v','hevc_nvenc','-preset','p7','-rc','vbr','-cq','28','-b:v','0','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-ar','48000','-movflags','+faststart',str(out)],check=True,timeout=3600)
print(out)
