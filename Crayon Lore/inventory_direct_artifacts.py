import json
from pathlib import Path
ROOT=Path(r'F:/aaaaaVIBECODING/System Breakers/Crayon Lore/episodes')
def count(d,pat): return len(list(d.glob(pat))) if d.exists() else 0
def main():
 allrows=[]
 for n in range(3,13):
  d=ROOT/f'ep{n:03d}'; py=d/'python'
  row={'episode':n,'source':(d/'source.md').is_file(),'manifest':(py/'narration_plan.json').is_file(),'voice_plan':(py/'voice_plan.json').is_file(),'images':count(d/'manual_images','*.png'),'upscaled':count(d/'manual_images','*_2560x1440.png'),'shot_parallax':count(d/'parallax_direct/shots','*.mp4'),'card_parallax':count(d/'parallax_direct/cards','*.mp4'),'wav':count(d/'tts','*.wav'),'music':count(d/'audio/music','*.wav'),'final_mp4':count(d/'rendered','*.mp4'),'thumbnail':count(d/'thumbnail','*.jpg')+count(d/'thumbnail','*.jpeg'),'upload_record':(d/'youtube_upload.json').is_file(),'discord_record':(d/'discord_announcement.json').is_file()}
  allrows.append(row); py.mkdir(exist_ok=True); (py/'artifact_inventory.json').write_text(json.dumps(row,indent=2),encoding='utf-8'); print('[INV]',json.dumps(row,separators=(',',':')))
 (ROOT/'batch_artifact_gap_report.json').write_text(json.dumps(allrows,indent=2),encoding='utf-8')
if __name__=='__main__': main()
