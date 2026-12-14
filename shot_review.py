"""Human shot-reference and prompt review bridge for System Breakers pipelines."""
from __future__ import annotations

import json
import os
from pathlib import Path


def review_shot_id(shot: dict, index: int = 0) -> str:
    """Return the stable id shared by the control plane and production code."""
    explicit = (shot.get("review_id") or shot.get("shot_review_id") or
                shot.get("id") or shot.get("shot_id"))
    if explicit is not None and str(explicit).strip():
        return str(explicit).strip()
    if shot.get("seq") is not None:
        try:
            return f"shot-{int(shot['seq'])}"
        except Exception:
            pass
    if shot.get("narration_idx") is not None:
        try:
            return f"shot-{int(shot['narration_idx']) + 1}"
        except Exception:
            pass
    return f"shot-{index + 1}"


def _review_row(rows: list, shot: dict, index: int):
    sid = review_shot_id(shot, index)
    for row in rows:
        if isinstance(row, dict) and str(row.get("id", "")) == sid:
            return row
    # Backwards compatibility with the first numeric/index review format.
    for key in (shot.get("id"), shot.get("shot_id"),
                shot.get("narration_idx"), index):
        if key is None:
            continue
        for row in rows:
            if isinstance(row, dict) and str(row.get("id", "")) == str(key):
                return row
    return rows[index] if index < len(rows) and isinstance(rows[index], dict) else None


def apply_review(shots: list[dict]) -> list[dict]:
    """Apply reviewed prompt/ref choices without changing narration or identity."""
    raw = os.environ.get("SYSTEM_BREAKERS_SHOT_REVIEW_FILE", "").strip()
    if not raw or not Path(raw).is_file():
        return shots
    try:
        data = json.loads(Path(raw).read_text(encoding="utf-8"))
    except Exception:
        return shots
    rows = data.get("shots", []) if isinstance(data, dict) else []
    out, refs_changed, prompts_changed = [], 0, 0
    for i, shot in enumerate(shots):
        review = _review_row(rows, shot, i)
        item = dict(shot)
        if isinstance(review, dict):
            # Presence, rather than truthiness, permits the user to remove all
            # refs and deliberately force a clean text-to-image shot.
            if isinstance(review.get("refs"), list):
                refs = [str(x).strip() for x in review["refs"] if str(x).strip()]
                item["review_image_refs"] = refs
                item["image_refs"] = refs
                item["refs"] = refs
                item["ref_paths"] = refs
                item["references"] = refs
                item["image_references"] = refs
                item["character_refs"] = refs
                item["review_refs_locked"] = True
                item["review_selection_locked"] = True
                if refs:
                    item["image"] = refs[0]
                refs_changed += 1
            prompt = review.get("prompt")
            if isinstance(prompt, str) and prompt.strip():
                item["review_prompt"] = prompt.strip()
                item["prompt"] = prompt.strip()
                item["_verified_prompt"] = prompt.strip()
                item["review_prompt_locked"] = True
                prompts_changed += 1
            item["review_id"] = review_shot_id(item, i)
            item["review_touched"] = bool(review.get("review_touched") or review.get("user_modified"))
        out.append(item)
    print(f"[SHOT REVIEW] applied refs to {refs_changed}/{len(out)} shots; "
          f"prompts to {prompts_changed}/{len(out)} shots", flush=True)
    return out
