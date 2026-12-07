"""Fill any concept entry that lacks two usable takes using AudioGen.

Torrent takes are never regenerated or overwritten. Missing picks are generated
as a batch, then linked as exactly two `variants` in the canonical index entry.
"""
from __future__ import annotations

import json
import sys
import argparse
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))
import sfx_library as lib  # noqa: E402
import sfx_concepts as concepts  # noqa: E402

SELECTION = ROOT / "temp" / "gopeed" / "selection.json"
AMBIENCE = {
    "rain", "wind", "fire", "hail", "forest ambience", "ocean waves", "stream water",
    "crowd murmur", "school ambience", "bar ambience", "church ambience",
    "office ambience", "factory", "farm", "supermarket", "airport", "casino",
    "train station", "camping", "pool swim", "gym", "construction",
}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan-only", action="store_true")
    args = ap.parse_args()
    selection = json.loads(SELECTION.read_text(encoding="utf-8"))
    torrent = selection["per_concept"]
    index = lib.load_index()
    concepts_by_name = {name: (query, category, rx)
                        for name, query, category, rx in concepts.CONCEPTS}

    jobs: list[dict] = []
    plan: dict[str, dict] = {}
    for name in concepts.NAMES:
        prompt = concepts.pipeline_prompt(name)
        kind = "ambience" if name in AMBIENCE else "sfx"
        seconds = lib.AMBIENCE_BUCKET if kind == "ambience" else 6.0
        key = lib.cache_key(prompt, kind, seconds)
        source_prompt = concepts.query_for(name)
        source_key = lib.cache_key(source_prompt, kind, seconds)
        entry = (index.get("entries") or {}).get(key) or {}
        source_entry = (index.get("entries") or {}).get(source_key) or {}

        # Gather the canonical entry first, then the original synonym prompt and
        # its separately cached alternate take, if this concept used an alias.
        variants: list[str] = []
        for candidate in (entry, source_entry):
            for v in candidate.get("variants") or []:
                if isinstance(v, str) and (lib.CACHE_DIR / v).is_file() and v not in variants:
                    variants.append(v)
            path = candidate.get("path")
            if path and (lib.CACHE_DIR / path).is_file() and path not in variants:
                variants.append(path)
        alt_key = lib.cache_key(source_prompt + " alternate take", kind, seconds)
        alt_entry = (index.get("entries") or {}).get(alt_key) or {}
        alt_path = alt_entry.get("path")
        if alt_path and (lib.CACHE_DIR / alt_path).is_file() and alt_path not in variants:
            variants.append(alt_path)
        variants = variants[:2]
        if len(variants) >= 2:
            continue

        torrent_picks = torrent.get(name, [])
        if entry.get("source") == "torrent":
            variants = [v for v in (entry.get("variants") or [])
                        if (lib.CACHE_DIR / v).is_file()][:2]
        need = max(0, 2 - len(variants))
        if need == 0:
            continue
        ids = []
        for n in range(need):
            # Short concept prompt plus a take suffix; no scene prose.
            suffix = " alternate take" if (variants or n > 0) else ""
            gen_prompt = prompt + suffix
            job_id = f"{name}|take{len(variants)+n+1}"
            jobs.append({"id": job_id, "prompt": gen_prompt, "kind": kind,
                         "seconds": seconds})
            ids.append(job_id)
        plan[name] = {"key": key, "prompt": prompt, "kind": kind,
                      "seconds": seconds, "existing": variants, "job_ids": ids,
                      "torrent_picks": torrent_picks}

    print(f"Concepts needing generated fill: {len(plan)}; generation jobs: {len(jobs)}")
    if args.plan_only:
        for name, row in plan.items():
            print(f"[PLAN] {name}: existing={len(row['existing'])}, generate={len(row['job_ids'])}, kind={row['kind']}")
        return 0
    if not jobs:
        print("All concepts already have two working takes.")
        return 0

    results = lib.ensure(jobs, tag="sfx-variant-fill")
    errors = [r for r in results if r.get("error") or not r.get("path")]
    if errors:
        for r in errors:
            print(f"[FAIL] {r.get('prompt')}: {r.get('error')}")
        return 1

    by_id = {job["id"]: result for job, result in zip(jobs, results)}
    index = lib.load_index()
    for name, row in plan.items():
        variants = list(row["existing"])
        for job_id in row["job_ids"]:
            result = by_id[job_id]
            rel = Path(result["path"]).resolve().relative_to(lib.CACHE_DIR.resolve())
            rel_text = str(rel).replace("\\", "/")
            if rel_text not in variants:
                variants.append(rel_text)
        # If torrent has exactly one choice and no cache take, preserve its path.
        for pick in row["torrent_picks"]:
            torrent_path = pick.get("imported_path")
            if torrent_path and torrent_path not in variants:
                variants.insert(0, torrent_path)
        variants = variants[:2]
        if len(variants) != 2:
            print(f"[FAIL] {name}: only {len(variants)} takes available")
            return 1

        entry = (index.get("entries") or {}).get(row["key"]) or {}
        entry.update({"key": row["key"], "prompt": row["prompt"],
                      "norm": lib.normalise_prompt(row["prompt"]),
                      "kind": row["kind"], "bucket_s": row["seconds"],
                      "path": variants[0], "variants": variants,
                      "variant_count": 2, "variant_policy": "50/50"})
        index.setdefault("entries", {})[row["key"]] = entry
        print(f"[OK] {name}: {variants[0]} | {variants[1]}")

    lib.save_index(index)
    print(f"\nSaved {len(plan)} concept entries; generation jobs: {len(jobs)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
