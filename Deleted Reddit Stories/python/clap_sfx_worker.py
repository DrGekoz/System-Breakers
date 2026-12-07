"""Isolated CPU LAION-CLAP worker; parent supplies a JSON request file."""
from __future__ import annotations
import json,sys
from pathlib import Path
import numpy as np

_VENDOR=Path(__file__).resolve().parent/"clap_vendor"
if _VENDOR.is_dir() and str(_VENDOR) not in sys.path:
 sys.path.insert(0,str(_VENDOR))

def main():
 req=json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
 import torch
 torch.set_grad_enabled(False)
 torch.set_num_threads(max(1,min(8,torch.get_num_threads())))
 if torch.cuda.device_count()!=0:raise RuntimeError("CUDA devices visible; refusing CLAP worker outside CPU-only mode")
 from laion_clap import CLAP_Module
 model=CLAP_Module(enable_fusion=False,device="cpu")
 model.load_ckpt(ckpt=req["checkpoint"],verbose=False)
 mode=req["mode"]
 if mode=="text":
  vectors=np.asarray(model.get_text_embedding(req["prompts"],use_tensor=False),dtype=np.float32)
 elif mode=="audio":
  paths=req["paths"];batch=max(1,int(req.get("batch_size",8)));chunks=[]
  for start in range(0,len(paths),batch):
   part=paths[start:start+batch]
   chunks.append(np.asarray(model.get_audio_embedding_from_filelist(part,use_tensor=False),dtype=np.float32))
   print(f"[CPU CLAP audio] {min(start+len(part),len(paths))}/{len(paths)}",flush=True)
  vectors=np.concatenate(chunks,axis=0) if chunks else np.empty((0,0),dtype=np.float32)
 else:raise ValueError(f"unknown worker mode {mode}")
 if vectors.ndim!=2 or not np.isfinite(vectors).all():raise RuntimeError("CLAP returned invalid embeddings")
 out=Path(req["output_npz"]);out.parent.mkdir(parents=True,exist_ok=True);np.savez_compressed(out,embeddings=vectors)
 print(json.dumps({"mode":mode,"rows":len(vectors),"dimensions":int(vectors.shape[1]),"device":"cpu","cuda_device_count":torch.cuda.device_count()}),flush=True)
if __name__=="__main__":main()
