"""Human shot-reference review bridge for the System Breakers pipelines."""
from __future__ import annotations
import json, os
from pathlib import Path

def apply_review(shots: list[dict]) -> list[dict]:
    """Apply only user-edited refs; LLM narration, character and shot decisions remain authoritative."""
    raw=os.environ.get("SYSTEM_BREAKERS_SHOT_REVIEW_FILE","").strip()
    if not raw or not Path(raw).is_file(): return shots
    try: data=json.loads(Path(raw).read_text(encoding="utf-8"))
    except Exception: return shots
    rows=data.get("shots",[]) if isinstance(data,dict) else []
    by_id={str(x.get("id")):x for x in rows if isinstance(x,dict) and x.get("id") is not None}
    out=[]; changed=0
    for i,shot in enumerate(shots):
        review=by_id.get(str(shot.get("id") or shot.get("shot_id") or shot.get("narration_idx") or i))
        if review is None and i<len(rows): review=rows[i]
        item=dict(shot)
        if isinstance(review,dict) and isinstance(review.get("refs"),list):
            refs=[str(x).strip() for x in review["refs"] if str(x).strip()]
            item["review_image_refs"]=refs
            item["image_refs"]=refs
            item["refs"]=refs
            item["ref_paths"]=refs
            item["references"]=refs
            item["image_references"]=refs
            item["character_refs"]=refs
            if refs: item["image"]=refs[0]
            changed+=1
        out.append(item)
    print(f"[SHOT REVIEW] applied reviewed refs to {changed}/{len(out)} shots", flush=True)
    return out
