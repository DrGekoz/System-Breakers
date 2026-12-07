"""Generate the canonical SFX set (simple prompts, sane lengths).

Runs the real sound-stage generation path - cache-first, AudioGen for misses,
Higgs TTS stopped and restarted around the GPU work - so this is exactly what a new
episode does. Idempotent: anything already cached is skipped.

  python tools/generate_canonical_sfx.py            # generate missing only
  python tools/generate_canonical_sfx.py --dry-run  # show HIT/MISS and exit
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
sys.path.insert(0, str(ROOT / "python"))

import sfx_library  # noqa: E402
import story_action_sfx as sas  # noqa: E402


def canonical_cues() -> list[dict]:
    seen: dict[str, dict] = {}
    for rule, (prompt, seconds, repeat_s) in sas.CANONICAL_SFX.items():
        cue = seen.setdefault(prompt, {"prompt": prompt, "kind": "sfx",
                                       "seconds": float(seconds),
                                       "repeat_s": float(repeat_s),
                                       "used_by": []})
        cue["used_by"].append(rule)
    return sorted(seen.values(), key=lambda c: c["prompt"])


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate the canonical SFX set")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    cues = canonical_cues()
    hits, misses = [], []
    for cue in cues:
        hit = sfx_library.find(cue["prompt"], "sfx", cue["seconds"])
        (hits.append((cue, hit)) if hit else misses.append(cue))
    for cue, hit in hits:
        print(f"[gen] HIT  {cue['prompt']:<22} {cue['seconds']:.1f}s "
              f"(cached {hit['key']}, {hit['duration_s']:.1f}s)", flush=True)
    for cue in misses:
        extra = f"  repeat every {cue['repeat_s']:g}s" if cue["repeat_s"] else ""
        print(f"[gen] MISS {cue['prompt']:<22} {cue['seconds']:.1f}s{extra}", flush=True)
    print(f"[gen] {len(cues)} canonical prompt(s): {len(hits)} cached, "
          f"{len(misses)} to generate", flush=True)
    if args.dry_run or not misses:
        return 0

    t0 = time.time()
    results = sfx_library.ensure([{"prompt": c["prompt"], "kind": "sfx",
                                   "seconds": c["seconds"],
                                   "id": c["prompt"]} for c in misses],
                                 tag="canonical_set")
    failed = [r for r in results if r.get("error") or not r.get("path")]
    for r in results:
        flag = "FAIL" if (r.get("error") or not r.get("path")) else "OK  "
        print(f"[gen] {flag} {r.get('prompt'):<22} {r.get('error') or r.get('path')}",
              flush=True)
    out = ROOT / "cache" / "sfx_library" / "canonical_generation_report.json"
    out.write_text(json.dumps({
        "canonical_prompts": len(cues), "cached": len(hits),
        "requested": len(misses), "failed": len(failed),
        "seconds": round(time.time() - t0, 1),
        "results": [{k: r.get(k) for k in ("prompt", "key", "path", "cached", "error")}
                    for r in results]}, indent=2), encoding="utf-8")
    print(f"[gen] done in {time.time() - t0:.0f}s - {len(results) - len(failed)} ok, "
          f"{len(failed)} failed; report: {out}", flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
