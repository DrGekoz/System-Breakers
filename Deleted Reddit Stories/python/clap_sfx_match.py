"""CPU-only LAION-CLAP semantic ranking for the approved DRS SFX library.

Separate from sfx_library's prompt cache. CLAP selects audio; existing
ASR/timeline/hit alignment owns timing. Requires an explicit local checkpoint.
No auto-download, GPU selection, catalog mutation, or generated candidates.
"""
from __future__ import annotations
import argparse, hashlib, json, os, subprocess, sys, tempfile
from pathlib import Path
from typing import Callable
import numpy as np

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
CACHE_DIR=ROOT/"cache"/"sfx_library"
INDEX_JSON=CACHE_DIR/"index.json"
VECTORS_NPZ=CACHE_DIR/"clap_sfx_vectors.npz"
MANIFEST_JSON=CACHE_DIR/"clap_sfx_manifest.json"
TEXT_CACHE_JSON=CACHE_DIR/"clap_sfx_text_cache.json"
SCHEMA=2
_BACKEND=None
_BACKEND_CHECKPOINT=None

def sha256_file(path:Path, chunk:int=1<<20)->str:
    h=hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda:f.read(chunk),b""): h.update(block)
    return h.hexdigest()

def fingerprint(checkpoint:Path)->dict:
    checkpoint=Path(checkpoint).resolve()
    if not checkpoint.is_file(): raise FileNotFoundError(f"Explicit local LAION-CLAP checkpoint missing: {checkpoint}")
    return {"provider":"laion-clap","checkpoint_name":checkpoint.name,"checkpoint_path":str(checkpoint),"checkpoint_sha256":sha256_file(checkpoint),"fusion":False,"sample_rate":48000,"device":"cpu","preprocess":"laion-clap-reference-v1"}

def normalize_rows(vectors:np.ndarray)->np.ndarray:
    a=np.asarray(vectors,dtype=np.float32)
    if a.ndim==1:a=a[None,:]
    if a.ndim!=2 or not np.isfinite(a).all():raise ValueError("embeddings must be a finite 2D matrix")
    norms=np.linalg.norm(a,axis=1,keepdims=True)
    if np.any(norms<=1e-12):raise ValueError("zero-norm embedding")
    return a/norms

def _semantic_tokens(text:str)->set[str]:
    stop={"a","an","the","of","sound","sfx","audio","effect","effects","single","short","long","very","near","distant","steady","continuous","background","one","shot","being","ghosthack","hit","loop","take","small","medium","large"}
    words=[]
    for word in __import__("re").findall(r"[a-z]+",str(text or "").lower()):
        if word.endswith("ing") and len(word)>5:
            base=word[:-3];word=base[:-1] if len(base)>1 and base[-1]==base[-2] else base
        elif word.endswith("ed") and len(word)>4:
            base=word[:-2];word=base[:-1] if len(base)>1 and base[-1]==base[-2] else base
        elif word.endswith("s") and len(word)>4:word=word[:-1]
        if word and word not in stop:words.append(word)
    return set(words)

def rank_vectors(query:np.ndarray,matrix:np.ndarray,metadata:list[dict],*,kind:str,requested_seconds:float|None=None,limit:int=5,query_text:str="")->list[dict]:
    """Rank by CLAP plus small transparent filename/prompt and duration reranks."""
    q=normalize_rows(np.asarray(query,dtype=np.float32))[0];m=normalize_rows(matrix)
    if len(metadata)!=len(m):raise ValueError("metadata/vector row count mismatch")
    scores=m@q;q_tokens=_semantic_tokens(query_text);rows=[]
    for i,item in enumerate(metadata):
        candidate_kind=item.get("kind")
        if candidate_kind!=kind and not (kind=="sfx" and candidate_kind=="uncertain"):continue
        duration=float(item.get("duration_s") or 0);onset=float(item.get("onset_s") or 0)
        dist=abs(duration-float(requested_seconds)) if requested_seconds else 0.0
        item_tokens=_semantic_tokens(str(item.get("prompt") or "")+" "+Path(str(item.get("path") or "")).stem+" "+" ".join(item.get("tags") or []))
        overlap=(len(q_tokens&item_tokens)/min(len(q_tokens),len(item_tokens))) if q_tokens and item_tokens else 0.0
        duration_penalty=min(dist,10.0)*0.01
        uncertainty_penalty=0.05 if candidate_kind=="uncertain" else 0.0
        adjusted=float(scores[i])+0.25*overlap-duration_penalty-uncertainty_penalty
        rows.append({**item,"score":float(scores[i]),"selection_score":adjusted,"semantic_overlap":overlap,"duration_penalty":duration_penalty,"uncertainty_penalty":uncertainty_penalty,"duration_distance_s":dist})
    rows.sort(key=lambda x:(-x["selection_score"],-x["score"],x["duration_distance_s"],float(x.get("onset_s") or 0),str(x.get("key") or x.get("path") or "")))
    return rows[:max(0,int(limit))]

