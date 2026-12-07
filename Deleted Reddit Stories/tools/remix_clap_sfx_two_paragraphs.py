"""Remix the saved two-paragraph DRS test with per-file 0 dB peak normalization.
No TTS, CLAP selection, ASR, or cue timing is rerun; original WAVs stay untouched.
"""
from __future__ import annotations
import json,math,re,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
PY=ROOT/"python";sys.path.insert(0,str(PY))
from ffmpeg_tools import FFMPEG,FFPROBE
import render_episode_chunked as renderer
TEST=ROOT/"cache"/"sfx_library"/"clap_2para_test"
REPORT=TEST/"test_report.json"
OUT=TEST/"drs_two_paragraph_sfx_mix_normalized_v2.wav"
MUSIC_DIR=ROOT/"cache"/"music"/"REAL music"

def run(cmd):
 p=subprocess.run([str(x) for x in cmd],capture_output=True,text=True)
 if p.returncode:raise RuntimeError(f"Command failed ({p.returncode}): {' '.join(map(str,cmd))}\n{(p.stderr or p.stdout)[-1600:]}")
 return p

def duration(path:Path)->float:
 return float(run([FFPROBE,"-v","error","-show_entries","format=duration","-of","default=nw=1:nk=1",path]).stdout.strip())

def peak(path:Path,*,start:float|None=None,length:float|None=None,mono:bool=False)->float:
 cmd=[FFMPEG,"-hide_banner","-nostats"]
 if start is not None and start>0:cmd += ["-ss",f"{start:.6f}"]
 if length is not None:cmd += ["-t",f"{length:.6f}"]
 cmd += ["-i",path]
 af=("aresample=48000,aformat=sample_rates=48000:channel_layouts="+("mono" if mono else "stereo")+",volumedetect")
 p=run([*cmd,"-af",af,"-f","null","NUL"])
 m=re.search(r"max_volume:\s*(-?\d+(?:\.\d+)?)\s*dB",p.stderr)
 if not m:raise RuntimeError(f"Cannot measure peak for {path}")
 val=float(m.group(1))
 if not math.isfinite(val) or val<=-60:raise RuntimeError(f"Silent or invalid layer source {path}: {val} dBFS")
 return val

