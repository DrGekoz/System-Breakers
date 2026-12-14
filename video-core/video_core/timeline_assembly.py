"""Assemble authored shots into ONE page and render once, with no iframes.

Per-shot rendering cost 4,051s for 165 shots at one worker. A single direct-page pass measured
6.3ms/frame (250.8s total) - but produced blank frames because 165 documents shared the same #root
and block ids. Namespacing every id per shot is what makes the fast path correct, so it is not
optional here: build() always namespaces, and refuses to emit a build where two shots collide.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

# (?<![\w-]) so data-composition-id=... is NOT matched: namespacing it renamed the
# very composition id the renderer registers and seeks timelines by, silently breaking every shot.
ID_ATTR = re.compile(r'(?<![\w-])id="([^"]+)"')
SCRIPT_BLOCK = re.compile(r"(<script\b[^>]*>)(.*?)(</script>)", re.IGNORECASE | re.DOTALL)


def _rewrite_script_id_literals(text: str, mapping: list[tuple[str, str]]) -> str:
    """Rewrite quoted id literals inside inline <script> blocks.

    Namespacing only the id= attributes is not enough. A shot that looks its elements up through a
    variable - ``document.getElementById(p.id)`` with a PLAN carrying ``{"id": "e0"}`` - keeps the old
    name in a string literal, so after namespacing every lookup returns null, the timeline registers
    EMPTY and the shot renders as a still. Measured on ep004: exactly 0.00 pixel delta at every cue
    while the same file, un-namespaced, rendered standalone and moved normally.
    """

    def one(match: re.Match[str]) -> str:
        head, body, tail = match.group(1), match.group(2), match.group(3)
        if "src=" in head.lower():
            return match.group(0)
        for old, replacement in mapping:
            pattern = r'(["\'])' + re.escape(old) + r'\1'
            body = re.sub(pattern, lambda m: f"{m.group(1)}{replacement}{m.group(1)}", body)
        return head + body + tail

    return SCRIPT_BLOCK.sub(one, text)


def namespace_ids(text: str, prefix: str) -> tuple[str, int]:
    """Prefix every id and every reference to it so shots can coexist in one document."""
    ids = set(ID_ATTR.findall(text))
    if not ids:
        return text, 0
    ordered = sorted(ids, key=len, reverse=True)
    for old in ordered:
        new = f"{prefix}{old}"
        # id="..." attributes only. The negative lookbehind (shared with ID_ATTR) already excludes
        # data-composition-id="...". A bare str.replace would match inside data-composition-id and
        # rename the composition id the renderer registers/seeks by (a DOM id equal to the comp id).
        text = re.sub(r'(?<![\w-])id="' + re.escape(old) + r'"', f'id="{new}"', text)
        text = re.sub(r'([\'"])#' + re.escape(old) + r'\1', lambda m: f'{m.group(1)}#{new}{m.group(1)}', text)
        text = re.sub(r'getElementById\((\s*)[\'"]' + re.escape(old) + r'[\'"](\s*)\)',
                      lambda m: f'getElementById({m.group(1)}"{new}"{m.group(2)})', text)
        # CSS '#old' selector. The negative lookahead stops a hex prefix id (e8) from corrupting a
        # 3/4/6/8-digit hex colour like #e8eef7 into #s_e8eef7.
        text = re.sub(r'#' + re.escape(old) + r'(?![\da-fA-F])', f'#{new}', text)
    text = _rewrite_script_id_literals(text, [(old, f"{prefix}{old}") for old in ordered])
    return text, len(ids)


def _shot_html(root: Path, index: int) -> str:
    """The authored composition for a shot. Directed shots are already self-contained."""
    frame = root / "block_shots" / "frames" / f"shot_{index:03d}"
    page = frame / "index.html"
    if not page.is_file():
        raise FileNotFoundError(f"shot {index} has no authored index.html at {page}")
    text = page.read_text(encoding="utf-8")
    # Legacy wrapper shots mount a block via data-composition-src; unwrap those so a directed and a
    # legacy shot can be assembled in the same pass during migration.
    ref = re.search(r'data-composition-src="compositions/([^"]+)"', text)
    if ref:
        block = frame / "compositions" / ref.group(1)
        if block.is_file():
            return block.read_text(encoding="utf-8")
    return text


def _stamp_composition_id(body: str, shot_id: str) -> str:
    """FrameVelo needs an element carrying [data-composition-id] inside the composition.

    Putting it on <body> was not enough - the renderer looks for an element within the body/fragment.
    So the content is wrapped in a stamped root div, which is unambiguous.
    """
    wrapper = (f'<div data-composition-id="{shot_id}" class="shot-root" '
               'style="position:relative;width:1920px;height:1080px;overflow:hidden">')
    if "<body" in body.lower():
        opened, count = re.subn(r"(<body\b[^>]*>)", r"\1" + wrapper, body, count=1,
                                flags=re.IGNORECASE)
        if count:
            return re.sub(r"</body>", "</div></body>", opened, count=1, flags=re.IGNORECASE)
    return wrapper + body + "</div>"


def build(root: Path, timeline: dict[str, Any], out_dir: Path | None = None) -> Path:
    root = Path(root)
    shots = timeline.get("shots", [])
    duration = float(timeline["duration_sec"])
    fps = int(timeline.get("fps", 30) or 30)
    merged = Path(out_dir) if out_dir else root / "timeline"
    if merged.exists():
        shutil.rmtree(merged, ignore_errors=True)
    (merged / "compositions").mkdir(parents=True, exist_ok=True)

    hosts, seen_ids = [], {}
    for shot in shots:
        index = int(shot["index"])
        prefix = f"s{index:03d}_"
        body, _ = namespace_ids(_shot_html(root, index), prefix)
        body = _stamp_composition_id(body, f"shot_{index:03d}")
        for found in set(ID_ATTR.findall(body)):
            if found in seen_ids:
                raise ValueError(f"id collision {found!r}: shot {index} vs {seen_ids[found]}")
            seen_ids[found] = index
        (merged / "compositions" / f"shot_{index:03d}.html").write_text(body, encoding="utf-8",
                                                                       newline="")
        hosts.append(
            f'  <div class="scene" data-composition-src="compositions/shot_{index:03d}.html"'
            f' data-start="{float(shot.get("start_sec", 0)):.3f}"'
            f' data-duration="{float(shot.get("duration_sec", 0)):.3f}"'
            f' data-track-kind="graphics" data-layout-allow-overflow></div>')

    (merged / "index.html").write_text(f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<style>
  html, body {{ margin:0; padding:0; width:1920px; height:1080px; background:#000; }}
  #root {{ position:relative; width:1920px; height:1080px; overflow:hidden; }}
  .scene {{ position:absolute; inset:0; width:1920px; height:1080px; }}
</style></head><body>
<div id="root" data-composition-id="episode" data-start="0" data-duration="{duration:.3f}"
     data-width="1920" data-height="1080" data-fps="{fps}">
{chr(10).join(hosts)}
</div></body></html>
""", encoding="utf-8", newline="")
    return merged


