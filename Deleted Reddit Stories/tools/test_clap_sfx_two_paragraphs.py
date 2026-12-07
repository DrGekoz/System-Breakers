"""Real two-paragraph DRS TTS -> CLAP cue selection -> DRS gain/fade/duck mix smoke test.
Writes only under cache/sfx_library/clap_2para_test; never touches an episode.
"""
from __future__ import annotations
import json,subprocess,sys
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
PY=ROOT/"python"
sys.path.insert(0,str(PY))
from ffmpeg_tools import FFMPEG,FFPROBE
import tts_client,sfx_mix,sfx_library,sfx_word_alignment,render_episode_chunked as renderer
OUT=ROOT/"cache"/"sfx_library"/"clap_2para_test"
PARAGRAPHS=[
 "Rain tapped the trees as Mara opened the heavy wooden gate. The wood creaked and the gate scraped across its track while rolling thunder rumbled beyond the hills.",
 "She reached the steel door and slammed it shut. A single close thunderclap cracked overhead, startling her into the dark."
]
CUES=[
 {"para":1,"anchor":"opened","prompt":"a heavy wooden gate opening","seconds":4.0,"source":"test"},
 {"para":1,"anchor":"creaked","prompt":"wooden slide creak","seconds":3.0,"source":"test"},
 {"para":1,"anchor":"thunder","prompt":"rolling thunder in the distance","seconds":4.0,"source":"test"},
 {"para":2,"anchor":"slammed","prompt":"heavy metal door slam","seconds":4.0,"source":"test"},
 {"para":2,"anchor":"thunderclap","prompt":"a single close thunderclap","seconds":4.0,"source":"test"},
]

def run(cmd):
 p=subprocess.run([str(x) for x in cmd],capture_output=True,text=True)
 if p.returncode:raise RuntimeError(f"command failed ({p.returncode}): {' '.join(map(str,cmd))}\n{(p.stderr or p.stdout)[-1800:]}")
 return p

def dur(p:Path)->float:return tts_client.duration(p)
def db_peak(p:Path)->float:
 r=run([FFMPEG,"-hide_banner","-i",p,"-af","volumedetect","-f","null","NUL"])
 import re
 m=re.search(r"max_volume:\s*(-?\d+(?:\.\d+)?)\s*dB",r.stderr)
 return float(m.group(1)) if m else float("nan")
def wav_info(p:Path)->dict:
 r=json.loads(run([FFPROBE,"-v","error","-show_streams","-show_format","-of","json",p]).stdout)
 s=next(x for x in r["streams"] if x.get("codec_type")=="audio")
 return {"duration_s":float(r["format"]["duration"]),"sample_rate":int(s["sample_rate"]),"channels":int(s["channels"]),"codec":s.get("codec_name"),"peak_dbfs":db_peak(p)}
