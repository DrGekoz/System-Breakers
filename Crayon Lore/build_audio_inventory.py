import json, subprocess
from pathlib import Path
ROOT=Path(r'F:/aaaaaVIBECODING/System Breakers/Crayon Lore/episodes')
def ffprobe(p):
 r=subprocess.run(['ffprobe','-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(p)],capture_output=True,text=True,check=True)
 return float(r.stdout.strip())
def main():
 for n in range(3,13):
  ep=ROOT/f'ep{n:03d}'; t=ep/'tts'; rows=[]
  if t.exists():
   for p in sorted(t.glob('*.wav')):
    try: rows.append({'file':str(p),'duration':ffprobe(p),'bytes':p.stat().st_size})
    except Exception as e: rows.append({'file':str(p),'error':str(e)})
  (ep/'python'/'audio_inventory.json').write_text(json.dumps({'episode':n,'method':'ffprobe','files':rows},indent=2),encoding='utf-8')
  print(f'[OK] EP{n:03d}: audited {len(rows)} WAV files with FFprobe')
if __name__=='__main__': main()
