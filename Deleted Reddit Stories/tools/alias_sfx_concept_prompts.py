"""Alias every concept entry to the exact canonical prompt used by planning."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))
import sfx_library as lib  # noqa: E402
import sfx_concepts as concepts  # noqa: E402

AMBIENCE = {
    "rain", "wind", "fire", "hail", "forest ambience", "ocean waves", "stream water",
    "crowd murmur", "school ambience", "bar ambience", "church ambience",
    "office ambience", "factory", "farm", "supermarket", "airport", "casino",
    "train station", "camping", "pool swim", "gym", "construction",
}


def main() -> int:
    index = lib.load_index()
    entries = index.setdefault("entries", {})
    backup = lib.CACHE_DIR / f"index_before_prompt_alias_{time.strftime('%Y%m%d_%H%M%S')}.json"
    backup.write_text(json.dumps(index, indent=1), encoding="utf-8")
    made = reused = missing = 0

    for name in concepts.NAMES:
        kind = "ambience" if name in AMBIENCE else "sfx"
        seconds = lib.AMBIENCE_BUCKET if kind == "ambience" else 6.0
        source_prompt = concepts.query_for(name)
        target_prompt = concepts.pipeline_prompt(name)
        source_key = lib.cache_key(source_prompt, kind, seconds)
        target_key = lib.cache_key(target_prompt, kind, seconds)
        source = entries.get(source_key)
        if source_key == target_key:
            continue

        variants: list[str] = []
        if source:
            for v in source.get("variants", []):
                if isinstance(v, str) and (lib.CACHE_DIR / v).is_file() and v not in variants:
                    variants.append(v)
            path = source.get("path")
            if path and (lib.CACHE_DIR / path).is_file() and path not in variants:
                variants.append(path)
        # AudioGen alternate takes are separate cache records until they are
        # linked into the canonical concept entry.
        alternate_key = lib.cache_key(source_prompt + " alternate take", kind, seconds)
        alternate = entries.get(alternate_key) or {}
        alt_path = alternate.get("path")
        if alt_path and (lib.CACHE_DIR / alt_path).is_file() and alt_path not in variants:
            variants.append(alt_path)
        if len(variants) < 2:
            print(f"[MISSING] {name}: {len(variants)} valid takes under {source_prompt!r}")
            missing += 1
            continue

        target = dict(source)
        target.update({"key": target_key, "prompt": target_prompt,
                       "norm": lib.normalise_prompt(target_prompt),
                       "variants": variants[:2], "variant_count": 2,
                       "variant_policy": "50/50", "alias_of": source_key})
        target.setdefault("path", variants[0])
        existing = entries.get(target_key)
        if existing and len(existing.get("variants") or []) >= 2:
            if all((lib.CACHE_DIR / v).is_file() for v in existing["variants"][:2]):
                reused += 1
                continue
        entries[target_key] = target
        made += 1

    lib.save_index(index)
    print(f"alias entries added/repaired: {made}; already valid: {reused}; missing source pair: {missing}")
    print(f"backup: {backup.name}")
    return 0 if missing == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