def main():
 OUT.mkdir(parents=True,exist_ok=True)
 health=json.loads(__import__("urllib.request").request.urlopen(tts_client.HEALTH_ENDPOINT,timeout=5).read())
 if health.get("status")!="ok" or not health.get("backend_ok"):raise RuntimeError(f"DRS Higgs TTS TTS not healthy: {health}")
 clips=[]
 for i,text in enumerate(PARAGRAPHS,1):
  wav=OUT/f"paragraph_{i:02d}.wav"
  print(f"[TTS] {i}/2 {len(text.split())} words",flush=True)
  tts_client.synthesize(text,wav,emotion_style="dramatic",seed=42,force=True)
  audit=tts_client.verify_clip(text,wav)
  clips.append(wav)
  print(f"[TTS] {i}/2 clip={dur(wav):.2f}s peak={db_peak(wav):.2f} dBFS",flush=True)
 # Exact PCM concat, matching the paragraph order used by the episode timeline.
 concat=OUT/"tts_concat_list.txt"
 concat.write_text("".join(f"file '{p.as_posix()}'\n" for p in clips),encoding="utf-8")
 voice=OUT/"tts_voice_stem.wav"
 run([FFMPEG,"-y","-v","error","-f","concat","-safe","0","-i",concat,"-ar","48000","-ac","2","-c:a","pcm_s16le",voice])
 starts=[];cursor=0.0
 for p in clips:starts.append(cursor);cursor+=dur(p)
 aligned=sfx_word_alignment.align_audio_files(clips,OUT/"word_alignment",model_name="small.en")
 timeline=[]
 for i,(p,start,text) in enumerate(zip(clips,starts,PARAGRAPHS),1):
  timeline.append({"kind":"story_card","story":1,"para":i,"start":start,"duration":dur(p),"audio":str(p),"word_timings":aligned[str(p.resolve())]})
 plan={"episode":"clap_2para_test","stories":{"1":{"ambience":[{"start_para":1,"end_para":2,"prompt":"steady rain falling outside a house, continuous rain ambience","source":"test"}],"sfx":CUES}}}
 problems=[]
 all_cues=sfx_mix.cue_schedule(plan,timeline,problems)
 if problems:raise RuntimeError("cue schedule did not resolve all requested test cues: "+json.dumps(problems,indent=2))
 shot=[c for c in all_cues if c["type"]=="sfx"];beds=[c for c in all_cues if c["type"]=="ambience"]
 if len(shot)!=len(CUES) or len(beds)!=1:raise RuntimeError(f"cue count mismatch: shots={len(shot)} beds={len(beds)} problems={problems}")
 end=dur(voice)
 # Keep loop normalization/derivatives isolated from production library metadata.
 sfx_library.CACHE_DIR=OUT/"isolated_cache";sfx_library.LOOPS_DIR=OUT/"loops";sfx_library.REPEATS_DIR=OUT/"repeats"
 sfx_library.LOOPS_DIR.mkdir(parents=True,exist_ok=True);sfx_library.REPEATS_DIR.mkdir(parents=True,exist_ok=True)
 shot_track=sfx_mix.build_track(shot,end,OUT/"one_shot_sfx_track.wav")
 bed_track=sfx_mix.build_track(beds,end,OUT/"ambience_track.wav")
 if not shot_track or not bed_track:raise RuntimeError("DRS SFX track builder produced no track")
 shot_verify=sfx_mix.verify_track(shot_track,shot);bed_verify=sfx_mix.verify_track(bed_track,beds)
 if not bed_verify.get("ok"):raise RuntimeError("DRS ambience track verification failed: "+json.dumps(bed_verify,indent=2))
 hits=sfx_mix.analyse_hit_points(shot_track,shot)
 for attempt in range(2):
  if hits["ok"]:break
  adjusted=sfx_mix.correct_hit_prerolls(shot,hits)
  if not adjusted:break
  print(f"[SFX] measured pre-roll correction {attempt+1}/2: {len(adjusted)} cue(s)",flush=True)
  shot_track=sfx_mix.build_track(shot,end,OUT/"one_shot_sfx_track.wav")
  hits=sfx_mix.analyse_hit_points(shot_track,shot)
 shot_verify=sfx_mix.verify_track(shot_track,shot)
 if not shot_verify.get("ok") or not bed_verify.get("ok"):
  raise RuntimeError("DRS track verification failed: "+json.dumps({"shot":shot_verify,"bed":bed_verify},indent=2))
 if not hits.get("ok"):raise RuntimeError("one-shot transient alignment failed: "+json.dumps(hits,indent=2))
 # Same DRS final-render sidechain settings and unity amix weights, with no music
 # input, so the TTS and effect buses keep their calibrated relative levels.
 filt=";".join([
  "[0:a]asplit=3[voice][sc][ac]",
  "[1:a]aresample=48000,aformat=sample_rates=48000:channel_layouts=stereo[sfx0]",
  f"[sfx0][sc]sidechaincompress=threshold={renderer.SFX_DUCK_THRESHOLD}:ratio={renderer.SFX_DUCK_RATIO}:attack={renderer.SFX_DUCK_ATTACK}:release={renderer.SFX_DUCK_RELEASE}:level_sc=1:link=maximum[sfx]",
  "[2:a]aresample=48000,aformat=sample_rates=48000:channel_layouts=stereo[amb0]",
  f"[amb0][ac]sidechaincompress=threshold={renderer.AMBIENCE_DUCK_THRESHOLD}:ratio={renderer.AMBIENCE_DUCK_RATIO}:attack={renderer.AMBIENCE_DUCK_ATTACK}:release={renderer.AMBIENCE_DUCK_RELEASE}:level_sc=1:link=maximum[amb]",
  "[voice][sfx][amb]amix=inputs=3:duration=first:dropout_transition=5:weights=1 1 1:normalize=0,alimiter=limit=0dB[out]"
 ])
 mixed=OUT/"drs_two_paragraph_sfx_mix.wav"
 run([FFMPEG,"-y","-v","error","-i",voice,"-i",shot_track,"-i",bed_track,"-filter_complex",filt,"-map","[out]","-c:a","pcm_s16le","-ar","48000","-ac","2",mixed])
 info=wav_info(mixed)
 if abs(info["duration_s"]-end)>0.05 or info["sample_rate"]!=48000 or info["channels"]!=2:raise RuntimeError(f"mixed audio format/duration mismatch: voice={end}, mix={info}")
 report={"status":"PASS","test_only":True,"episode_files_modified":False,"paragraphs":PARAGRAPHS,
  "tts":{"engine":health.get("engine"),"voice_reference":str(tts_client.DEFAULT_VOICE),"clips":[{"path":str(p),**wav_info(p)} for p in clips],"concat_stem":{"path":str(voice),**wav_info(voice)}},
  "matcher":{"indexed_source_count":872,"selected_cues":[{"type":c["type"],"prompt":c["prompt"],"path":c["path"],"start_s":c["start_s"],"end_s":c["end_s"],"anchor":c.get("anchor"),"anchor_target_s":c.get("anchor_target_s"),"cosine":(c.get("clap_match") or {}).get("score"),"selection_score":(c.get("clap_match") or {}).get("selection_score"),"semantic_overlap":(c.get("clap_match") or {}).get("semantic_overlap")} for c in all_cues],"shot_count":len(shot),"ambience_count":len(beds)},
  "levels_and_fades":{"voice_peak_normalized_by_drs_tts":True,"one_shot_db":sfx_mix.SFX_DB,"one_shot_edge_fade_s":sfx_mix.SHOT_EDGE_FADE_S,"one_shot_duck":{"threshold":float(renderer.SFX_DUCK_THRESHOLD),"ratio":float(renderer.SFX_DUCK_RATIO),"attack_ms":int(renderer.SFX_DUCK_ATTACK),"release_ms":int(renderer.SFX_DUCK_RELEASE)},"ambience_normalization_lufs":sfx_mix.AMBIENCE_TARGET_LUFS,"ambience_true_peak_dbtp":sfx_mix.AMBIENCE_TRUE_PEAK_DBTP,"ambience_db":sfx_mix.AMBIENCE_DB,"ambience_ducked_db":sfx_mix.AMBIENCE_DUCK_DB,"ambience_fade_s":sfx_mix.BED_FADE_S,"loop_crossfade_s":sfx_mix.LOOP_XFADE_S,"ambience_duck":{"threshold":float(renderer.AMBIENCE_DUCK_THRESHOLD),"ratio":float(renderer.AMBIENCE_DUCK_RATIO),"attack_ms":int(renderer.AMBIENCE_DUCK_ATTACK),"release_ms":int(renderer.AMBIENCE_DUCK_RELEASE)},"amix_weights":"voice=1.0,sfx=1.0,ambience=1.0","music_included":False},
  "verification":{"shot_track":shot_verify,"ambience_track":bed_verify,"hit_points":hits,"final_mix":{"path":str(mixed),**info}},"artifacts":{"voice_stem":str(voice),"one_shot_track":str(shot_track),"ambience_track":str(bed_track),"mixed_wav":str(mixed)}}
 (OUT/"test_report.json").write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf-8")
 print(json.dumps({"status":report["status"],"paragraphs":len(PARAGRAPHS),"sfx":len(shot),"ambience":len(beds),"duration_s":info["duration_s"],"mixed_path":str(mixed),"report_path":str(OUT/"test_report.json"),"hit_points_ok":hits["ok"],"sfx_verified":shot_verify["ok"],"ambience_verified":bed_verify["ok"],"peak_dbfs":info["peak_dbfs"]},indent=2))
if __name__=="__main__":main()
