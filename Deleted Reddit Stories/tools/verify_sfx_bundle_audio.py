"""Full sequential PCM read/validation for the approved DRS SFX bundle."""
from __future__ import annotations
import argparse,csv,json,wave
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
BUNDLE=ROOT/"cache"/"sfx_library"/"torrent-grab-retry"/"Ghosthack x Boom Library - Sound FX & Foley Bundle"
REPORT=ROOT/"cache"/"sfx_library"/"source_audio_verification.json"

def verify(path:Path)->dict:
 try:
  with wave.open(str(path),"rb") as w:
   frames=w.getnframes();rate=w.getframerate();channels=w.getnchannels();width=w.getsampwidth();compression=w.getcomptype()
   if frames<=0 or rate<=0 or channels<=0 or width<=0 or compression!="NONE":raise ValueError("invalid/unsupported WAV format")
   got=0
   while True:
    chunk=w.readframes(65536)
    if not chunk:break
    got+=len(chunk)
   expected=frames*channels*width
   if got!=expected:raise ValueError(f"decoded byte count {got} != expected {expected}")
   return {"path":str(path.relative_to(BUNDLE)),"playable":True,"frames":frames,"sample_rate":rate,"channels":channels,"sample_width_bytes":width,"duration_s":round(frames/rate,6),"decoded_bytes":got,"expected_bytes":expected}
 except Exception as e:return {"path":str(path.relative_to(BUNDLE)),"playable":False,"error":f"{type(e).__name__}: {e}"}

def main():
 p=argparse.ArgumentParser();p.add_argument("--delete-corrupt",action="store_true");a=p.parse_args()
 files=sorted((x for x in BUNDLE.rglob("*.wav") if x.is_file()),key=lambda x:str(x).casefold())
 rows=[verify(x) for x in files];bad=[x for x in rows if not x["playable"]];deleted=[]
 if a.delete_corrupt:
  for rec in bad:
   path=(BUNDLE/rec["path"]).resolve()
   try:path.relative_to(BUNDLE.resolve())
   except ValueError:continue
   second=verify(path)
   if not second["playable"]:
    path.unlink();deleted.append(rec["path"])
   else:rec.update(second);rec["playable"]=True
 good=[x for x in rows if x["playable"]]
 report={"root":str(BUNDLE.resolve()),"wav_count":len(files),"playable":len(good),"unplayable_after_recheck":len(bad)-len(deleted),"deleted_corrupt":deleted,"files":rows}
 REPORT.parent.mkdir(parents=True,exist_ok=True);tmp=REPORT.with_suffix(".json.tmp");tmp.write_text(json.dumps(report,indent=2),encoding="utf-8");tmp.replace(REPORT)
 print(json.dumps({k:v for k,v in report.items() if k!="files"},indent=2))
if __name__=="__main__":main()
