"""Build a non-destructive source tag catalog for all classified torrent WAVs."""
from __future__ import annotations
import json,re
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
CACHE=ROOT/"cache"/"sfx_library"
BUNDLE=CACHE/"torrent-grab-retry"/"Ghosthack x Boom Library - Sound FX & Foley Bundle"
CLASS_REPORT=CACHE/"sfx_clap_classification_review.json"
INDEX=CACHE/"index.json"
OUT=CACHE/"source_tags_catalog.json"

def phrase(s:str)->str:
 s=Path(s).stem
 s=re.sub(r"^Ghosthack-[A-Za-z0-9]+_", "",s,flags=re.I)
 s=re.sub(r"(?:[_ -]+)\d{1,3}$", "",s)
 s=s.replace("_"," ")
 s=re.sub(r"\s+"," ",s).strip(" -_")
 return s

def add_tag(tags:list[str],seen:set[str],value:str):
 value=phrase(value)
 if not value:return
 key=value.casefold()
 if key not in seen:seen.add(key);tags.append(value)

def main():
 report=json.loads(CLASS_REPORT.read_text(encoding="utf-8"));idx=json.loads(INDEX.read_text(encoding="utf-8"))
 prompts={}
 for key,e in (idx.get("entries") or {}).items():
  if e.get("source")!="torrent":continue
  for rel in e.get("source_files") or []:
   k=str(Path(rel)).replace("/","\\").casefold()
   prompts.setdefault(k,[]).append({"key":key,"prompt":str(e.get("prompt") or ""),"kind":e.get("kind")})
 rows=[]
 for rec in report.get("items",[]):
  rel=str(rec["file"]);p=(BUNDLE/rel).resolve()
  try:p.relative_to(BUNDLE.resolve())
  except ValueError:raise RuntimeError(f"path escaped source bundle: {rel}")
  tags=[];seen=set()
  parts=Path(rel).parts
  for folder in parts[:-1]:add_tag(tags,seen,folder)
  add_tag(tags,seen,parts[-1])
  refs=prompts.get(rel.replace("/","\\").casefold(),[])
  # Keep association labels as aliases, not as validated descriptions.
  aliases=[];alias_seen=set()
  for ref in refs:
   q=ref["prompt"].strip()
   if q and q.casefold() not in alias_seen:alias_seen.add(q.casefold());aliases.append(q)
  proposal=rec.get("proposed_class","uncertain")
  margin=float(rec.get("margin") or 0.0)
  rows.append({"path":rel,"absolute_path":str(p),"bytes":p.stat().st_size if p.is_file() else None,"duration_s":float(rec.get("duration_s") or 0),
   "tags":tags,"catalog_prompt_aliases":aliases,"catalog_kind_aliases":sorted({x["kind"] for x in refs if x.get("kind")}),
   "class_proposal":proposal,"class_evidence":{"model_label":rec.get("top_label"),"score":rec.get("top_score"),"runner_up":rec.get("runner_up"),"margin":margin,"margin_threshold":rec.get("margin_threshold"),"semantic_subtype":rec.get("semantic_subtype")},
   "manual_review_required":proposal=="uncertain" or margin<0.08 or proposal=="ambience",
   "action":"metadata-only; source WAV and production index unchanged"})
 if len(rows)!=int(report.get("files",-1)):raise RuntimeError(f"catalog rows {len(rows)} != classified count {report.get('files')}")
 if any(not r["tags"] for r in rows):raise RuntimeError("empty tag list found")
 data={"schema_version":1,"description":"Path-derived descriptive tags plus separate existing prompt aliases; class proposals are model-aided candidates, not an authorization to move or retag production assets.","source_root":str(BUNDLE.resolve()),"files":len(rows),"tagged_files":sum(bool(r["tags"]) for r in rows),"review_required":sum(r["manual_review_required"] for r in rows),"items":rows}
 tmp=OUT.with_suffix(OUT.suffix+".tmp");tmp.write_text(json.dumps(data,indent=2,ensure_ascii=False),encoding="utf-8");tmp.replace(OUT)
 print(json.dumps({"output":str(OUT),"files":len(rows),"tagged_files":data["tagged_files"],"review_required":data["review_required"],"rows_with_catalog_aliases":sum(bool(r["catalog_prompt_aliases"]) for r in rows)},indent=2))
if __name__=="__main__":main()
