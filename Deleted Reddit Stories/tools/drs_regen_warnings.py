"""Regenerate the per-episode warning for ep18+ from the FINAL story.

Why: build_warning() used to see only the episode's title list, so every
episode produced a near-identical generic warning. It must be grounded in the
last story's actual transcript.

Writes `warning.txt` + patches `narrative_config.json` in place (same filenames,
so the final render picks it up automatically), and deletes the rendered
warning card + its TTS so the segments stage rebuilds them.

ep17 and earlier are skipped: their renders are already published.
"""
import json, sys, os
from pathlib import Path

ROOT = Path(r"F:\aaaaaVIBECODING\System Breakers\Deleted Reddit Stories")
sys.path.insert(0, str(ROOT / "python"))
os.chdir(ROOT)

import make_episode_packaging as mp

START = int(sys.argv[1]) if len(sys.argv) > 1 else 18
END = int(sys.argv[2]) if len(sys.argv) > 2 else 33

changed, skipped, failed = [], [], []
for n in range(START, END + 1):
    ep = ROOT / "episodes" / f"episode_{n:03d}"
    if not ep.is_dir():
        skipped.append((n, "no dir"))
        continue
    stories = mp.load_stories(ep)
    if not stories:
        skipped.append((n, "no stories"))
        continue
    try:
        warning = mp.build_warning(ep, stories)
    except Exception as e:
        failed.append((n, f"{type(e).__name__}: {e}"))
        print(f"ep{n:03d} FAILED: {e}", flush=True)
        continue

    (ep / "warning.txt").write_text(warning, encoding="utf-8")
    cfg_p = ep / "narrative_config.json"
    cfg = json.loads(cfg_p.read_text(encoding="utf-8")) if cfg_p.exists() else {}
    cfg["warning"] = warning
    cfg_p.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")

    # Drop the stale rendered card and its TTS so the segments stage rebuilds.
    for pat in ("title_renders/warning_final.mp4", "warning_authoritative.wav",
                "warning_authoritative.raw.wav", "title_renders/props_warning.json",
                "warning_tts_manifest.json"):
        f = ep / pat
        if f.exists():
            try:
                f.unlink()
            except OSError:
                pass
    changed.append((n, warning))
    print(f"ep{n:03d}: {warning}", flush=True)

print("\n" + "=" * 70)
print(f"regenerated={len(changed)} skipped={len(skipped)} failed={len(failed)}")
for n, w in changed:
    print(f"  ep{n:03d}: {w[:96]}")
for n, r in skipped:
    print(f"  SKIP ep{n:03d}: {r}")
for n, r in failed:
    print(f"  FAIL ep{n:03d}: {r}")

# Prove they are actually different from each other and from the old bank.
print("\n" + "=" * 70)
texts = [w for _, w in changed]
uniq = len(set(texts))
print(f"unique warnings: {uniq}/{len(texts)}")
if texts:
    bank = set(mp.WARNING_BANK)
    reused = [t for t in texts if t in bank]
    print(f"that matched a generic bank entry: {len(reused)}")
    for t in reused:
        print("   REUSED:", t[:100])