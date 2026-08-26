import json, subprocess, sys, shutil
from pathlib import Path

EP=Path(sys.argv[1]); theme=sys.argv[2] if len(sys.argv)>2 else 'yellow'
VIDEO=EP/'video'; ROOT=Path('F:/aaaaaVIBECODING/System Breakers/remotion-renderer')
manifest=VIDEO/'terminal_manifest.json'; data=json.loads(manifest.read_text())
# Render in 20-minute chunks. Remotion receives the complete manifest and
# absolute frame ranges, so line timings remain global and exact.
with open(manifest) as f: pass
fps=24; chunk=20*60*fps
# derive duration from terminal lines, with audio as authoritative fallback
lines=data.get('terminal',{}).get('lines',[])
end=max((float(x.get('end',0)) for x in lines),default=0)
for k in ('duration','durationSec','duration_seconds'):
    if data.get(k): end=max(end,float(data[k]))
frames=int(end*fps)+1
outdir=VIDEO/'remotion_chunks'; outdir.mkdir(exist_ok=True)
parts=[]
for start in range(0,frames,chunk):
    stop=min(frames-1,start+chunk-1); out=outdir/f'part_{start:07d}_{stop:07d}.mp4'
    if not out.exists() or out.stat().st_size<5000:
        cmd=['C:/nvm4w/nodejs/npx.cmd','remotion','render','TerminalPromptVideo',str(out),'--props',str(manifest),'--frames',f'{start}-{stop}','--muted','--concurrency','8','--timeout','120000','--gl','angle']
        print('[CHUNK]',start,stop,flush=True)
        r=subprocess.run(cmd,cwd=ROOT)
        if r.returncode or not out.exists(): raise SystemExit(f'chunk failed {start}-{stop}')
    parts.append(out)
concat=outdir/'concat.txt'
concat.write_text(''.join("file '"+p.as_posix().replace("'","'\\''")+"'\n" for p in parts))
video=VIDEO/'ep001.mp4'; silent=outdir/'video_silent.mp4'
r=subprocess.run(['ffmpeg','-y','-v','error','-f','concat','-safe','0','-i',str(concat),'-c','copy',str(silent)])
if r.returncode: raise SystemExit('video concat failed')
mix=EP/'audio'/'mix.wav'
r=subprocess.run(['ffmpeg','-y','-v','error','-i',str(silent),'-i',str(mix),'-map','0:v:0','-map','1:a:0','-c:v','copy','-c:a','aac','-b:a','192k','-shortest',str(video)])
if r.returncode: raise SystemExit('audio mux failed')
print('[DONE]',video)