def main():
 report=json.loads(REPORT.read_text(encoding="utf-8"));total=float(report["verification"]["final_mix"]["duration_s"])
 voice_clips=[Path(x["path"]) for x in report["tts"]["clips"]]
 cues=[x for x in report["matcher"]["selected_cues"] if x["type"]=="sfx"]
 ambience=Path(report["artifacts"]["ambience_track"])
 music_candidates=sorted(p for p in MUSIC_DIR.glob("Cold Storage -*.wav") if p.is_file())
 if not music_candidates:raise FileNotFoundError("No Cold Storage DRS REAL music track found")
 music=music_candidates[0]
 if not all(p.is_file() for p in [*voice_clips,ambience,music]):raise FileNotFoundError("A saved test-layer or DRS music WAV is missing")
 music_duration=duration(music)
 music_loop=music_duration<total
 # Track each paragraph WAV, each selected one-shot source, ambience bus, music source separately.
 inputs=[];voice_indices=[];sfx_indices=[];cue_meta=[]
 for clip in voice_clips:voice_indices.append(len(inputs));inputs.append((clip,False))
 hit_rows=report["verification"]["hit_points"]["hits"]
 for cue in cues:
  hit=next((h for h in hit_rows if h["prompt"]==cue["prompt"] and abs(float(h["anchor_target_s"])-float(cue["anchor_target_s"]))<0.002),None)
  if hit is None:raise RuntimeError(f"Saved hit timing missing for {cue['prompt']}")
  src=Path(cue["path"]);lead=float(hit.get("lead_trim_s") or 0.0)
  natural=duration(src);want=float(cue["end_s"])-float(cue["start_s"])
  play_end=min(natural,lead+want);play_len=max(0.05,play_end-lead)
  source_peak=peak(src,start=lead,length=play_len,mono=True);normalize_gain=-source_peak
  idx=len(inputs);inputs.append((src,False));sfx_indices.append(idx)
  cue_meta.append({"prompt":cue["prompt"],"source":str(src),"start_s":float(cue["start_s"]),"end_s":float(cue["end_s"]),"lead_trim_s":lead,"play_s":play_len,"source_slice_peak_dbfs":source_peak,"normalize_to_0db_gain":normalize_gain})
 ambience_index=len(inputs);inputs.append((ambience,False))
 music_index=len(inputs);inputs.append((music,music_loop))
 norm={}
 for i in voice_indices:norm[f"voice_{i}"]=-peak(inputs[i][0],mono=True)
 for i,c in zip(sfx_indices,cue_meta):norm[f"sfx_{i}"]=float(c["normalize_to_0db_gain"])
 norm["ambience"]= -peak(ambience)
 norm["music"]= -peak(music)
 filters=[]
 # Normalize every voice paragraph in-filter, then concatenate into the voice layer.
 for n,i in enumerate(voice_indices):
  voice_gain=norm[f"voice_{i}"]
  filters.append(f"[{i}:a]aresample=48000,aformat=sample_rates=48000:channel_layouts=mono,volume={voice_gain:.6f}dB[v{n}]")
 filters.append(f"{''.join(f'[v{n}]' for n in range(len(voice_indices)))}concat=n={len(voice_indices)}:v=0:a=1[vm]")
 filters.append("[vm]aformat=sample_rates=48000:channel_layouts=stereo,asplit=4[voice][scs][sca][scm]")
 # Normalize each selected cue's actually played source slice to 0 dB in the filter graph, then apply -7 dB.
 sfx_labels=[]
 for n,(i,c) in enumerate(zip(sfx_indices,cue_meta)):
  delay=int(round(c["start_s"]*1000));lead=c["lead_trim_s"];end=lead+c["play_s"]
  label=f"sf{n}";sfx_labels.append(f"[{label}]")
  filters.append(f"[{i}:a]aresample=48000,aformat=sample_rates=48000:channel_layouts=mono,atrim=start={lead:.6f}:end={end:.6f},asetpts=PTS-STARTPTS,afade=t=in:d=0.300,afade=t=out:st={max(0.0,c['play_s']-0.3):.6f}:d=0.300,volume={norm[f'sfx_{i}']-7.0:.6f}dB,adelay={delay}:all=1[{label}]")
 filters.append(f"anullsrc=r=48000:cl=mono:d={total:.6f}[sbase]")
 sfx_weights=" ".join(["0.0"]+["1.0"]*len(sfx_labels))
 filters.append(f"[sbase]{''.join(sfx_labels)}amix=inputs={len(sfx_labels)+1}:duration=first:weights={sfx_weights}:normalize=0[sfxbus]")
 filters.append(f"[sfxbus][scs]sidechaincompress=threshold={renderer.SFX_DUCK_THRESHOLD}:ratio={renderer.SFX_DUCK_RATIO}:attack={renderer.SFX_DUCK_ATTACK}:release={renderer.SFX_DUCK_RELEASE}:level_sc=1:link=maximum[sfx]")
 # Ambience and music are each normalized in the final filter graph before their layer gains.
 filters.append(f"[{ambience_index}:a]aresample=48000,aformat=sample_rates=48000:channel_layouts=stereo,volume={norm['ambience']-16.0:.6f}dB[amb0]")
 filters.append(f"[amb0][sca]sidechaincompress=threshold={renderer.AMBIENCE_DUCK_THRESHOLD}:ratio={renderer.AMBIENCE_DUCK_RATIO}:attack={renderer.AMBIENCE_DUCK_ATTACK}:release={renderer.AMBIENCE_DUCK_RELEASE}:level_sc=1:link=maximum[amb]")
 filters.append(f"[{music_index}:a]aresample=48000,aformat=sample_rates=48000:channel_layouts=stereo,atrim=0:{total:.6f},asetpts=PTS-STARTPTS,volume={norm['music']-18.0:.6f}dB,afade=t=in:st=0:d=5,afade=t=out:st={max(0.0,total-5.0):.6f}:d=5[m0]")
 filters.append(f"[m0][scm]sidechaincompress=threshold={renderer.DUCK_THRESHOLD}:ratio={renderer.DUCK_RATIO}:attack={renderer.DUCK_ATTACK}:release={renderer.DUCK_RELEASE}:level_sc=1:link=maximum[music]")
 filters.append("[voice][sfx][amb][music]amix=inputs=4:duration=first:dropout_transition=5:weights=1 1 1 1:normalize=0,alimiter=limit=0dB[out]")
 argv=[FFMPEG,"-y","-v","error"]
 for i,(path,loop) in enumerate(inputs):
  if i==music_index and loop:argv += ["-stream_loop","-1"]
  argv += ["-i",path]
 graph=";".join(filters)
 out=OUT
 run([*argv,"-filter_complex",graph,"-map","[out]","-c:a","pcm_s16le","-ar","48000","-ac","2",OUT])
 final_peak=peak(OUT)
 decode=run([FFMPEG,"-v","error","-i",OUT,"-f","null","NUL"])
 result={"status":"PASS","duration_s":duration(OUT),"output":str(OUT),"bytes":OUT.stat().st_size,"peak_dbfs":final_peak,"full_decode":"PASS",
  "normalization":"Per-input peak normalization to 0 dBFS is applied in this final-render filter graph only; source WAVs are unchanged.",
  "layers":{"voice":{"inputs":[str(x) for x in voice_clips],"normalized_gains_db":[norm[f'voice_{i}'] for i in voice_indices],"target_db":0.0},
   "one_shot_sfx":{"input_files":[x["source"] for x in cue_meta],"cues":cue_meta,"normalize_per_cue_to_dbfs":0.0,"layer_gain_db":-7.0,"fade_s":0.3,"voice_sidechain":{"threshold":float(renderer.SFX_DUCK_THRESHOLD),"ratio":float(renderer.SFX_DUCK_RATIO),"attack_ms":int(renderer.SFX_DUCK_ATTACK),"release_ms":int(renderer.SFX_DUCK_RELEASE)}},
   "ambience":{"input":str(ambience),"measured_peak_dbfs":-norm["ambience"],"normalize_to_dbfs":0.0,"layer_gain_db":-16.0,"voice_duck_db_extra":2.0,"edge_fades_and_loop_crossfade_preserved_from_existing_track":True},
   "music":{"input":str(music),"duration_s":music_duration,"measured_peak_dbfs":-norm["music"],"normalize_to_dbfs":0.0,"layer_gain_db":-18.0,"fade_in_s":5.0,"fade_out_s":5.0,"voice_duck_ratio":float(renderer.DUCK_RATIO),"duck_attack_ms":int(renderer.DUCK_ATTACK),"duck_release_ms":int(renderer.DUCK_RELEASE)}},
  "music_included":True,"source_files_modified":False}
 (TEST/"normalized_mix_v2_report.json").write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding="utf-8")
 print(json.dumps({"status":result["status"],"mix":str(OUT),"report":str(TEST/"normalized_mix_v2_report.json"),"duration_s":result["duration_s"],"peak_dbfs":final_peak,"music":music.name,"SFX_files":len(cues),"full_decode":result["full_decode"],"source_files_modified":False},indent=2))
if __name__=="__main__":main()
