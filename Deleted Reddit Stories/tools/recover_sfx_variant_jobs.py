"""Recover valid AudioGen job outputs left by an interrupted variant batch."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))
import sfx_library as lib  # noqa: E402


def main() -> int:
    jobs_files = sorted(lib.CACHE_DIR.glob("jobs_*.json"),
                        key=lambda p: p.stat().st_mtime, reverse=True)
    if not jobs_files:
        print("no AudioGen job manifest")
        return 0
    jobs_path = jobs_files[0]
    data = json.loads(jobs_path.read_text(encoding="utf-8"))
    jobs = data.get("jobs") or []
    index = lib.load_index()
    recovered = skipped = missing = 0

    for job in jobs:
        key = str(job.get("id") or "")
        prompt = str(job.get("prompt") or "").strip()
        kind = "ambience" if job.get("kind") == "ambience" else "sfx"
        seconds = float(job.get("duration") or (lib.AMBIENCE_BUCKET if kind == "ambience" else 6.0))
        expected = lib.LOOPS_DIR if kind == "ambience" else lib.WAV_DIR
        src = lib.WAV_DIR / f"{key}.wav"
        dest = expected / lib._asset_filename(prompt, key)

        existing = (index.get("entries") or {}).get(key) or {}
        ep = lib.CACHE_DIR / str(existing.get("path") or "")
        if ep.is_file() and ep.stat().st_size > 5000:
            skipped += 1
            continue
        if not src.is_file() or src.stat().st_size <= 5000:
            missing += 1
            continue

        expected.mkdir(parents=True, exist_ok=True)
        if dest.exists() and dest.stat().st_size > 5000:
            src.unlink(missing_ok=True)
        else:
            src.replace(dest)

        probe = lib._verify_wav(dest, seconds)
        if kind == "sfx":
            import sfx_mix
            sfx_mix.clean_one_shot(dest, lib.RAW_DIR)
            probe = lib._verify_wav(dest, seconds)

        rel = dest.relative_to(lib.CACHE_DIR).as_posix()
        index.setdefault("entries", {})[key] = {
            "key": key, "prompt": prompt, "norm": lib.normalise_prompt(prompt),
            "kind": kind, "bucket_s": seconds, "path": rel,
            "variants": [rel], "variant_count": 1,
            "sample_rate": probe.get("sample_rate"),
            "channels": probe.get("channels"),
            "duration_s": probe.get("duration_s"),
            "peak_dbfs": probe.get("peak_dbfs"),
            "model": lib.MODEL, "seed": job.get("seed"),
            "source": "audiogen-variant-fill", "used_by": ["sfx-variant-fill"],
            "created": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        recovered += 1
        print(f"[RECOVERED] {prompt} -> {rel}")

    if recovered:
        lib.save_index(index)
    print(f"recovered {recovered}, already indexed {skipped}, not yet generated {missing}")
    print(f"job manifest: {jobs_path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
