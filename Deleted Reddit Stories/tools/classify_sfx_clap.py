"""CPU-only CLAP audit for the imported 872-file sound-effects bundle.

Writes a review report only. It never moves audio or changes the production
index/catalog. Candidate class is ambience bed vs discrete one-shot; CLAP
similarities are relative evidence, not calibrated probabilities or proof that
a loop seam is seamless.
"""
from __future__ import annotations
import argparse, csv, json, os, sys
from pathlib import Path
import numpy as np

ROOT=Path(__file__).resolve().parents[1]
BUNDLE=ROOT/"cache"/"sfx_library"/"torrent-grab-retry"/"Ghosthack x Boom Library - Sound FX & Foley Bundle"
MODEL_DIR=ROOT/"cache"/"music"/"audiomuse_models"
AUDIO_MUSE=ROOT.parent/"AudioMuse-AI"
OUT=ROOT/"cache"/"sfx_library"
PROMPTS=[
 {"id":"ambience","prompt":"A continuous environmental ambience bed, a sustained background sound that persists over time."},
 {"id":"one_shot","prompt":"A single discrete one-shot sound effect, one isolated event that starts and ends once."},
 {"id":"periodic","prompt":"A repeated periodic sound effect with distinct repeated pulses or impacts, not a continuous ambience bed."},
]

