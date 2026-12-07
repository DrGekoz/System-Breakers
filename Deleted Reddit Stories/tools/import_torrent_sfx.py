"""Import the selected Ghosthack/Boom torrent files into the SFX library.

Reads temp/gopeed/selection.json (concept -> chosen files), probes the selected
files in cache/sfx_library/torrent-grab-retry, and registers direct source paths.
It never copies assets into the legacy wav/ or loops/ directories.

Idempotent: a concept already imported is skipped unless --force.
"""
from __future__ import annotations

import argparse
import json

import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))

import sfx_library as lib  # noqa: E402
import sfx_concepts as concepts  # noqa: E402

BUNDLE = "Ghosthack x Boom Library - Sound FX & Foley Bundle"
GRAB_ROOT = lib.SFX_SOURCE_ROOT
SELECTION = ROOT / "temp" / "gopeed" / "selection.json"
MAP_OUT = ROOT / "cache" / "sfx_library" / "torrent-sfx-map.json"
MODEL = "ghosthack-x-boom/foley-bundle"

# concepts that behave as continuous beds rather than one-shots
AMBIENCE = {
    "rain", "wind", "fire", "forest ambience", "ocean waves", "stream water",
    "crowd murmur", "bar ambience", "school ambience", "church ambience",
    "office ambience", "factory", "farm", "supermarket", "airport", "casino",
    "train station", "camping", "pool swim", "gym", "construction",
}


def probe(path: Path) -> dict:
    out = subprocess.run(
        [lib.FFPROBE, "-v", "error", "-select_streams", "a:0",
         "-show_entries", "stream=sample_rate,channels",
         "-show_entries", "format=duration",
         "-of", "json", str(path)],
        capture_output=True, text=True)
    data = json.loads(out.stdout or "{}")
    stream = (data.get("streams") or [{}])[0]
    duration = float((data.get("format") or {}).get("duration") or 0.0)
    return {
        "sample_rate": int(stream.get("sample_rate") or 0),
        "channels": int(stream.get("channels") or 0),
        "duration_s": round(duration, 3),
    }


def peak_dbfs(path: Path) -> float | None:
    out = subprocess.run(
        [lib.FFMPEG, "-hide_banner", "-i", str(path), "-af", "volumedetect",
         "-f", "null", "-"],
        capture_output=True, text=True)
    for line in (out.stderr or "").splitlines():
        if "max_volume" in line:
            try:
                return round(float(line.split("max_volume:")[1].strip().split()[0]), 2)
            except (IndexError, ValueError):
                return None
    return None


def import_concept(name: str, picks: list[dict], index: dict, force: bool,
                   dry_run: bool = False) -> str:
    kind = "ambience" if name in AMBIENCE else "sfx"
    prompt = concepts.pipeline_prompt(name)
    seconds = lib.AMBIENCE_BUCKET if kind == "ambience" else 6.0
    key = lib.cache_key(prompt, kind, seconds)

    existing = (index.get("entries") or {}).get(key) or {}
    if existing.get("source") == "torrent" and not force:
        return f"skip (already imported, {len(existing.get('variants') or [])} takes)"

    slug = lib._slug(prompt)
    variants: list[str] = []
    sources: list[str] = []
    meta: list[dict] = []
    for n, pick in enumerate(picks, start=1):
        sources.append(pick["file"])
        src = (GRAB_ROOT / pick["file"]).resolve()
        if not src.is_relative_to(GRAB_ROOT.resolve()):
            return f"REJECTED unsafe source path: {pick['file']}"
        if not src.exists():
            return f"MISSING on disk: {pick['file']} (checked retry-only source folder)"
        if dry_run:
            variants.append(str(src.relative_to(lib.CACHE_DIR)).replace("\\", "/"))
            meta.append({"dry_run": True, "source_file": pick["name"]})
            continue
        variants.append(str(src.relative_to(lib.CACHE_DIR)).replace("\\", "/"))
        info = probe(src)
        info["peak_dbfs"] = peak_dbfs(src)
        info["source_file"] = pick["name"]
        meta.append(info)


    if dry_run:
        return f"dry-run: {kind} {len(variants)} takes (no files written)"

    all_variants = variants
    entry = {
        "key": key,
        "prompt": prompt,
        "norm": lib.normalise_prompt(prompt),
        "kind": kind,
        "bucket_s": seconds,
        "path": variants[0],
        "variants": all_variants,
        "variant_count": len(all_variants),
        "variant_policy": "50/50",
        "sample_rate": meta[0]["sample_rate"],
        "channels": meta[0]["channels"],
        "duration_s": meta[0]["duration_s"],
        "peak_dbfs": meta[0]["peak_dbfs"],
        "model": MODEL,
        "source": "torrent",
        "source_files": sources,
        "takes": meta,
        "created": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    index.setdefault("entries", {})[key] = entry
    return f"{kind}: {len(variants)} takes -> {variants[0]}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", help="single concept name")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()

    selection = json.loads(SELECTION.read_text(encoding="utf-8"))
    per_concept = selection["per_concept"]
    if args.only:
        per_concept = {args.only: per_concept[args.only]}

    index = lib.load_index()
    backup = ROOT / "cache" / "sfx_library" / (
        f"index_before_torrent_import_{time.strftime('%Y%m%d_%H%M%S')}.json")
    if not args.dry_run:
        backup.write_text(json.dumps(index, indent=1), encoding="utf-8")

    ok = skipped = failed = 0
    mapping: dict[str, dict] = {}
    for name, picks in per_concept.items():
        try:
            result = import_concept(name, picks, index, args.force, args.dry_run)
        except Exception as exc:  # noqa: BLE001
            print(f"[FAIL] {name}: {exc}")
            failed += 1
            continue
        mapping[name] = {"kind": "ambience" if name in AMBIENCE else "sfx",
                         "result": result,
                         "sources": [p["file"] for p in picks]}
        if result.startswith("skip"):
            skipped += 1
            continue
        if result.startswith("MISSING"):
            print(f"[MISS] {name}: {result}")
            failed += 1
            continue
        ok += 1
        print(f"[OK]   {name}: {result}")

    if not args.dry_run and ok:
        lib.save_index(index)
        MAP_OUT.write_text(json.dumps(mapping, indent=1), encoding="utf-8")
        print(f"\nindex saved: {lib.CACHE_DIR / 'index.json'}")
        print(f"backup: {backup.name}")
        print(f"map:    {MAP_OUT.name}")

    print(f"\nimported {ok}, skipped {skipped}, failed {failed}")
    print("NEXT: mixes normalize only derived ambience copies; retry-bundle sources remain unchanged")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
