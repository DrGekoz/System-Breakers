"""Offline AudioMuse analysis of the user-provided DRS REAL music library.

Runs on AudioMuse-AI's isolated CPU-only venv; never starts the AudioMuse server,
connects to a music server, or edits source audio. Outputs a resumable JSON
analysis, CSV, and Markdown report under cache/music/.
"""
from __future__ import annotations
import argparse
import csv
import datetime as dt
import hashlib
import json
import logging
import math
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MUSIC_DIR = ROOT / "cache" / "music" / "REAL music"
OUT_DIR = ROOT / "cache" / "music"
ANALYSIS_PATH = OUT_DIR / "real_music_analysis.json"
PROGRESS_PATH = OUT_DIR / "real_music_analysis.progress.json"
REPORT_PATH = OUT_DIR / "real_music_analysis.md"
CSV_PATH = OUT_DIR / "real_music_analysis.csv"
MODEL_DIR = OUT_DIR / "audiomuse_models"
AUDIOMUSE_ROOT = ROOT.parent / "AudioMuse-AI"

# Text labels embedded once with AudioMuse CLAP text encoder. Similarities are
# within-library rankings, not calibrated probabilities.
PROMPTS = [
    {"id":"ominous","prompt":"Ominous, eerie cinematic horror ambience with dark low drones and an unsettling atmosphere."},
    {"id":"rising_suspense","prompt":"Dark suspense music slowly rising in tension with swelling layers and a gradual build."},
    {"id":"sub_bass_drop","prompt":"An eerie cinematic music drop with a sudden deep sub bass impact after a tense build."},
    {"id":"urgent_pulse","prompt":"Urgent, pulsing dark music for panic, pursuit, danger, or a frightening escape."},
    {"id":"sad_reflective","prompt":"Sparse sorrowful reflective piano and ambient strings for grief, loss, or loneliness."},
    {"id":"compassionate","prompt":"Gentle, warm, empathetic ambient music under vulnerable personal reflection and compassion."},
    {"id":"anger_confrontation","prompt":"Dark aggressive tense music for anger, confrontation, violence, or revenge."},
    {"id":"mystery","prompt":"Quiet uncanny suspense music for a disturbing mystery, the unknown, and strange discoveries."},
    {"id":"relief_survival","prompt":"Subtle hopeful music for relief, survival, escape, and a calm resolution after danger."},
    {"id":"title_sting","prompt":"A short ominous horror title cue with a clear dramatic accent and immediate impact."},
    {"id":"commentary","prompt":"Quiet reflective ambient music that leaves space for spoken comments and thoughtful narration."},
    {"id":"transition","prompt":"A short tense cinematic transition leading into another dark or frightening story."},
    {"id":"outro","prompt":"A reflective, gently resolving closing cue that settles into a somber fade."},
    {"id":"prepared_piano","prompt":"Prepared upright piano notes, scraping string resonance, sparse slow horror soundtrack."},
    {"id":"sub_drone","prompt":"Deep sub bass drone, sparse, slow, spacious, hypnotic dark ambient music."},
    {"id":"industrial","prompt":"Cold industrial science fiction horror, claustrophobic metallic texture and low drones."},
    {"id":"cosmic","prompt":"Surreal cosmic horror ambience with alien electronic textures and reality-bending dread."},
    {"id":"folk_horror","prompt":"Primal organic folk horror ambience with pagan dread and sparse disjointed sounds."},
    {"id":"gothic","prompt":"Haunting gothic religious horror music with sacred, desecrated church-like atmosphere."},
    {"id":"analog_horror","prompt":"Lo-fi 1980s analog slasher horror ambience with psychologically decaying tape texture."},
    {"id":"subaquatic","prompt":"Submerged underwater horror ambience with crushing pressure and drowning atmosphere."},
    {"id":"clinical_horror","prompt":"Sterile clinical body-horror ambience, psychiatric unease and anxious cold atmosphere."},
    {"id":"liminal","prompt":"Uncanny liminal-space horror ambience in an abandoned corporate corridor or empty building."},
    {"id":"eerie_synthwave","prompt":"Eerie bright synthwave with dark synths, deep sub bass and cinematic horror atmosphere."},
]
AUDIO_EXTS = {".wav", ".mp3", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".wma", ".aiff", ".aif"}
WINDOW_SECONDS = 10.0


