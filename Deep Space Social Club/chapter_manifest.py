#!/usr/bin/env python3
import json, subprocess
from pathlib import Path
from episode_contract import load_episode, save_episode

def probe(path):
 r=subprocess.check_output(['ffprobe','-v','error','-show_entries','format=duration','-of','default=nw=1:nk=1',str(path)],text=True);return float(r.strip())
def build(episode):
 ep=Path(episode); plan=json.loads((ep/'mixing_plan.json').read_text())['mixing_plan']; chapters=[]; total=0.0
 for n,x in enumerate(plan,1):
  title=x.get('to_track') or f'track_{n:02d}'; start=float(x.get('incoming_start_sec') or 0) if n>1 else 0.0
  if n==1:start=0.0
  chapters.append({'title':title,'start_sec':round(start,3),'timestamp':f'{int(start//3600):02d}:{int(start%3600//60):02d}:{int(start%60):02d}','transition_type':x.get('transition_type'),'source':'mixing_plan.json'})
 for p in sorted(ep.glob('track_*.wav')): total+=probe(p)
 mix_path=ep/'continuous_mix.mp3'; mix_total=probe(mix_path) if mix_path.is_file() else total
 starts=[float(x['start_sec']) for x in chapters]
 if not chapters or any(x<0 or x>=mix_total for x in starts) or any(b<=a for a,b in zip(starts,starts[1:])): raise RuntimeError('mixing_plan chapters do not fit measured continuous mix')
 out={'tracks':chapters,'measured_source_duration_sec':round(total,3),'source':'AI-DJ mixing_plan.json'}; (ep/'chapter_manifest.json').write_text(json.dumps(out,indent=2)+'\n'); e=load_episode(ep/'episode.json');e.setdefault('mix',{})['chapters']=chapters;e['mix']['chapter_manifest']=str(ep/'chapter_manifest.json');save_episode(ep/'episode.json',e);return out
if __name__=='__main__':
 import argparse;a=argparse.ArgumentParser();a.add_argument('episode');print(json.dumps(build(a.parse_args().episode),indent=2))
