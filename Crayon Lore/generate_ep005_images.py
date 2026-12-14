import json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).parent))
import providers
root=Path(__file__).parent; ep=root/'episodes'/'ep005'; data=json.loads((ep/'python'/'image_manifest.json').read_text())
cast=root/'cast_refs'/'crayon_diet'; out=ep/'images'; out.mkdir(parents=True,exist_ok=True)
for r in data['shots']:
 n=int(r['shot']); p=out/f'shot_{n:03d}.png'
 if p.is_file() and p.stat().st_size>1000: print(f'[SKIP] {n}'); continue
 refs=[]
 for name in r.get('refs',[]):
  q=cast/Path(name).name
  if q.is_file(): refs.append(str(q))
 prompt=r['prompt']+'\nStylized painterly 3D animation, bold inked outlines, cel-shaded graphic-novel texture, gritty weathered surfaces, dramatic rim lighting, saturated slightly-dirty colors, cinematic video-game concept art finish, NO TEXT, no words, no letters, no captions, no watermarks, no logos'
 print(f'[GEN] EP005 shot {n}',flush=True)
 ok=providers.generate_image(prompt,n,str(p),backend='local',model='krea2-turbo',ref_images=refs,width=1280,height=720,timeout=900)
 if not ok: raise SystemExit(f'failed shot {n}')
print('[OK] EP005 images complete')