def _atomic_json(path:Path,value:dict)->None:
    path.parent.mkdir(parents=True,exist_ok=True); tmp=path.with_name(path.name+".tmp")
    tmp.write_text(json.dumps(value,indent=2,ensure_ascii=False),encoding="utf-8"); tmp.replace(path)

def _worker_python()->Path:
    configured=os.environ.get("DRS_CLAP_PYTHON")
    candidate=Path(configured) if configured else Path(r"C:/Users/josep/AppData/Local/Programs/Python/Python311/python.exe")
    if candidate.is_file():return candidate
    return Path(sys.executable)

def _run_worker(request:dict)->np.ndarray:
    CACHE_DIR.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="clap-worker-",dir=CACHE_DIR) as temp:
        work=Path(temp);req=work/"request.json";out=work/"vectors.npz"
        req.write_text(json.dumps({**request,"output_npz":str(out)}),encoding="utf-8")
        env=os.environ.copy()
        vendor=HERE/"clap_vendor"
        if vendor.is_dir():
            old_path=env.get("PYTHONPATH","")
            env["PYTHONPATH"]=str(vendor)+(os.pathsep+old_path if old_path else "")
        env["CUDA_VISIBLE_DEVICES"]="";env["CUDA_DEVICE_ORDER"]="PCI_BUS_ID"
        proc=subprocess.run([str(_worker_python()),str(HERE/"clap_sfx_worker.py"),str(req)],capture_output=True,text=True,env=env,timeout=7200)
        if proc.returncode:
            raise RuntimeError("CPU CLAP worker failed: "+(proc.stderr or proc.stdout or f"exit {proc.returncode}")[-3000:])
        if not out.is_file():raise RuntimeError("CPU CLAP worker reported success without an embedding file: "+(proc.stdout or "")[-1000:])
        arr=np.load(out,allow_pickle=False)["embeddings"]
        if arr.ndim!=2 or not np.isfinite(arr).all():raise RuntimeError("CPU CLAP worker wrote invalid vectors")
        print((proc.stdout or "").strip(),flush=True)
        return np.asarray(arr,dtype=np.float32)

def _resolve_sources(root:Path,index:dict)->list[dict]:
    approved=(root/"cache"/"sfx_library"/"torrent-grab-retry"/"Ghosthack x Boom Library - Sound FX & Foley Bundle").resolve()
    catalog_path=root/"cache"/"sfx_library"/"source_tags_catalog.json"
    verification_path=root/"cache"/"sfx_library"/"source_audio_verification.json"
    if not catalog_path.is_file():raise RuntimeError(f"All-source tag catalog required: {catalog_path}")
    if not verification_path.is_file():raise RuntimeError(f"Full-playability verification report required: {verification_path}")
    catalog=json.loads(catalog_path.read_text(encoding="utf-8"));verification=json.loads(verification_path.read_text(encoding="utf-8"))
    if verification.get("playable")!=verification.get("wav_count"):raise RuntimeError("Source bundle contains WAVs that did not pass full-read playability validation")
    if catalog.get("files")!=verification.get("playable"):raise RuntimeError("Tag catalog and verified WAV counts differ")
    output=[];seen=set()
    for row in catalog.get("items",[]):
        rel=str(row.get("path") or "");p=(approved/rel).resolve()
        try:p.relative_to(approved)
        except ValueError:raise RuntimeError(f"Source path escapes approved SFX bundle: {rel}")
        if not p.is_file() or p.suffix.lower()!=".wav":raise RuntimeError(f"Verified source WAV is now missing: {p}")
        key_path=str(p).casefold()
        if key_path in seen:raise RuntimeError(f"Duplicate source path in all-WAV tag catalog: {rel}")
        seen.add(key_path)
        proposal=str(row.get("class_proposal") or "uncertain")
        kind={"one_shot":"sfx","ambience":"ambience"}.get(proposal,"uncertain")
        tags=list(row.get("tags") or [])
        output.append({"key":"src_"+hashlib.sha1(rel.casefold().encode()).hexdigest()[:16],
          "prompt":" ".join(tags),"kind":kind,"class_proposal":proposal,
          "class_evidence":row.get("class_evidence",{}),"manual_review_required":bool(row.get("manual_review_required",True)),
          "catalog_prompt_aliases":list(row.get("catalog_prompt_aliases") or []),"catalog_kind_aliases":list(row.get("catalog_kind_aliases") or []),
          "tags":tags,"path":str(p),"relative_path":rel,"duration_s":float(row.get("duration_s") or 0),
          "content_sha256":sha256_file(p)})
    if len(output)!=verification.get("playable"):raise RuntimeError(f"Resolved only {len(output)} of {verification.get('playable')} verified WAVs")
    return output