def render(merged: Path, out: Path, duration: float, fps: int = 30,
           cli: Path | None = None, timeout: int = 7200) -> dict[str, Any]:
    cli = cli or Path(r"F:\aaaaaVIBECODING\tools\framevelo\dist\cli.js")
    frames = int(round(duration * fps))
    env = dict(os.environ)
    env.setdefault("FRAMEVELO_CHROME", r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    env.setdefault("FRAMEVELO_CHROME_ARGS",
                   "--use-angle=d3d11 --force_high_performance_gpu "
                   "--disable-gpu-driver-bug-workarounds")
    started = time.perf_counter()
    proc = subprocess.run(["node", str(cli), "render", str(merged), "-o", str(out),
                           "--frames", str(frames), "--fps", str(fps),
                           "--capture", "dom", "--json", "-q"],
                          cwd=str(merged), capture_output=True, text=True, env=env, timeout=timeout)
    wall = time.perf_counter() - started
    report: dict[str, Any] = {"rc": proc.returncode, "wall_seconds": round(wall, 2),
                              "frames": frames, "ms_per_frame": round(wall * 1000 / max(1, frames), 2)}
    if proc.returncode:
        report["stderr"] = (proc.stderr or "")[-800:]
    else:
        try:
            payload = json.loads(proc.stdout)
            report["renderMs"] = payload.get("renderMs")
        except (json.JSONDecodeError, TypeError):
            pass
        report["output"] = str(out)
        report["size_mb"] = round(out.stat().st_size / 1e6, 1) if out.is_file() else 0
    return report
