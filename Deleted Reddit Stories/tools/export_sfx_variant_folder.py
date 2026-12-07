"""Export a clean, listenable two-take folder for every story SFX concept."""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))
import sfx_library as lib  # noqa: E402
import sfx_concepts as concepts  # noqa: E402

OUT = lib.CACHE_DIR / "story_effect_variants"
AMBIENCE = {
    "rain", "wind", "fire", "hail", "forest ambience", "ocean waves", "stream water",
    "crowd murmur", "school ambience", "bar ambience", "church ambience",
    "office ambience", "factory", "farm", "supermarket", "airport", "casino",
    "train station", "camping", "pool swim", "gym", "construction",
}


def main() -> int:
    index = lib.load_index()
    manifest: dict[str, dict] = {}
    missing: list[str] = []

    for name in concepts.NAMES:
        kind = "ambience" if name in AMBIENCE else "sfx"
        seconds = lib.AMBIENCE_BUCKET if kind == "ambience" else 6.0
        prompt = concepts.pipeline_prompt(name)
        key = lib.cache_key(prompt, kind, seconds)
        entry = (index.get("entries") or {}).get(key)
        if not entry:
            missing.append(name + " (no index entry)")
            continue
        variants = entry.get("variants") or []
        if len(variants) != 2:
            missing.append(f"{name} ({len(variants)} variants)")
            continue
        source_paths = [lib.CACHE_DIR / v for v in variants]
        if not all(p.is_file() and p.stat().st_size > 5000 for p in source_paths):
            missing.append(name + " (missing/invalid source)")
            continue

        # Category-labelled per-effect folders make the library easy to audition.
        category = concepts.BY_NAME[name][1]
        dest = OUT / category / lib._slug(name)
        dest.mkdir(parents=True, exist_ok=True)
        copied = []
        for take, source in enumerate(source_paths, start=1):
            target = dest / f"{lib._slug(name)}_take_{take:02d}.wav"
            if not target.exists() or target.stat().st_size != source.stat().st_size:
                shutil.copy2(source, target)
            copied.append(str(target.relative_to(lib.CACHE_DIR)).replace("\\", "/"))
        manifest[name] = {
            "prompt": prompt,
            "kind": kind,
            "variants": variants,
            "exported": copied,
            "policy": "50/50",
        }

    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"exported {len(manifest)} concepts / {len(manifest)*2} takes -> {OUT}")
    print(f"missing concepts: {len(missing)}")
    for item in missing:
        print("[MISSING]", item)
    return 0 if not missing else 1


if __name__ == "__main__":
    raise SystemExit(main())
