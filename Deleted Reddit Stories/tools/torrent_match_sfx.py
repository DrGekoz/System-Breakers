"""Match the SFX concept lexicon against the resolved Ghosthack/Boom torrent.

Reads temp/gopeed/resolve_result.json (the file list, in torrent index order),
scores every file against every concept's alias set, picks the best few per
concept and writes the selectFiles index list for the Gopeed task.
"""
from __future__ import annotations

import json
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "python"))
sys.path.insert(0, str(ROOT / "tools"))

import sfx_concepts as concepts  # noqa: E402
from build_sfx_required_list import aliases as extract_aliases  # noqa: E402

RESOLVE = ROOT / "temp" / "gopeed" / "resolve_result.json"
OUT_JSON = ROOT / "temp" / "gopeed" / "selection.json"
OUT_MD = ROOT / "SFX-TORRENT-SELECTION.md"

PER_CONCEPT = 2          # two variants per concept; the pipeline picks 50/50
SEP = re.compile(r"[-_./\\|,()\[\]]+")

# words too generic to stand alone as a match (still fine inside a phrase)
GENERIC = {
    "out", "him", "her", "them", "hit", "back", "left", "down", "up", "open",
    "set", "off", "through", "against", "over", "into", "came", "went", "like",
    "under", "still", "fall", "fell", "turn", "turned", "call", "called", "get",
    "got", "give", "take", "took", "one", "two", "three", "four", "five", "six",
    "seven", "eight", "nine", "ten", "eleven", "twelve", "air", "sound", "the",
    "and", "with", "from", "that", "this", "wall", "walls", "room", "house",
}


def norm(text: str) -> str:
    return " ".join(SEP.sub(" ", (text or "").casefold()).split())


def load_files() -> list[dict]:
    data = json.loads(RESOLVE.read_text(encoding="utf-8"))["data"]
    return data["res"]["files"], data["id"]


# concepts whose story-language aliases miss the pack's own vocabulary; only
# sounds that genuinely exist in this bundle and mean the same thing
EXTRA_ALIASES = {
    "wild animal": ["creature", "beast", "monster", "dragon", "wolf", "roar",
                    "growl", "snarl", "howl", "bird", "crow", "raven", "eagle"],
    "typewriter": ["typewriter", "click digital", "keyboard"],
    "avalanche": ["rockslide", "rock slide", "debris", "collapse", "crumble"],
    "camera shutter": ["camera", "shutter", "flash", "photo"],
    "tv static": ["static", "glitch", "signal", "radio", "interference", "fuzz"],
    "scare sting": ["sting", "jump scare", "horror", "hit tension", "riser dark"],
    "ghost whisper": ["ghost", "spirit", "whisper", "haunt", "ethereal", "voice eerie",
                      "creepy", "evil", "scream distant"],
    "demonic growl": ["demon", "devil", "growl", "monster", "beast", "evil", "snarl"],
    "magic": ["magic", "spell", "cast", "arcane", "enchant"],
    "explosion": ["explosion", "blast", "boom", "detonation", "impact large"],
    "gunshot": ["gun", "gunshot", "shot", "cannon", "musket", "rifle"],
}


def aliases_for(name: str, rx: str) -> list[str]:
    out = extract_aliases(rx, name)
    for extra in EXTRA_ALIASES.get(name, []):
        if extra not in out:
            out.append(extra)
    return out


def score_file(text: str, aliases: list[str]) -> tuple[int, list[str]]:
    score = 0
    hits: list[str] = []
    for alias in aliases:
        a = norm(alias)
        if len(a) < 3:
            continue
        if " " in a:
            if a in text:
                score += 6 + 2 * len(a.split())
                hits.append(alias)
        elif a not in GENERIC:
            if re.search(r"\b" + re.escape(a) + r"[a-z]{0,4}\b", text):
                score += 3
                hits.append(alias)
    return score, hits


def main() -> int:
    files, rid = load_files()
    texts = [norm((f.get("path") or "") + " " + (f.get("name") or "")) for f in files]

    per_concept: dict[str, list[dict]] = {}
    used_index: dict[int, list[str]] = defaultdict(list)

    for name, query, category, rx in concepts.CONCEPTS:
        aliases = aliases_for(name, rx)
        scored = []
        for idx, text in enumerate(texts):
            sc, hits = score_file(text, aliases)
            if sc:
                scored.append((sc, idx, hits))
        scored.sort(key=lambda t: (-t[0], files[t[1]].get("size") or 0))

        picked: list[dict] = []
        seen_dirs: set[str] = set()
        for sc, idx, hits in scored:
            if len(picked) >= PER_CONCEPT:
                break
            f = files[idx]
            folder = (f.get("path") or "").split("/")[0]
            # keep variety: max 2 picks from the same top folder per concept
            if sum(1 for p in picked if p["folder"] == folder) >= 2:
                continue
            picked.append({
                "index": idx,
                "file": "/".join(filter(None, [f.get("path"), f.get("name")])),
                "name": f.get("name"),
                "folder": folder,
                "size_mb": round((f.get("size") or 0) / 1e6, 2),
                "score": sc,
                "hits": hits[:6],
            })
            seen_dirs.add(folder)
        if picked:
            for p in picked:
                used_index[p["index"]].append(name)
            per_concept[name] = picked

    indices = sorted(used_index)
    total_mb = sum((files[i].get("size") or 0) for i in indices) / 1e6
    missing = [n for n in concepts.NAMES if n not in per_concept]

    OUT_JSON.write_text(json.dumps({
        "rid": rid,
        "indices": indices,
        "per_concept": {k: [{kk: vv for kk, vv in p.items()} for p in v]
                        for k, v in per_concept.items()},
    }, indent=1), encoding="utf-8")

    lines = [
        "# Ghosthack x Boom Library - Sound FX & Foley Bundle — torrent selection",
        "",
        f"resolved id: {rid}",
        f"files in torrent: {len(files)}",
        f"files selected: {len(indices)} ({total_mb:.0f} MB of "
        f"{sum((f.get('size') or 0) for f in files)/1e9:.1f} GB)",
        f"concepts covered: {len(per_concept)}/{len(concepts.NAMES)}",
        "",
    ]
    for name in concepts.NAMES:
        picks = per_concept.get(name)
        if not picks:
            lines.append(f"## {name} — NO MATCH (source from Freesound)")
            continue
        lines.append(f"## {name} ({len(picks)})")
        for p in picks:
            lines.append(f"  [{p['score']:>3}] {p['name']}  ({p['folder']}, {p['size_mb']} MB)")
        lines.append("")
    if missing:
        lines.append("## MISSING CONCEPTS")
        lines.append("  " + ", ".join(missing))
    OUT_MD.write_text("\n".join(lines), encoding="utf-8")

    print(f"rid={rid} files={len(files)} selected={len(indices)} "
          f"size={total_mb:.0f}MB covered={len(per_concept)}/{len(concepts.NAMES)}")
    print(f"missing({len(missing)}): {', '.join(missing[:40])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