def _atomic_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _audio_files() -> list[Path]:
    if not MUSIC_DIR.is_dir():
        raise FileNotFoundError(f"REAL music directory missing: {MUSIC_DIR}")
    files = [p for p in MUSIC_DIR.iterdir() if p.is_file() and p.suffix.casefold() in AUDIO_EXTS]
    # Windows st_ctime is creation time. Filename is a deterministic tie-break.
    return sorted(files, key=lambda p: (p.stat().st_ctime_ns, p.name.casefold()))


def _probe(path: Path, ffprobe: str) -> dict:
    proc = subprocess.run([ffprobe, "-v", "error", "-show_entries",
                           "format=duration,format_name:stream=codec_name,sample_rate,channels,channel_layout",
                           "-of", "json", str(path)], capture_output=True, text=True)
    if proc.returncode:
        raise RuntimeError(f"ffprobe failed for {path.name}: {proc.stderr[-500:]}")
    raw = json.loads(proc.stdout)
    fmt = raw.get("format") or {}
    audio = next((s for s in raw.get("streams", []) if s.get("codec_name")), {})
    try:
        dur = float(fmt.get("duration") or 0)
    except (ValueError, TypeError):
        dur = 0.0
    if dur <= 0:
        raise RuntimeError(f"unreadable duration: {path.name}")
    return {"duration_seconds": dur, "format": fmt.get("format_name"),
            "codec": audio.get("codec_name"), "sample_rate": int(audio.get("sample_rate") or 0),
            "channels": int(audio.get("channels") or 0),
            "channel_layout": audio.get("channel_layout")}


def _model_identity() -> dict:
    model_files = sorted(p for p in MODEL_DIR.glob("*") if p.is_file())
    models = [{"name":p.name,"bytes":p.stat().st_size,"sha256":_sha256(p)} for p in model_files]
    if not any(x["name"] == "model_epoch_36.onnx" for x in models):
        raise FileNotFoundError(f"AudioMuse CLAP audio model missing from {MODEL_DIR}")
    if not any(x["name"] == "model_epoch_36.onnx.data" for x in models):
        raise FileNotFoundError(f"AudioMuse CLAP external data missing from {MODEL_DIR}")
    if not any(x["name"] == "clap_text_model.onnx" for x in models):
        raise FileNotFoundError(f"AudioMuse CLAP text model missing from {MODEL_DIR}")
    if not any(x["name"] == "musicnn_embedding.onnx" for x in models):
        raise FileNotFoundError(f"AudioMuse MusicNN embedding model missing from {MODEL_DIR}")
    if not any(x["name"] == "musicnn_prediction.onnx" for x in models):
        raise FileNotFoundError(f"AudioMuse MusicNN prediction model missing from {MODEL_DIR}")
    commit = "unknown"
    if (AUDIOMUSE_ROOT / ".git").exists():
        p = subprocess.run(["git", "-C", str(AUDIOMUSE_ROOT), "rev-parse", "HEAD"], capture_output=True, text=True)
        if p.returncode == 0:
            commit = p.stdout.strip()
    return {"repo": str(AUDIOMUSE_ROOT), "commit": commit, "models": models,
            "execution_provider": "CPUExecutionProvider", "analysis": "AudioMuse CLAP + MusicNN"}


def _inventory(ffprobe: str) -> tuple[list[dict], str]:
    rows=[]
    for order, path in enumerate(_audio_files(), 1):
        stat=path.stat()
        probe=_probe(path, ffprobe)
        created=dt.datetime.fromtimestamp(stat.st_ctime, dt.timezone.utc).isoformat()
        rows.append({"creation_order":order,"pair_group":(order+1)//2,
                     "pair_slot":1 if order%2 else 2,"filename":path.name,
                     "path":str(path.resolve()),"created_utc":created,
                     "created_ns":stat.st_ctime_ns,"modified_ns":stat.st_mtime_ns,
                     "size_bytes":stat.st_size,"sha256":_sha256(path),**probe})
    fingerprint=hashlib.sha256(json.dumps([
        (r["filename"],r["created_ns"],r["modified_ns"],r["size_bytes"],r["sha256"])
        for r in rows],ensure_ascii=False,separators=(",",":")).encode()).hexdigest()
    return rows, fingerprint


