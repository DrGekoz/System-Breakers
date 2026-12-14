import os,re,shutil,subprocess,tempfile
from pathlib import Path
from PIL import Image
D=Path(r'F:/aaaaaVIBECODING/System Breakers/rhubarb-lip-sync/split node narrator lip sync refs/narration lip sync')
ref=D/'narration_lip_sync_A.png'
targets=[('B','head turned 3 percent left'),('D','head turned 3 percent right'),('F','head turned 3 percent left'),('H','head turned 3 percent right')]
src=Path.home()/'.codex'
for shape,motion in targets:
 out=D/f'narration_lip_sync_{shape}.png'; backup=out.with_suffix('.png.before_headturn.bak')
 home=Path(tempfile.mkdtemp(prefix='codex-headturn-'))
 try:
  for n in ('auth.json','config.toml'):
   if (src/n).exists(): shutil.copy2(src/n,home/n)
  prompt=f'''/imagegen Create one single clean cinematic 2D narrator reference image. Use the attached A mouth-state image as the sole reference for the exact same person, identity, art style, framing, camera, lighting, hair, clothing, background, colors, and resolution. Change only the mouth to the Rhubarb {shape} mouth shape: preserve the exact original {shape} articulation. Add only a very subtle {motion}; keep the face centered and everything else identical. No text, labels, collage, extra people, alternate views, watermark, or redesigned character.'''
  env=os.environ.copy(); env['CODEX_HOME']=str(home)
  p=subprocess.run([r'C:/nvm4w/nodejs/codex.cmd','exec','--skip-git-repo-check','-s','danger-full-access','-i',str(ref),'-'],input=prompt,text=True,capture_output=True,env=env,timeout=600)
  text=p.stdout+'\n'+p.stderr
  paths=re.findall(r'(?i)([A-Za-z]:[\\/][^\r\n"` ]+\.png)',text)
  paths += [str(x) for x in (home/'generated_images').rglob('*.png')] if (home/'generated_images').exists() else []
  valid=[]
  for x in paths:
   q=Path(x)
   try:
    if q.exists() and q.stat().st_size>1000 and Image.open(q).format: valid.append(q)
   except: pass
  if not valid: raise RuntimeError(text[-2000:])
  shutil.copy2(out,backup)
  shutil.copy2(valid[-1],out)
  print('[OK]',out,'backup',backup,'size',out.stat().st_size,flush=True)
 finally: shutil.rmtree(home,ignore_errors=True)