def build_index(checkpoint:Path,*,root:Path=ROOT,batch_size:int=8,progress:Callable[[int,int],None]|None=None)->dict:
    checkpoint=Path(checkpoint); fp=fingerprint(checkpoint)
    index=json.loads((Path(root)/"cache/sfx_library/index.json").read_text(encoding="utf-8")); sources=_resolve_sources(Path(root),index)
    if not sources:raise RuntimeError("No eligible approved torrent source WAVs found")
    old={};old_model=None
    try:
        old_manifest=json.loads(MANIFEST_JSON.read_text(encoding="utf-8"));old_model=old_manifest.get("model")
        if old_model==fp:
            old_vectors=np.load(VECTORS_NPZ,allow_pickle=False)["embeddings"]
            for i,item in enumerate(old_manifest.get("items",[])):
                if i<len(old_vectors):old[(str(item.get("path","")).casefold(),item.get("content_sha256"))]=old_vectors[i]
    except (OSError,ValueError,KeyError,json.JSONDecodeError):pass
    embeddings=[None]*len(sources);pending=[];reused=0
    for i,item in enumerate(sources):
        vector=old.get((str(item["path"]).casefold(),item["content_sha256"]))
        if vector is not None:embeddings[i]=vector;reused+=1
        else:pending.append((i,item))
    if pending:
        pending_items=[x[1] for x in pending]
        arr=_run_worker({"mode":"audio","checkpoint":str(checkpoint.resolve()),"paths":[x["path"] for x in pending_items],"batch_size":max(1,int(batch_size))})
        if len(arr)!=len(pending_items):raise RuntimeError("CLAP worker returned wrong audio row count")
        for (target,_),vector in zip(pending,arr):embeddings[target]=vector
        if progress:progress(len(pending),len(pending))
    matrix=normalize_rows(np.asarray(embeddings,dtype=np.float32));CACHE_DIR.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=CACHE_DIR,suffix=".npz",delete=False) as tf:tmp=Path(tf.name)
    try:np.savez_compressed(tmp,embeddings=matrix);tmp.replace(VECTORS_NPZ)
    finally:tmp.unlink(missing_ok=True)
    manifest={"schema_version":SCHEMA,"model":fp,"items":sources,"vectors_file":VECTORS_NPZ.name,"vector_rows":len(sources),"reused_embeddings":reused}
    _atomic_json(MANIFEST_JSON,manifest)
    text_cache={"schema_version":SCHEMA,"model":fp,"embeddings":{}}
    try:
        prior=json.loads(TEXT_CACHE_JSON.read_text(encoding="utf-8"))
        if prior.get("model")==fp:text_cache=prior
    except (OSError,ValueError,json.JSONDecodeError):pass
    _atomic_json(TEXT_CACHE_JSON,text_cache)
    return {"items":len(sources),"embedded_now":len(pending),"reused_embeddings":reused,"manifest":str(MANIFEST_JSON),"vectors":str(VECTORS_NPZ),"model":fp}

def _load_cache(checkpoint:Path|None=None):
    if not MANIFEST_JSON.is_file() or not VECTORS_NPZ.is_file():raise RuntimeError("CLAP SFX index missing; run clap_sfx_match.py index --checkpoint <local .pt>")
    manifest=json.loads(MANIFEST_JSON.read_text(encoding="utf-8"))
    if manifest.get("schema_version")!=SCHEMA:raise RuntimeError("unsupported CLAP SFX index schema")
    if checkpoint is not None and manifest.get("model")!=fingerprint(checkpoint):raise RuntimeError("CLAP model/checkpoint fingerprint differs from cached index")
    arr=np.load(VECTORS_NPZ,allow_pickle=False)["embeddings"]
    if len(arr)!=len(manifest.get("items",[])):raise RuntimeError("CLAP cache rows do not match manifest")
    return manifest,arr