def main():
 p=argparse.ArgumentParser(description=__doc__);p.add_argument("--limit",type=int,default=0,help="audit first N files for a smoke test; 0 means all");p.add_argument("--min-margin",type=float,default=.025);a=p.parse_args()
 if not BUNDLE.is_dir():raise SystemExit(f"bundle missing: {BUNDLE}")
 os.environ.update({"POSTGRES_HOST":"127.0.0.1","POSTGRES_PORT":"1","CLAP_ENABLED":"true","CLAP_AUDIO_MODEL_PATH":str(MODEL_DIR/"model_epoch_36.onnx"),"CLAP_TEXT_MODEL_PATH":str(MODEL_DIR/"clap_text_model.onnx"),"LYRICS_ENABLED":"false","LYRICS_ASR_ENABLE":"false","LYRICS_API_ENABLE":"false","LYRICS_MUSICNN_SKIP":"true"})
 sys.path.insert(0,str(AUDIO_MUSE));sys.path.insert(0,str(ROOT/"python"))
 import onnxruntime as ort
 if "CUDAExecutionProvider" in ort.get_available_providers():raise RuntimeError("GPU provider detected; refusing classification run to protect the single-GPU-process rule")
 from analyze_real_music import _import_audiomuse
 _,loader,_,_,analyze_audio,get_texts=_import_audiomuse()
 text=np.asarray(get_texts([x["prompt"] for x in PROMPTS]),dtype=np.float32)
 if text.ndim!=2 or len(text)!=len(PROMPTS):raise RuntimeError("CLAP text embeddings unavailable")
 from tasks.clap_analyzer import get_clap_text_model
 text_providers=get_clap_text_model().get_providers()
 if "CUDAExecutionProvider" in text_providers:raise RuntimeError(f"CLAP text encoder unexpectedly using GPU: {text_providers}")
 text=text/np.maximum(np.linalg.norm(text,axis=1,keepdims=True),1e-12)
 files=sorted((x for x in BUNDLE.rglob("*.wav") if x.is_file()),key=lambda x:str(x).casefold())
 if a.limit:files=files[:a.limit]
 results=[]
 for i,path in enumerate(files,1):
  audio,sr=loader(str(path),target_sr=48000)
  if audio is None or not len(audio):raise RuntimeError(f"AudioMuse decode failed: {path}")
  audio=np.asarray(audio,dtype=np.float32).reshape(-1); duration=len(audio)/48000
  # Clip to 10s for the reference model; long files use beginning, midpoint and end.
  n=480000
  starts=[0] if len(audio)<=n else sorted(set([0,max(0,(len(audio)-n)//2),len(audio)-n]))
  window_scores=[]
  for start in starts:
   emb,clip_dur,nwin=analyze_audio(str(path),native_audio=audio[start:start+n],native_sr=48000)
   from tasks.clap_analyzer import get_clap_audio_model
   active_audio_providers=get_clap_audio_model().get_providers()
   if "CUDAExecutionProvider" in active_audio_providers:raise RuntimeError(f"CLAP audio encoder unexpectedly using GPU: {active_audio_providers}")
   if emb is None or not nwin:raise RuntimeError(f"CLAP audio embedding failed: {path}")
   vec=np.asarray(emb,dtype=np.float32).reshape(-1); vec=vec/max(float(np.linalg.norm(vec)),1e-12)
   window_scores.append((vec@text.T).tolist())
  scores=np.mean(np.asarray(window_scores,dtype=np.float32),axis=0)
  order=sorted(range(len(scores)),key=lambda j:(-float(scores[j]),PROMPTS[j]["id"]))
  winner=order[0];margin=float(scores[winner]-scores[order[1]])
  raw_label=PROMPTS[winner]["id"] if margin>=a.min_margin else "uncertain"
  if raw_label=="ambience" and duration<5:raw_label="uncertain"
  if raw_label=="one_shot" and duration>20:raw_label="uncertain"
  # A repeated impact/footstep/tool sequence is a discrete effect asset, not a
  # continuous bed; retain its subtype as evidence without inventing a 4th kind.
  label="one_shot" if raw_label=="periodic" else raw_label
  subtype="repeating_event_sequence" if raw_label=="periodic" else ("continuous_bed" if label=="ambience" else label)
  rel=str(path.relative_to(BUNDLE))
  results.append({"file":rel,"duration_s":round(duration,4),"windows_scored":len(starts),"proposed_class":label,"semantic_subtype":subtype,"top_label":PROMPTS[winner]["id"],"top_score":round(float(scores[winner]),6),"runner_up":PROMPTS[order[1]]["id"],"runner_up_score":round(float(scores[order[1]]),6),"margin":round(margin,6),"margin_threshold":a.min_margin,"score_by_label":{PROMPTS[j]["id"]:round(float(scores[j]),6) for j in range(len(PROMPTS))},"source_path_semantic_hint":path.parent.name+" / "+path.name,"catalog_action":"review only; no move/retag"})
  if i%25==0 or i==len(files):print(f"[CPU CLAP classify] {i}/{len(files)}",flush=True)
 from collections import Counter
 summary={"schema_version":1,"model":"AudioMuse DCLAP EfficientAT epoch 36 ONNX","model_dir":str(MODEL_DIR),"execution_providers":ort.get_available_providers(),"active_text_providers":text_providers,"active_audio_providers":active_audio_providers,"files":len(results),"counts":dict(Counter(x["proposed_class"] for x in results)),"margin_threshold":a.min_margin,"decision_note":"CLAP scores are relative rankings, not probabilities. Ambience requires sustained duration; loop seam quality is not inferred. No catalog writes, retags, moves, or deletions.","csv":str(OUT/"sfx_clap_classification_review.csv"),"json":str(OUT/"sfx_clap_classification_review.json"),"items":results}
 OUT.mkdir(parents=True,exist_ok=True)
 tmp=OUT/"sfx_clap_classification_review.json.tmp";tmp.write_text(json.dumps(summary,indent=2,ensure_ascii=False),encoding="utf-8");tmp.replace(OUT/"sfx_clap_classification_review.json")
 csvpath=OUT/"sfx_clap_classification_review.csv"
 with csvpath.open("w",newline="",encoding="utf-8-sig") as f:
  w=csv.DictWriter(f,fieldnames=["file","duration_s","windows_scored","proposed_class","semantic_subtype","top_label","top_score","runner_up","runner_up_score","margin","margin_threshold","score_by_label","source_path_semantic_hint","catalog_action"]);w.writeheader()
  for row in results:w.writerow({**row,"score_by_label":json.dumps(row["score_by_label"],sort_keys=True)})
 print(json.dumps({k:v for k,v in summary.items() if k!="items"},indent=2));return 0
if __name__=="__main__":raise SystemExit(main())
