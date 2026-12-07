"""One-time, reversible migration: readable names, ambient-loop separation, catalog.

Audits every indexed primary WAV, preserves content by rename/move only, updates
cache index atomically, and builds offline HTML/JSON listening catalogs.
"""
from __future__ import annotations
import html
import json
import os
import shutil
import sys
import time
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / "python"
if str(PYTHON) not in sys.path:
    sys.path.insert(0, str(PYTHON))
import sfx_library  # noqa: E402

CACHE = sfx_library.CACHE_DIR
INDEX = sfx_library.INDEX_FILE
LOOPABLE_PROMPTS = {
    "distant thunder rolling over a valley, low and long",
    "water dripping into a puddle",
    "clock ticking quietly in silence",
    "metal pipe ticking as it cools",
    "insects buzzing around a light",
    "slow heartbeat thumping",
    "small breeze rustling leaves",
    "car engine idling and tires on gravel",
    "wind chimes clinking softly",
    "raindrops tapping on metal roof",
    "water dripping from tap",
    "quiet conversation ambience",
    "news station broadcast static and voiceover",
    "IV pump beeping steadily",
}


def _new_name(prompt: str, key: str) -> str:
    return sfx_library._asset_filename(prompt, key)


def _write_catalog(entries: dict) -> None:
    rows = []
    for key, entry in sorted(entries.items(), key=lambda pair: (
            pair[1].get("kind", ""), pair[1].get("prompt", "").casefold(), pair[0])):
        if (entry.get("disabled") or
                (entry.get("kind") == "ambience" and float(entry.get("duration_s") or 0) < 2.0)):
            continue
        rel = str(entry["path"]).replace("\\", "/")
        asset = CACHE / rel
        if not asset.is_file() or asset.stat().st_size <= 5000:
            continue
        name = Path(rel).name
        kind = entry["kind"]
        rows.append({
            "key": key,
            "kind": kind,
            "prompt": entry.get("prompt", ""),
            "duration_s": entry.get("duration_s"),
            "bucket_s": entry.get("bucket_s"),
            "path": rel,
            "filename": name,
            "used_by": entry.get("used_by", []),
        })
    (CACHE / "catalog.json").write_text(
        json.dumps({"version": 1, "count": len(rows), "entries": rows},
                   ensure_ascii=False, indent=2), encoding="utf-8")
    blocks = []
    for row in rows:
        rel_url = quote(row["path"], safe="/")
        title = html.escape(row["prompt"])
        filename = html.escape(row["filename"])
        duration = row["duration_s"]
        blocks.append(
            f'<article class="item {row["kind"]}" data-kind="{row["kind"]}" '
            f'data-search="{html.escape((row["prompt"] + " " + row["filename"]).casefold(), quote=True)}">'
            f'<div class="line"><span class="badge">{row["kind"]}</span>'
            f'<strong>{title}</strong></div><code>{filename}</code>'
            f'<small>Source {duration}s | cache bucket {row["bucket_s"]}s</small>'
            f'<audio controls preload="none" src="{rel_url}"></audio></article>')
    document = """<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>DRS sound library listening catalog</title>
<style>
:root{color-scheme:dark;font:15px system-ui;background:#11151b;color:#e7edf3}body{max-width:1000px;margin:32px auto;padding:0 16px}h1{font-size:1.6rem}p{color:#aab6c3}.controls{position:sticky;top:0;background:#11151bee;padding:12px 0;display:flex;gap:12px;z-index:2}input,select{background:#202833;color:#fff;border:1px solid #435161;border-radius:6px;padding:10px}.items{display:grid;grid-template-columns:repeat(auto-fit,minmax(330px,1fr));gap:10px}.item{background:#1b222b;border:1px solid #303b48;border-radius:9px;padding:12px}.line{display:flex;gap:8px;align-items:start}.line strong{line-height:1.35}.badge{font-size:11px;text-transform:uppercase;background:#34465b;padding:3px 6px;border-radius:5px}.ambience .badge{background:#265244}code,small{display:block;color:#9baaba;margin:7px 0;overflow-wrap:anywhere}audio{width:100%;height:36px}#count{align-self:center;color:#aab6c3}
</style><body><h1>Deleted Reddit Stories - sound library</h1>
<p>Offline listening catalog. Use each audio control to audition the original cached WAV.</p>
<div class="controls"><input id="search" placeholder="Filter by prompt or filename" style="flex:1"><select id="kind"><option value="all">All</option><option value="ambience">Ambient loops</option><option value="sfx">One-shot SFX</option></select><span id="count"></span></div>
<div id="items" class="items">__ROWS__</div><script>
const q=document.querySelector('#search'),k=document.querySelector('#kind'),cards=[...document.querySelectorAll('.item')],count=document.querySelector('#count');function filter(){let n=0;for(const c of cards){let ok=(k.value==='all'||c.dataset.kind===k.value)&&c.dataset.search.includes(q.value.toLowerCase());c.hidden=!ok;if(ok)n++}count.textContent=n+' / '+cards.length+' files'}q.oninput=filter;k.onchange=filter;filter();
</script></body></html>""".replace("__ROWS__", "\n".join(blocks))
    (CACHE / "catalog.html").write_text(document, encoding="utf-8")


