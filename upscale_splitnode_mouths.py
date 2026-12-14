from pathlib import Path
import subprocess, tempfile, shutil
ROOT=Path(r'F:/aaaaaVIBECODING/System Breakers')
base=ROOT/'rhubarb-lip-sync'/'split node narrator lip sync refs'
model=Path(r'F:/ComfyUI_windows_portable/ComfyUI/models/upscale_models/RealESRGAN_x2plus.pth')
py=Path(r'F:/ComfyUI_windows_portable/python_embeded/python.exe')
up=ROOT/'faceupdat_upscale.py'
want='M_idle M_closed_pressed M_neutral_consonant M_smile_ee M_small_open_eh M_wide_open_ae M_wide_open_aa M_rounded_oh M_puckered_oo M_fv M_th_voiced M_th_unvoiced M_sh M_ch M_l M_r M_nasal M_back M_teeth M_breath'.split()
for sub,pre in [('narration lip sync','narration_lip_sync_'),('narration quote lip sync','narration_quote_lip_sync_')]:
 d=base/sub
 for n in want:
  p=d/(pre+n+'.png'); tmp=p.with_suffix('.upscaled.png')
  print('[UPSCALE]',p,flush=True)
  r=subprocess.run([str(py),str(up),str(model),str(p),str(tmp),'2560','1440'],capture_output=True,text=True,timeout=600)
  if r.returncode:
   print(r.stdout[-1000:],r.stderr[-1000:]); raise SystemExit(r.returncode)
  shutil.move(tmp,p)
  print('[OK]',p,flush=True)
