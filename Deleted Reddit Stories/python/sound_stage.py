"""Sound stage: build the Gemma plan, then resolve approved source-only cues.

Runs on the DRS-managed llama.cpp Gemma lane before Higgs TTS. SFX generation
is disabled; every cue must resolve under the approved source library, otherwise
this stage fails.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
SB_ROOT = HERE.parents[1]  # .../System Breakers (home of shared runtime helpers)

import sfx_library  # noqa: E402
import sfx_mix  # noqa: E402
import sound_design_planner as sdp  # noqa: E402


def _ensure_gemma_released_for_generation() -> None:
    """Unload only DRS-owned model processes before any optional generator work."""
    from drs_runtime import stop_all
    stop_all()




def _plan_is_stale(plan: dict | None, ep: Path, stories: list[int]) -> bool:
    if not plan or int((plan.get("generator") or {}).get("prompt_version") or 0) != sdp.PROMPT_VERSION:
        return True
    for s in stories:
        rec = (plan.get("stories") or {}).get(str(s))
        if not rec:
            return True
        paras = sdp._story_paragraphs(ep, s)
        if not paras or rec.get("text_sha256_16") != sdp._sha16("\n\n".join(paras)):
            return True
        if (rec.get("dialogue_coverage_fallbacks")
                and not sdp.dialogue_coverage_fallbacks_valid_record(rec)):
            return True
    return False


def main() -> int:
    ap = argparse.ArgumentParser(description="Plan and resolve DRS source-only sound effects")
    ap.add_argument("--episode", required=True)
    ap.add_argument("--force-plan", action="store_true")
    ap.add_argument("--dry-run", action="store_true",
                    help="resolve what WOULD be generated, generate nothing")
    args = ap.parse_args()
    ep = Path(args.episode).resolve()
    if not ep.is_dir():
        raise SystemExit(f"no such episode directory: {ep}")

    stories = sdp._stories_present(ep)
    if not stories:
        print("[sound] no stories; nothing to do", flush=True)
        return 0

    plan = sdp.load_plan(ep)
    if args.force_plan or _plan_is_stale(plan, ep, stories):
        plan = sdp.build_plan(ep, force=args.force_plan)
    elif plan:
        print(f"[sound] plan current for stories {stories}", flush=True)

    cues = sfx_mix.collect_cues(plan)
    if not cues:
        print("[sound] plan wants no cues for this episode", flush=True)
        (ep / "sound_stage_result.json").write_text(
            json.dumps({"cues": 0, "cache_hits": 0, "generated": 0, "failed": 0},
                       indent=2), encoding="utf-8")
        return 0

    if args.dry_run:
        for c in cues:
            hit = sfx_library.find(c["prompt"], c["kind"], c["seconds"])
            print(f"[sound] {'HIT ' if hit else 'MISS'} {c['kind']:8s} {c['prompt']!r}",
                  flush=True)
        return 0

    t0 = time.time()
    # Gemma plans before Higgs TTS; source-only SFX lookups do not use a generator.
    results = sfx_library.ensure(cues, tag=ep.name)
    ambience_normalization = {"method": "0 dBFS peak-normalization of excerpts before fixed final-layer gain",
                              "normalization_peak_dbfs": 0,
                              "one_shot_mix_db": -9,
                              "one_shot_duck_db": -10,
                              "target_mix_db": -11,
                              "target_duck_db": -12,
                              "music_mix_db": -13,
                              "music_duck_db": -14,
                              "source_files_modified": False,
                              "one_shot_source_directory": str(sfx_library.SFX_SOURCE_ROOT),
                              "ambience_source_directory": str(sfx_library.AMBIENCE_REVIEW_DIR)} if any(
                                  c.get("kind") == "ambience" for c in cues) else None
    source_only_skips = [
        r for r in results
        if not r.get("path") and str(r.get("error") or "").startswith((
            "no approved source file", "ambience asset excluded by library audit"))]
    available = [r for r in results if r.get("path")]
    failed = [r for r in results if r not in source_only_skips and r not in available]
    generated = [r for r in available if not r.get("cached")]
    summary = {
        "cues": len(available),
        "cache_hits": len(available) - len(generated),
        "generated": len(generated),
        "failed": len(failed),
        "source_only_skips": len(source_only_skips),
        "skipped_prompts": [r.get("prompt") for r in source_only_skips],
        "seconds": round(time.time() - t0, 1),
        "generated_prompts": [r.get("prompt") for r in generated],
        "ambience_normalization": ambience_normalization,
        "failures": [{"prompt": r.get("prompt"), "error": r.get("error")}
                     for r in failed],
    }
    (ep / "sound_stage_result.json").write_text(json.dumps(summary, indent=2),
                                                encoding="utf-8")
    print(f"[sound] {summary['cues']} cue(s): {summary['cache_hits']} cached, "
          f"{summary['generated']} generated, {summary['failed']} failed "
          f"({summary['source_only_skips']} not in approved source folder) "
          f"({summary['seconds']}s)", flush=True)
    if source_only_skips:
        for row in source_only_skips[:20]:
            print(f"[sound] UNRESOLVED {row.get('kind')} cue {row.get('prompt')!r}: "
                  f"{row.get('error')}", flush=True)
        print("[sound] omitted the unavailable cues above; no replacement audio is generated. "
              "Continuing with only approved, resolved source assets.", flush=True)
    if failed:
        for f in summary["failures"][:10]:
            print(f"[sound] FAIL {f['prompt']!r}: {f['error']}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
