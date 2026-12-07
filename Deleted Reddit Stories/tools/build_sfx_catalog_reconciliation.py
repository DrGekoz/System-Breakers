"""Produce reviewable, non-destructive DRS source/index classification conflicts."""
from __future__ import annotations
import csv,json
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
CACHE=ROOT/"cache"/"sfx_library"
INDEX=CACHE/"index.json"
TAGS=CACHE/"source_tags_catalog.json"
OUT_JSON=CACHE/"catalog_kind_conflicts.json"
OUT_CSV=CACHE/"catalog_kind_conflicts.csv"
def main():
 idx=json.loads(INDEX.read_text(encoding="utf-8"))["entries"]
 catalog=json.loads(TAGS.read_text(encoding="utf-8"))["items"]
 by={x["path"].replace("/","\\").casefold():x for x in catalog}
 rows=[]
 for key,e in idx.items():
  if e.get("source")!="torrent":continue
  kind="one_shot" if e.get("kind")=="sfx" else e.get("kind")
  for rel in e.get("source_files") or []:
   c=by.get(str(rel).replace("/","\\").casefold())
   if not c or c.get("class_proposal")=="uncertain" or c.get("class_proposal")==kind:continue
   rows.append({"key":key,"catalog_prompt":e.get("prompt"),"catalog_kind":e.get("kind"),"source_file":rel,"filename_tags":c.get("tags",[]),"model_class_proposal":c.get("class_proposal"),"model_margin":c.get("class_evidence",{}).get("margin"),"model_top_label":c.get("class_evidence",{}).get("model_label"),"catalog_action":"manual source/prompt binding review; no kind change applied","reason":"Class disagreement alone does not establish the correct prompt binding or ambience loop suitability."})
 out={"schema_version":1,"conflict_rows":len(rows),"unique_catalog_keys":len({x["key"] for x in rows}),"kind_counts":{},"no_mutations":True,"items":rows}
 counts={}
 for x in rows:
  pair=f"{x['catalog_kind']} -> {x['model_class_proposal']}";counts[pair]=counts.get(pair,0)+1
 out["kind_counts"]=counts
 tmp=OUT_JSON.with_suffix(".json.tmp");tmp.write_text(json.dumps(out,indent=2,ensure_ascii=False),encoding="utf-8");tmp.replace(OUT_JSON)
 fields=list(rows[0]) if rows else ["key","catalog_prompt","catalog_kind","source_file","filename_tags","model_class_proposal","model_margin","model_top_label","catalog_action","reason"]
 with OUT_CSV.open("w",newline="",encoding="utf-8-sig") as f:
  w=csv.DictWriter(f,fieldnames=fields);w.writeheader()
  for r in rows:w.writerow({**r,"filename_tags":"; ".join(r["filename_tags"])})
 print(json.dumps({"json":str(OUT_JSON),"csv":str(OUT_CSV),"conflict_rows":len(rows),"unique_catalog_keys":out["unique_catalog_keys"],"kind_counts":counts,"mutations":0},indent=2))
if __name__=="__main__":main()