def _rms_db(audio, start: int, end: int) -> float:
    import numpy as np
    clip=audio[start:end]
    if clip.size == 0:
        return -120.0
    rms=float(np.sqrt(np.mean(np.square(clip,dtype=np.float64))))
    return 20.0*math.log10(max(rms,1e-8))


def _structure(windows: list[dict], duration: float) -> dict:
    vals=[float(w["rms_dbfs"]) for w in windows]
    rises=[]; drops=[]; peaks=[]
    for i in range(2,len(vals)):
        delta=vals[i]-vals[i-2]
        if delta >= 2.5 and vals[i] >= sorted(vals)[max(0,int(len(vals)*0.35)-1)]:
            rises.append({"time_seconds":max(0,float(windows[i]["start_seconds"])-5),"rise_db":round(delta,2),"level_dbfs":round(vals[i],2)})
    for i in range(1,len(vals)-1):
        if vals[i]>=vals[i-1] and vals[i]>vals[i+1] and vals[i]-vals[i+1]>=3.0:
            drops.append({"time_seconds":float(windows[i+1]["start_seconds"]),"drop_db":round(vals[i]-vals[i+1],2),"peak_dbfs":round(vals[i],2)})
        if vals[i]>=vals[i-1] and vals[i]>=vals[i+1]:
            peaks.append({"time_seconds":float(windows[i]["start_seconds"]),"level_dbfs":round(vals[i],2)})
    # rank local maxima by energy; preserve multiple usable source regions.
    peaks=sorted(peaks,key=lambda x:x["level_dbfs"],reverse=True)[:8]
    rises=sorted(rises,key=lambda x:(-x["rise_db"],x["time_seconds"]))[:8]
    drops=sorted(drops,key=lambda x:(-x["drop_db"],x["time_seconds"]))[:8]
    return {"window_seconds":WINDOW_SECONDS,"rise_candidates":rises,
            "drop_candidates":drops,"energy_peak_candidates":peaks,
            "first_window_dbfs":round(vals[0],2) if vals else None,
            "median_window_dbfs":round(float(sorted(vals)[len(vals)//2]),2) if vals else None,
            "long_intro_likely":bool(vals and len(vals)>=3 and vals[0] < (sorted(vals)[len(vals)//2]-4.0)),
            "duration_seconds":duration}


def _import_audiomuse():
    # Keep AudioMuse unmodified and isolated from the machine's primary Python.
    os.environ["POSTGRES_HOST"]="127.0.0.1"
    os.environ["POSTGRES_PORT"]="1"  # fail fast offline; no AudioMuse DB is used
    os.environ["CLAP_ENABLED"]="true"
    os.environ["CLAP_AUDIO_MODEL_PATH"]=str(MODEL_DIR/"model_epoch_36.onnx")
    os.environ["CLAP_TEXT_MODEL_PATH"]=str(MODEL_DIR/"clap_text_model.onnx")
    os.environ["LYRICS_ENABLED"]="false"
    os.environ["LYRICS_ASR_ENABLE"]="false"
    os.environ["LYRICS_API_ENABLE"]="false"
    os.environ["LYRICS_MUSICNN_SKIP"]="true"
    logging.disable(logging.CRITICAL)
    if str(AUDIOMUSE_ROOT) not in sys.path:
        sys.path.insert(0,str(AUDIOMUSE_ROOT))
    import config
    from tasks.analysis import robust_load_audio_with_fallback
    from tasks.analysis.song import analyze_track, load_musicnn_sessions
    from tasks.clap_analyzer import analyze_audio_file, get_text_embeddings_batch
    return config, robust_load_audio_with_fallback, analyze_track, load_musicnn_sessions, analyze_audio_file, get_text_embeddings_batch


def analyze(force: bool=False) -> dict:
    from ffmpeg_tools import FFPROBE
    rows, fingerprint=_inventory(FFPROBE)
    if not rows:
        raise RuntimeError(f"No audio tracks found directly inside {MUSIC_DIR}")
    model_identity=_model_identity()
    cache=None
    if not force:
        for candidate in (ANALYSIS_PATH,PROGRESS_PATH):
            if candidate.exists():
                try:
                    data=json.loads(candidate.read_text(encoding="utf-8"))
                    if data.get("inventory_fingerprint")==fingerprint and data.get("audiomuse")==model_identity:
                        cache=data; break
                except Exception:
                    pass
    prior={}
    if cache and cache.get("complete") and len(cache.get("tracks",[]))==len(rows) and all(x.get("analysis_complete") for x in cache.get("tracks",[])):
        _write_csv(cache)
        _write_report(cache)
        return cache
    if cache:
        prior={x["filename"]:x for x in cache.get("tracks",[]) if x.get("analysis_complete")}
    config,loader,analyze_track,load_musicnn_sessions,analyze_audio_file,get_text_embeddings_batch=_import_audiomuse()
    labels=PROMPTS
    text_embeddings=get_text_embeddings_batch([x["prompt"] for x in labels])
    if text_embeddings is None or len(text_embeddings)!=len(labels):
        raise RuntimeError("AudioMuse CLAP text encoder failed to embed the analysis labels")
    if len(_audio_files()) != len(rows):
        raise RuntimeError("Music folder changed after inventory; rerun analysis")
    model_paths={"embedding":str(MODEL_DIR/"musicnn_embedding.onnx"),
                 "prediction":str(MODEL_DIR/"musicnn_prediction.onnx")}
    musicnn_sessions=load_musicnn_sessions(model_paths)
    completed=[]
    for i,entry in enumerate(rows,1):
        if entry["filename"] in prior and prior[entry["filename"]].get("sha256")==entry["sha256"]:
            completed.append(prior[entry["filename"]])
            print(f"[AudioMuse] {i}/{len(rows)} cached: {entry['filename']}",flush=True)
            continue
        path=Path(entry["path"])
        print(f"[AudioMuse] {i}/{len(rows)} analyzing group {entry['pair_group']:02d} "
              f"slot {entry['pair_slot']}: {entry['filename']}",flush=True)
        audio,sr=loader(str(path),target_sr=48000)
        if audio is None or not len(audio):
            raise RuntimeError(f"AudioMuse could not decode {path.name}")
        import numpy as np
        audio=np.asarray(audio,dtype=np.float32).reshape(-1)
        dur=len(audio)/48000.0
        window_samples=int(WINDOW_SECONDS*48000)
        if len(audio)<=window_samples:
            starts=[0]
        else:
            starts=list(range(0,len(audio)-window_samples+1,window_samples))
            last=max(0,len(audio)-window_samples)
            if starts[-1]!=last:
                starts.append(last)
        windows=[]
        for wi,start in enumerate(starts,1):
            end=min(len(audio),start+window_samples)
            clip=audio[start:end]
            emb,clip_duration,n_windows=analyze_audio_file(
                str(path),native_audio=clip,native_sr=48000)
            if emb is None or not clip_duration or n_windows<1:
                raise RuntimeError(f"AudioMuse CLAP failed: {path.name} at {start/48000:.1f}s")
            sims=np.asarray(emb,dtype=np.float32) @ np.asarray(text_embeddings,dtype=np.float32).T
            score_list=[float(x) for x in sims.reshape(-1)]
            top=sorted(range(len(score_list)),key=lambda j:(-score_list[j],labels[j]["id"]))[:5]
            windows.append({"start_seconds":round(start/48000.0,3),
                            "end_seconds":round(end/48000.0,3),
                            "rms_dbfs":round(_rms_db(audio,start,end),3),
                            "clap_scores":{labels[j]["id"]:round(score_list[j],6) for j in range(len(labels))},
                            "top_tags":[{"id":labels[j]["id"],"similarity":round(score_list[j],6)} for j in top]})
            if wi%20==0 or wi==len(starts):
                print(f"  [AudioMuse CLAP] {wi}/{len(starts)} windows",flush=True)
        basic,embedding,decoded,sample_rate=analyze_track(
            str(path),config.MOOD_LABELS,model_paths,onnx_sessions=musicnn_sessions,return_audio=True)
        if not basic or not basic.get("moods"):
            raise RuntimeError(f"AudioMuse MusicNN/basic analysis failed: {path.name}")
        moods=sorted(((str(k),float(v)) for k,v in basic["moods"].items()),key=lambda x:(-x[1],x[0]))
        mean_scores={p["id"]:round(sum(w["clap_scores"][p["id"]] for w in windows)/len(windows),6) for p in labels}
        track={**entry,"duration_seconds":round(dur,3),"analysis_complete":True,
               "audiomuse":{"tempo_bpm":float(basic["tempo"]) if basic.get("tempo") is not None else None,
                            "energy":float(basic["energy"]) if basic.get("energy") is not None else None,
                            "key":basic.get("key"),"scale":basic.get("scale"),
                            "musicnn_top_tags":[{"tag":k,"score":round(v,6)} for k,v in moods[:8]],
                            "clap_track_mean":mean_scores,
                            "clap_top_tags":[{"id":p["id"],"similarity":mean_scores[p["id"]]} for p in sorted(labels,key=lambda p:(-mean_scores[p["id"]],p["id"]))[:8]],
                            "windows":windows,
                            "structure":_structure(windows,dur),
                            "sample_peak_dbfs":round(20*math.log10(max(float(np.max(np.abs(audio))),1e-8)),3),
                            "sample_rate_analysis":int(sample_rate or 16000),
                            "clap_model":"DCLAP EfficientAT epoch 36",
                            "musicnn_model":"AudioMuse MusiCNN"}}
        completed=[x for x in completed if x["filename"]!=track["filename"]]
        completed.append(track)
        completed.sort(key=lambda x:x["creation_order"])
        progress={"schema_version":1,"inventory_fingerprint":fingerprint,
                  "music_directory":str(MUSIC_DIR),"audiomuse":model_identity,
                  "prompts":labels,"crossfade_seconds":5,"window_seconds":WINDOW_SECONDS,
                  "tracks":completed,"complete":len(completed)==len(rows),
                  "updated_utc":dt.datetime.now(dt.timezone.utc).isoformat()}
        _atomic_json(PROGRESS_PATH,progress)
        del audio
    final=json.loads(PROGRESS_PATH.read_text(encoding="utf-8"))
    if len(final.get("tracks",[]))!=len(rows) or not all(x.get("analysis_complete") for x in final["tracks"]):
        raise RuntimeError("AudioMuse analysis incomplete; progress retained for resume")
    final["complete"]=True
    final["generated_utc"]=dt.datetime.now(dt.timezone.utc).isoformat()
    _atomic_json(ANALYSIS_PATH,final)
    _write_csv(final)
    _write_report(final)
    PROGRESS_PATH.unlink(missing_ok=True)
    return final


def _write_csv(data: dict) -> None:
    fields=["creation_order","pair_group","pair_slot","created_utc","filename","duration_seconds",
            "size_bytes","codec","sample_rate","channels","tempo_bpm","energy","key","scale",
            "sample_peak_dbfs","musicnn_top_tags","clap_top_tags","sha256"]
    with CSV_PATH.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
        for t in data["tracks"]:
            row={k:t.get(k) for k in fields if k not in {"tempo_bpm","energy","key","scale","musicnn_top_tags","clap_top_tags"}}
            a=t.get("audiomuse",{})
            row.update({"tempo_bpm":a.get("tempo_bpm"),"energy":a.get("energy"),"key":a.get("key"),"scale":a.get("scale"),
                        "musicnn_top_tags":"; ".join(x["tag"] for x in a.get("musicnn_top_tags",[])),
                        "clap_top_tags":"; ".join(f'{x["id"]}:{x["similarity"]:.3f}' for x in a.get("clap_top_tags",[]))})
            w.writerow(row)


def _write_report(data: dict) -> None:
    tracks=data["tracks"]
    durations=[x["duration_seconds"] for x in tracks]
    rows=["# Deleted Reddit Stories REAL music analysis","",
          f"Tracks: {len(tracks)} | creation order: Windows file creation timestamp (`st_ctime_ns`) | groups: consecutive pairs.",
          f"AudioMuse commit: `{data['audiomuse']['commit']}`; inference provider: CPU only.",
          f"Total source runtime: {sum(durations)/60:.2f} min | shortest: {min(durations):.2f}s | longest: {max(durations):.2f}s.",
          f"Default crossfade: 5.0s. Minimum usable cue for two full 5s fades: 10.0s. Universal per-track hold ceiling from shortest source: {max(0,min(durations)-5):.2f}s before subtracting any nonzero source start offset.",
          "CLAP values are cosine similarities/rankings, not probabilities. File names and pair positions are preserved exactly.",""]
    for group in range(1,(len(tracks)+1)//2+1):
        pair=[t for t in tracks if t["pair_group"]==group]
        if not pair: continue
        rows += [f"## Creation pair {group:02d}"]
        for t in pair:
            a=t["audiomuse"]
            clap=", ".join(f"{x['id']} ({x['similarity']:.3f})" for x in a.get("clap_top_tags",[])[:5])
            genre=", ".join(f"{x['tag']} ({x['score']:.2f})" for x in a.get("musicnn_top_tags",[])[:4])
            st=a["structure"]
            rise=", ".join(f"{x['time_seconds']:.0f}s (+{x['rise_db']:.1f}dB)" for x in st.get("rise_candidates",[])[:3]) or "no strong rise detected"
            drop=", ".join(f"{x['time_seconds']:.0f}s (-{x['drop_db']:.1f}dB)" for x in st.get("drop_candidates",[])[:3]) or "no strong drop detected"
            rows += [f"- **#{t['creation_order']:02d} slot {t['pair_slot']}: `{t['filename']}`**",
                     f"  - Created UTC: {t['created_utc']} | duration {t['duration_seconds']/60:.2f} min | {t['codec']} {t['sample_rate']} Hz / {t['channels']} ch | sample peak {a['sample_peak_dbfs']:.1f} dBFS.",
                     f"  - AudioMuse CLAP: {clap}.",f"  - AudioMuse MusicNN: {genre}.",
                     f"  - Structure: long opening likely = {st['long_intro_likely']}; suggested rises: {rise}; drops: {drop}."]
        rows.append("")
    rows += ["## Usage implications","",
             "- All cue starts are chosen from measured 10-second CLAP windows; source-region bounds are checked before rendering.",
             "- Long intros are avoided by preferring compatible rise/drop or later high-similarity windows; if none fit, the planner selects the best usable measured window and records that fallback.",
             "- Consecutive track changes use 5-second audio crossfades; the per-episode timeline is rendered to the exact video duration.",
             f"- {len(tracks)} tracks provide {sum(durations)/60:.2f} min raw runtime; an approximately two-hour episode reuses compatible excerpts only after the source pool has been spread and cooldown constraints allow it. No source file is edited.",
             f"- Pair groups are determined strictly by creation order: {len(tracks)//2} complete pairs plus {len(tracks)%2} unpaired track(s).",""]
    REPORT_PATH.write_text("\n".join(rows),encoding="utf-8")


def main() -> int:
    ap=argparse.ArgumentParser()
    ap.add_argument("--force",action="store_true")
    ap.add_argument("--ffprobe",default=None)
    args=ap.parse_args()
    if sys.version_info < (3,12):
        venv_python=AUDIOMUSE_ROOT/".venv-analysis"/"Scripts"/"python.exe"
        if not venv_python.is_file():
            raise RuntimeError(f"AudioMuse analysis needs its isolated Python 3.12 venv: {venv_python}")
        forwarded=[str(venv_python),str(HERE/"analyze_real_music.py"),*sys.argv[1:]]
        print("[AudioMuse] relaunching analysis with isolated CPU-only Python 3.12",flush=True)
        return subprocess.run(forwarded,cwd=str(ROOT)).returncode
    if args.ffprobe:
        os.environ["FFPROBE"]=args.ffprobe
    data=analyze(args.force)
    print(json.dumps({"complete":data["complete"],"tracks":len(data["tracks"]),
                      "groups":len({x['pair_group'] for x in data['tracks']}),
                      "total_minutes":round(sum(x['duration_seconds'] for x in data['tracks'])/60,2),
                      "shortest_seconds":min(x['duration_seconds'] for x in data['tracks']),
                      "longest_seconds":max(x['duration_seconds'] for x in data['tracks']),
                      "analysis":str(ANALYSIS_PATH),"report":str(REPORT_PATH),"csv":str(CSV_PATH)},indent=2))
    return 0

if __name__=="__main__":
    raise SystemExit(main())