def migrate() -> dict:
    index = sfx_library.load_index()
    old_entries = index.get("entries", {})
    if not old_entries:
        raise RuntimeError("SFX library index has no entries")
    old_norm = {}
    for key, entry in old_entries.items():
        norm = sfx_library.normalise_prompt(entry.get("prompt", ""))
        if entry.get("kind") == "sfx" and norm in {
                sfx_library.normalise_prompt(p) for p in LOOPABLE_PROMPTS}:
            old_norm[key] = entry

    planned = []
    new_entries = {}
    for old_key, old in old_entries.items():
        entry = dict(old)
        prompt = str(entry.get("prompt") or "").strip()
        kind = str(entry.get("kind") or "sfx")
        if kind == "sfx" and sfx_library.normalise_prompt(prompt) in {
                sfx_library.normalise_prompt(p) for p in LOOPABLE_PROMPTS}:
            kind = "ambience"
            entry["kind"] = kind
            entry["bucket_s"] = sfx_library.AMBIENCE_BUCKET
            entry["reclassified_as_ambient_loop"] = True
            entry["classification_reason"] = "continuous, repeated, or sustained background sound from the indexed prompt"
        if kind not in {"sfx", "ambience"}:
            raise RuntimeError(f"unsupported kind for {old_key}: {kind}")
        new_key = sfx_library.cache_key(
            prompt, kind, sfx_library.AMBIENCE_BUCKET if kind == "ambience"
            else float(entry.get("bucket_s") or entry.get("duration_s") or 6.0))
        if new_key in new_entries:
            raise RuntimeError(f"cache key collision during migration: {new_key}")
        old_path = CACHE / str(entry.get("path", ""))
        if not old_path.is_file():
            raise FileNotFoundError(f"index references missing file: {old_key}: {old_path}")
        directory = sfx_library.LOOPS_DIR if kind == "ambience" else sfx_library.WAV_DIR
        new_path = directory / _new_name(prompt, new_key)
        marker_path = old_path.with_suffix(".normalization.json")
        marker_target = new_path.with_suffix(".normalization.json")
        if new_path.exists() and new_path.resolve() != old_path.resolve():
            raise FileExistsError(f"target name already exists: {new_path}")
        if marker_target.exists() and marker_target.resolve() != marker_path.resolve():
            raise FileExistsError(f"normalization target already exists: {marker_target}")
        entry["key"] = new_key
        entry["path"] = new_path.relative_to(CACHE).as_posix()
        entry["norm"] = sfx_library.normalise_prompt(prompt)
        new_entries[new_key] = entry
        planned.append((old_key, old_path, new_path, marker_path, marker_target,
                        old_key != new_key or old_path.resolve() != new_path.resolve()))

    unindexed = [p for p in sfx_library.WAV_DIR.glob("*.wav")
                 if p.resolve() not in {row[1].resolve() for row in planned}]
    if unindexed:
        raise RuntimeError("unindexed WAV files found; refusing broad rename: "
                           + ", ".join(p.name for p in unindexed))

    stamp = time.strftime("%Y%m%d_%H%M%S")
    backup = CACHE / f"index_before_ambient_rename_{stamp}.json"
    shutil.copy2(INDEX, backup)
    moved = []
    try:
        for old_key, old_path, new_path, marker, marker_target, changed in planned:
            new_path.parent.mkdir(parents=True, exist_ok=True)
            if old_path.resolve() != new_path.resolve():
                old_path.replace(new_path)
                moved.append((new_path, old_path))
            if marker.is_file() and marker.resolve() != marker_target.resolve():
                marker_target.parent.mkdir(parents=True, exist_ok=True)
                marker.replace(marker_target)
                moved.append((marker_target, marker))
        new_index = {"version": max(2, int(index.get("version", 1))),
                     "model": index.get("model", sfx_library.MODEL),
                     "created": index.get("created"),
                     "updated": time.strftime("%Y-%m-%d %H:%M:%S"),
                     "migration": "readable_filenames_and_ambient_loop_reclassification_v1",
                     "entries": new_entries}
        tmp = INDEX.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(new_index, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(INDEX)
        _write_catalog(new_entries)
    except Exception:
        for src, dst in reversed(moved):
            if src.exists():
                dst.parent.mkdir(parents=True, exist_ok=True)
                src.replace(dst)
        shutil.copy2(backup, INDEX)
        raise

    result = {
        "total": len(new_entries),
        "ambient_loops": sum(e["kind"] == "ambience" for e in new_entries.values()),
        "one_shot_sfx": sum(e["kind"] == "sfx" for e in new_entries.values()),
        "reclassified": [e["prompt"] for e in new_entries.values()
                         if e.get("reclassified_as_ambient_loop")],
        "backup_index": str(backup),
        "html_catalog": str(CACHE / "catalog.html"),
        "json_catalog": str(CACHE / "catalog.json"),
    }
    (CACHE / "migration_report.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return result


if __name__ == "__main__":
    print(json.dumps(migrate(), ensure_ascii=False, indent=2))
