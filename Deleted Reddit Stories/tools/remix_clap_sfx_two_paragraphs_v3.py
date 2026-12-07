"""Remix saved DRS two-paragraph test stems through production's final filter.
Reuses voice/SFX/ambience selections and timings; no TTS, CLAP, ASR or file edits.
"""
from __future__ import annotations
import json,subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
PYDIR=ROOT/"python"
import sys
sys.path.insert(0,str(PYDIR))
from ffmpeg_tools import FFMPEG
import render_episode_chunked as renderer
TEST=ROOT/"cache"/"sfx_library"/"clap_2para_test"
REPORT=TEST/"test_report.json"
PREV=TEST/"normalized_mix_v2_report.json"
OUT=TEST/"drs_two_paragraph_sfx_mix_normalized_v3.wav"


def run(args):
    proc=subprocess.run([str(x) for x in args],capture_output=True,text=True)
    if proc.returncode:
        raise RuntimeError(f"FFmpeg failed ({proc.returncode}): {(proc.stderr or proc.stdout)[-2000:]}")
    return proc


def main():
    report=json.loads(REPORT.read_text(encoding="utf-8"))
    prev=json.loads(PREV.read_text(encoding="utf-8"))
    total=float(report["verification"]["final_mix"]["duration_s"])
    voice=Path(report["artifacts"]["voice_stem"])
    sfx=Path(report["artifacts"]["one_shot_track"])
    ambience=Path(report["artifacts"]["ambience_track"])
    music=Path(prev["layers"]["music"]["input"])
    for p in (voice,sfx,ambience,music):
        if not p.is_file():
            raise FileNotFoundError(p)
    measured={}
    gains={}
    for name,path in (("voice",voice),("music",music),("one_shot",sfx),("ambience",ambience)):
        peak,gain=renderer._peak_normalization_gain(path,0.0)
        measured[name]={"path":str(path),"source_peak_dbfs":peak,
                        "target_peak_dbfs":0.0,"normalization_gain_db":gain,
                        "applied_in_final_filter":True}
        gains[name]=gain
    graph=renderer._build_final_audio_filter(
        gains["voice"],gains["music"],total,
        sfx_norm_gain=gains["one_shot"],ambience_norm_gain=gains["ambience"])
    argv=[FFMPEG,"-y","-v","error","-i",voice,"-stream_loop","-1","-i",music,
          "-i",sfx,"-i",ambience,"-filter_complex",graph,"-map","[a]",
          "-t",f"{total:.6f}","-c:a","pcm_s16le","-ar","48000","-ac","2",OUT]
    run(argv)
    run([FFMPEG,"-v","error","-i",OUT,"-f","null","NUL"])
    peak=renderer._audio_peak_dbfs(OUT)
    result={"status":"PASS","output":str(OUT),"duration_s":total,
      "sample_rate":48000,"channels":2,"codec":"pcm_s16le","full_decode":"PASS",
      "peak_dbfs":peak,"source_files_modified":False,
      "reused_existing_artifacts":{"voice_stem":str(voice),"sfx_track":str(sfx),
        "ambience_track":str(ambience),"music_track":str(music),
        "selection_or_timing_recomputed":False},
      "normalization_target_peak_dbfs":0.0,"normalization_applied_in_final_filter_only":True,
      "layers":{"voice":{"target_db":0.0,"normalization":measured["voice"],
        "expression_tag_instruction_tts_routes_to_voice_layer":True},
        "one_shot_sfx":{"target_db":-7.0,"normalization":measured["one_shot"],
          "duck_ratio":float(renderer.SFX_DUCK_RATIO),"attack_ms":int(renderer.SFX_DUCK_ATTACK),
          "release_ms":int(renderer.SFX_DUCK_RELEASE)},
        "ambience":{"target_db":-18.0,"ducked_db_under_voice":-20.0,
          "normalization":measured["ambience"],"voice_duck_ratio":float(renderer.AMBIENCE_DUCK_RATIO),
          "existing_fades_and_loop_crossfade_preserved":True},
        "music":{"target_db":-18.0,"ducked_db_under_voice":-21.0,
          "normalization":measured["music"],"fade_in_s":5.0,"fade_out_s":5.0,
          "voice_duck_ratio":float(renderer.DUCK_RATIO)}},
      "limiter":"0 dBFS"}
    (TEST/"normalized_mix_v3_report.json").write_text(json.dumps(result,indent=2),encoding="utf-8")
    print(json.dumps({"status":result["status"],"mix":str(OUT),
      "report":str(TEST/"normalized_mix_v3_report.json"),"duration_s":total,
      "peak_dbfs":peak,"layers_db":{"voice":0,"SFX":-7,"ambience":-18,"music":-18},
      "music":music.name,"full_decode":"PASS","source_files_modified":False},indent=2))


if __name__=="__main__":
    main()