def prepare_text_embeddings(prompts:list[str],*,checkpoint:Path|None=None)->dict:
    manifest,_=_load_cache(checkpoint)
    try:cache=json.loads(TEXT_CACHE_JSON.read_text(encoding="utf-8"))
    except (OSError,ValueError,json.JSONDecodeError):cache={"schema_version":SCHEMA,"model":manifest["model"],"embeddings":{}}
    if cache.get("model")!=manifest.get("model"):raise RuntimeError("text embedding cache fingerprint mismatch")
    cache.setdefault("embeddings",{})
    unique=list(dict.fromkeys(" ".join(str(p).split()).strip() for p in prompts if str(p).strip()))
    missing=[]
    for prompt in unique:
        key=hashlib.sha256((json.dumps(manifest["model"],sort_keys=True)+"|"+prompt).encode()).hexdigest()
        if key not in cache["embeddings"]:missing.append((prompt,key))
    if missing:
        cp=Path(checkpoint or os.environ.get("DRS_CLAP_CHECKPOINT") or manifest["model"].get("checkpoint_path", ""))
        if not cp.is_file():raise RuntimeError("Set DRS_CLAP_CHECKPOINT to the indexed local checkpoint")
        vectors=_run_worker({"mode":"text","checkpoint":str(cp.resolve()),"prompts":[x[0] for x in missing]})
        if len(vectors)!=len(missing):raise RuntimeError("CLAP worker returned wrong text row count")
        normalized=normalize_rows(vectors)
        for (_,key),vector in zip(missing,normalized):cache["embeddings"][key]=vector.tolist()
        _atomic_json(TEXT_CACHE_JSON,cache)
    return {"requested":len(unique),"embedded_now":len(missing),"cache":str(TEXT_CACHE_JSON)}

def _text_vector(prompt:str,manifest:dict,model=None)->np.ndarray:
    prompt=" ".join(str(prompt).split()).strip()
    if not prompt:raise ValueError("prompt must not be empty")
    cache=json.loads(TEXT_CACHE_JSON.read_text(encoding="utf-8")) if TEXT_CACHE_JSON.exists() else {}
    if cache.get("model")!=manifest.get("model"):raise RuntimeError("text embedding cache fingerprint mismatch")
    key=hashlib.sha256((json.dumps(manifest["model"],sort_keys=True)+"|"+prompt).encode()).hexdigest()
    if key not in cache.get("embeddings",{}):
        prepare_text_embeddings([prompt])
        cache=json.loads(TEXT_CACHE_JSON.read_text(encoding="utf-8"))
    return np.asarray(cache["embeddings"][key],dtype=np.float32)

def match(prompt:str,kind:str,requested_seconds:float|None=None,*,limit:int=5,checkpoint:Path|None=None,model=None)->list[dict]:
    manifest,matrix=_load_cache(checkpoint);q=_text_vector(prompt,manifest,model=model)
    return rank_vectors(q,matrix,manifest["items"],kind=kind,requested_seconds=requested_seconds,limit=limit,query_text=prompt)

def main()->int:
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest="command",required=True)
    ix=sub.add_parser("index",help="build/update approved source embeddings using CPU");ix.add_argument("--checkpoint",required=True,type=Path);ix.add_argument("--batch-size",type=int,default=8);ix.add_argument("--dry-run",action="store_true")
    mt=sub.add_parser("match",help="rank approved cached SFX candidates for a text prompt");mt.add_argument("--prompt",required=True);mt.add_argument("--kind",choices=["sfx","ambience"],default="sfx");mt.add_argument("--seconds",type=float);mt.add_argument("--checkpoint",type=Path);mt.add_argument("--limit",type=int,default=5)
    a=p.parse_args()
    if a.command=="index":
        if a.dry_run:
            idx=json.loads(INDEX_JSON.read_text(encoding="utf-8"));rows=_resolve_sources(ROOT,idx);print(json.dumps({"eligible_files":len(rows),"model_download":False,"device":"cpu"},indent=2));return 0
        result=build_index(a.checkpoint,batch_size=a.batch_size,progress=lambda n,t:print(f"[CLAP index] {n}/{t}",flush=True));print(json.dumps(result,indent=2));return 0
    if a.command=="match":
        if a.checkpoint:os.environ["DRS_CLAP_CHECKPOINT"]=str(a.checkpoint)
        print(json.dumps(match(a.prompt,a.kind,a.seconds,limit=a.limit,checkpoint=a.checkpoint),indent=2));return 0
    return 2
if __name__=="__main__":raise SystemExit(main())
