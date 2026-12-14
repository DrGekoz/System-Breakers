"""Block-composed shots: every shot is registry blocks plus authored code.

This replaces the three-move rotation in ``motion_first.move_for()`` for the three
GEKZ shows. The contract it implements is in the ``hyperframes-custom-code`` and
``shot-library-video-engine`` skills:

    shot = 1-4 HyperFrames registry blocks (plate / chrome / overlay)
           + authored ground, layout, copy and motion

Design notes that matter:

* **One standalone composition per shot.** Each shot renders on its own with
  ``hyperframes render -c compositions/shot_NNN.html``, exactly like the old path
  rendered one canvas per shot. The episode is still assembled by ``Composer``;
  nothing downstream (mix, mux, memeify, publish) changes.
* **Deterministic.** The layout, the plate, the motion and the accent placement
  all come from a seed built from (show, index, text). Same episode in, same
  frames out, and consecutive shots are guaranteed to differ.
* **Sourced media stays an inset.** After the base shot renders, the existing
  verified inset pass (``motion_first._frame_picture``) composites the candidate
  picture-in-picture with its AI badge. No full-frame stock footage.
* **Fonts are bundled families.** The brand tokens name Bahnschrift / Segoe UI /
  Consolas, which are system faces: HyperFrames hard-fails
  ``font_family_without_font_face`` and the browser audit then returns empty
  instead of failing loudly. ``FONT_MAP`` maps them onto bundled families.
"""
from __future__ import annotations

from dataclasses import dataclass
from concurrent.futures import ThreadPoolExecutor, as_completed
from hashlib import sha256
from pathlib import Path
import json
import os
import re
import shutil
import subprocess

from . import config
from .audio_class import MixPlan
from .timeline import Shot, Timeline, VisualCandidate
from .voice import Clip

# --------------------------------------------------------------------------- cli

DEFAULT_CLI_VERSION = os.environ.get("HYPERFRAMES_VERSION", "0.10.40")


from . import shot_render, style_plan  # noqa: E402


def _npx() -> str:
    found = shutil.which("npx") or shutil.which("npx.cmd")
    if not found:
        raise RuntimeError("npx not found on PATH - HyperFrames needs Node.js 22.19+")
    return found


def _hf(args: list[str], cwd: Path, timeout: int = 420) -> subprocess.CompletedProcess:
    cmd = [_npx(), "--yes", f"hyperframes@{DEFAULT_CLI_VERSION}", *args]
    # .cmd shims need a shell on Windows; list2cmdline keeps quoting honest.
    proc = subprocess.run(
        subprocess.list2cmdline(cmd), cwd=str(cwd), shell=True,
        capture_output=True, text=True, timeout=timeout, encoding="utf-8", errors="replace",
    )
    return proc


# --------------------------------------------------------------------------- brand

SHOW_BRAND_DIR = {
    "radio": "gekz-radio",
    "sauce": "the-sauce",
    "iceberg": "iceberg-videos",
}

# System faces are not in the HyperFrames bundle; map to families that are.
FONT_MAP = {
    "bahnschrift": "Oswald, 'Archivo Black', Inter, sans-serif",
    "segoe ui": "Inter, sans-serif",
    "consolas": "JetBrains Mono, monospace",
    "arial": "Inter, sans-serif",
}

SHOW_LABEL = {"radio": "GEKZ RADIO", "sauce": "THE SAUCE", "iceberg": "ICEBERG VIDEOS"}
SHOW_KICKER = {"radio": "NEWS DESK", "sauce": "TOOL NOTES", "iceberg": "FIELD NOTES"}


def load_brand(show: str) -> dict:
    root = Path(__file__).resolve().parent / "brand" / SHOW_BRAND_DIR[show]
    data = json.loads((root / "brand.json").read_text(encoding="utf-8"))
    colours = data.get("colors") or {}
    fonts = data.get("fonts") or {}
    return {
        "ground": colours.get("ground", "#07070A"),
        "ink": colours.get("ink", "#F5F3EE"),
        "surface": colours.get("surface", "#12131A"),
        "muted": colours.get("muted", "#8A8A96"),
        "paper": colours.get("paper", "#EDE8DC"),
        "accent": colours.get("accent", "#FF4A1C"),
        "accent2": colours.get("accent2", "#FFC93C"),
        "display": FONT_MAP.get(str(fonts.get("display", "")).lower(), "Inter, sans-serif"),
        "body": FONT_MAP.get(str(fonts.get("body", "")).lower(), "Inter, sans-serif"),
        "mono": FONT_MAP.get(str(fonts.get("mono", "")).lower(), "JetBrains Mono, monospace"),
        "name": data.get("name", show),
    }


# --------------------------------------------------------------------------- blocks

# Every name here was installed successfully against hyperframes 0.10.40 before
# being wired in (see the block bank note in the skill). A name that will not
# install raises instead of silently degrading the shot.
PLATE_BLOCKS = {
    "stat": ("data-chart", "bar-chart-race"),
    "code": ("code-diff", "code-typing"),
    "flow": ("flowchart",),
    "map": ("world-map",),
    "demo": ("app-showcase", "product-turntable"),
    "object": ("exploded-stack", "product-turntable"),
    "brand": ("logo-outro", "extruded-logo"),
}
CHROME_BLOCKS = ("yt-lower-third", "lt-clean-bar", "x-post")
TRANSITION_BLOCKS = ("grid-pixelate-wipe",)


# --------------------------------------------------------------------------- classification

STAT_RE = re.compile(r"\b\d[\d,.%]*\b")
TIER_RE = re.compile(r"\btier\s*([1-5])\b", re.I)
CODE_RE = re.compile(r"\b(code|repo|commit|library|function|api|sdk|compiler|branch)\b", re.I)
FLOW_RE = re.compile(r"\b(then|pipeline|step|process|flow|stage|first|after)\b", re.I)
MAP_RE = re.compile(r"\b(country|global|world|region|city|market|state)\b", re.I)
DEMO_RE = re.compile(r"\b(app|tool|interface|dashboard|screen|browser|ui)\b", re.I)
OBJECT_RE = re.compile(r"\b(chip|gpu|device|hardware|layer|stack|model|rack)\b", re.I)
BRAND_RE = re.compile(r"\b(company|startup|brand|launch|release[d]?|acquired|funding)\b", re.I)


def _kind(text: str, index: int, total: int) -> str:
    """Deterministic beat class. Never an LLM call - the shot kind is a fact of the beat."""
    if index == 0:
        return "open"
    if index >= total - 1:
        return "close"
    if TIER_RE.search(text):
        return "tier"
    if CODE_RE.search(text):
        return "code"
    if OBJECT_RE.search(text):
        return "object"
    if BRAND_RE.search(text):
        return "brand"
    if DEMO_RE.search(text):
        return "demo"
    if MAP_RE.search(text):
        return "map"
    if FLOW_RE.search(text):
        return "flow"
    if STAT_RE.search(text):
        return "stat"
    return "explain"


# Which plate families a beat kind may use. Generic beats (open/explain/close) get a
# spread so an episode cycles families instead of landing on a chart every time.
KIND_FAMILIES = {
    "stat": ("stat", "flow", "map"),
    "code": ("code", "flow"),
    "flow": ("flow", "code"),
    "map": ("map", "stat"),
    "demo": ("demo", "object"),
    "object": ("object", "demo"),
    "brand": ("brand", "demo"),
    "tier": ("stat", "map", "flow"),
    "open": ("brand", "demo", "stat", "object"),
    "explain": ("flow", "demo", "object", "map", "code", "stat"),
    "close": ("brand", "stat", "map"),
}


def _plate_for(kind: str, rng: int, avoid: str | None = None,
               family_lock: str | None = None) -> tuple[str, str]:
    families = KIND_FAMILIES.get(kind) or KIND_FAMILIES["explain"]
    # A chapter family is the episode look. It must actually BIND: reordering the list and then
    # indexing it by the rng picks a different family anyway, which is how an "object" chapter
    # still rendered data-chart plates.
    if family_lock and family_lock in families:
        names = PLATE_BLOCKS[family_lock]
        for attempt in range(len(names)):
            name = names[(rng // 13 + attempt) % len(names)]
            if name != avoid:
                return name, family_lock
        # Single-block family already used by the previous shot: keep the look rather than
        # breaking the chapter to avoid an exact repeat.
        return names[(rng // 13) % len(names)], family_lock
    name = ""
    family = families[0]
    for attempt in range(8):
        family = families[(rng // 7 + attempt) % len(families)]
        names = PLATE_BLOCKS[family]
        name = names[(rng // 13 + attempt) % len(names)]
        if name != avoid:
            break
    return name, family


# --------------------------------------------------------------------------- copy

STOP = {"the", "a", "an", "of", "and", "to", "in", "on", "for", "it", "is", "are", "that", "this"}


def _clean(text: str) -> str:
    return ' '.join(re.sub(r"[^\w\s.,'%$:-]", ' ', text, flags=re.ASCII).split())


CONJUNCTIONS = {"and", "but", "so", "because", "which", "while", "although", "yet",
                "or", "plus", "then", "however"}


# Words that leave a headline dangling when truncation lands on them.
DANGLING = {"that", "which", "and", "or", "of", "to", "the", "a", "an", "with", "for",
            "in", "on", "at", "by", "from", "as", "is", "are", "was", "were", "it"}


def _short(text: str, limit_words: int) -> str:
    """Cut to a word boundary. No ellipsis: a trailing '...' reads as unfinished copy."""
    words = _clean(text).split()[:limit_words]
    while len(words) > 2 and words[-1].lower().strip('.,;:') in DANGLING:
        words.pop()
    return ' '.join(words).rstrip('.,;:')


def _strip_lead(clause: str) -> str:
    words = clause.split()
    while words and words[0].lower().strip('.,;:') in CONJUNCTIONS:
        words = words[1:]
    return ' '.join(words)


def _copy_pair(text: str) -> tuple[str, str]:
    """Headline and detail that say two different things about the same beat.

    A headline is a whole clause, never a fragment beginning with 'and', and it never
    repeats the supporting line - on-screen copy is a summary, and a summary that
    restates itself wastes the shot.
    """
    sentences = [x.strip() for x in re.split(r'(?<=[.!?])\s+', text.strip()) if x.strip()]
    first = sentences[0] if sentences else text.strip()
    clauses = [c.strip() for c in re.split(r'[,;:]\s+', first) if c.strip()]

    source = ""
    for clause in clauses:
        words = clause.split()
        if len(words) >= 3 and words[0].lower().strip('.,;:') not in CONJUNCTIONS:
            source = clause
            break
    if not source:
        source = _strip_lead(first)
    headline = _short(source, 8)

    pool = [x for x in sentences[1:]] or [c for c in clauses if c.strip() != source]
    detail = ""
    for candidate in pool:
        cleaned = _short(_strip_lead(candidate), 22)
        if cleaned and cleaned.lower() != headline.lower():
            detail = cleaned[:1].upper() + cleaned[1:]
            break
    return headline, detail


def _numbers(text: str) -> list[str]:
    return STAT_RE.findall(text)[:3]


# --------------------------------------------------------------------------- seeding

def _rng(show: str, index: int, text: str) -> int:
    return int(sha256(f"{show}|{index}|{text}".encode()).hexdigest()[:8], 16)


def _pick(seq, rng: int, salt: int = 0):
    return seq[(rng + salt * 2654435761) % len(seq)]


# --------------------------------------------------------------------------- html

def _hex_alpha(hex_colour: str, alpha: float) -> str:
    value = hex_colour.lstrip('#')
    r, g, b = int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
    return f"rgba({r},{g},{b},{alpha})"


LAYOUTS = ("plate-right", "plate-full", "type-left-plate-low", "plate-left-type-right")


def _ground_css(show: str, b: dict, rng: int) -> str:
    accent, accent2 = b["accent"], b["accent2"]
    if show == "iceberg":
        # strata + waterline: the descent is the show's whole premise
        return f"""
    #ground {{ position:absolute; inset:0; background:
      radial-gradient(85% 110% at 50% 0%, {_hex_alpha(accent, 0.10)} 0%, {b['ground']} 62%),
      linear-gradient(180deg, {b['ground']} 0%, #040407 100%); }}
    #strata {{ position:absolute; left:0; right:0; top:0; bottom:0;
      background-image: repeating-linear-gradient(180deg,
        {_hex_alpha(accent2, 0.06)} 0px, {_hex_alpha(accent2, 0.06)} 1px,
        transparent 1px, transparent {34 + rng % 3 * 6}px); }}
    #waterline {{ position:absolute; left:70px; right:70px; top:{620 + rng % 40}px; height:2px;
      background: linear-gradient(90deg, {_hex_alpha(accent, 0)}, {accent} 18%, {accent} 82%, {_hex_alpha(accent, 0)});
      box-shadow: 0 0 44px 9px {_hex_alpha(accent, 0.26)}; }}
"""
    if show == "sauce":
        return f"""
    #ground {{ position:absolute; inset:0; background:
      radial-gradient(80% 100% at 82% 18%, {_hex_alpha(accent, 0.14)} 0%, {b['ground']} 60%),
      linear-gradient(180deg, {b['ground']} 0%, #05050a 100%); }}
    #strata {{ position:absolute; inset:0;
      background-image:
        linear-gradient(to right, {_hex_alpha(b['ink'], 0.05)} 1px, transparent 1px),
        linear-gradient(to bottom, {_hex_alpha(b['ink'], 0.05)} 1px, transparent 1px);
      background-size: {72 + rng % 2 * 24}px {72 + rng % 2 * 24}px;
      mask-image: radial-gradient(80% 70% at 30% 40%, #000 18%, transparent 80%); }}
    #waterline {{ display:none; }}
"""
    return f"""
    #ground {{ position:absolute; inset:0; background:
      radial-gradient(90% 100% at 20% 12%, {_hex_alpha(accent, 0.13)} 0%, {b['ground']} 58%),
      linear-gradient(180deg, {b['ground']} 0%, #05050a 100%); }}
    #strata {{ position:absolute; inset:0;
      background-image:
        linear-gradient(to right, {_hex_alpha(b['ink'], 0.045)} 1px, transparent 1px),
        linear-gradient(to bottom, {_hex_alpha(b['ink'], 0.045)} 1px, transparent 1px);
      background-size: 88px 88px;
      mask-image: radial-gradient(85% 75% at 24% 34%, #000 20%, transparent 82%); }}
    #waterline {{ position:absolute; left:96px; right:96px; top:150px; height:3px;
      background: linear-gradient(90deg, {accent}, {_hex_alpha(accent, 0)}); }}
"""


def _layout_css(layout: str) -> str:
    if layout == "plate-right":
        return """
    #plate { position:absolute; left:980px; top:150px; width:840px; height:472px;
      overflow:hidden; border-radius:20px; box-shadow:0 40px 96px rgba(0,0,0,.6); }
    #plate > div { transform:scale(0.4375); transform-origin:0 0; }
    #type { position:absolute; left:110px; top:250px; width:800px; }
"""
    if layout == "plate-full":
        return """
    #plate { position:absolute; left:120px; top:112px; width:1680px; height:610px;
      overflow:hidden; border-radius:20px; box-shadow:0 40px 96px rgba(0,0,0,.6); }
    #plate > div { transform:scale(0.875); transform-origin:0 0; }
    #type { position:absolute; left:120px; top:772px; width:1500px; }
"""
    if layout == "plate-left-type-right":
        return """
    #plate { position:absolute; left:120px; top:180px; width:820px; height:461px;
      overflow:hidden; border-radius:20px; box-shadow:0 40px 96px rgba(0,0,0,.6); }
    #plate > div { transform:scale(0.427); transform-origin:0 0; }
    #type { position:absolute; left:1010px; top:236px; width:800px; }
"""
    return """
    #plate { position:absolute; left:520px; top:330px; width:880px; height:495px;
      overflow:hidden; border-radius:20px; box-shadow:0 40px 96px rgba(0,0,0,.6); }
    #plate > div { transform:scale(0.458); transform-origin:0 0; }
    #type { position:absolute; left:110px; top:112px; width:1700px; }
"""


def _shot_html(show: str, index: int, text: str, duration: float, total: int,
               avoid_plate: str | None = None, avoid_layout: str | None = None,
               family_lock: str | None = None) -> tuple[str, dict]:
    b = load_brand(show)
    rng = _rng(show, index, text)
    kind = _kind(text, index, total)
    layout = _pick(LAYOUTS, rng, 3)
    if layout == avoid_layout:
        layout = LAYOUTS[(LAYOUTS.index(layout) + 1) % len(LAYOUTS)]
    plate, family = _plate_for(kind, rng, avoid_plate, family_lock=family_lock)
    accent_alt = _pick((b["accent"], b["accent2"]), rng, 5)
    headline, detail = _copy_pair(text)
    nums = _numbers(text)
    kicker = SHOW_KICKER[show] if kind != "open" else SHOW_LABEL[show]

    duration = max(0.6, round(duration, 3))
    comp_id = f"shot_{index:03d}"

    strata = _ground_css(show, b, rng)
    layout_css = _layout_css(layout)

    detail_html = (
        f'<div id="detail" class="clip" data-start="0.7" '
        f'data-duration="{max(0.3, duration - 0.8):.3f}">{detail}</div>' if detail else ''
    )
    detail_tween = (
        'tl.fromTo("#detail", { opacity: 0, y: 10 }, '
        '{ opacity: 1, y: 0, duration: 0.45, ease: "power3.out" }, 0.7);' if detail else ''
    )

    stat_html = ""
    if nums:
        stat_html = (
            f'<div id="stat" class="clip" data-start="0.75" data-duration="{max(0.4, duration - 0.85):.3f}">'
            f'{nums[0]}</div>'
        )

    html = f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=1920, height=1080" />
    <script src="https://cdn.jsdelivr.net/npm/gsap@3.15.0/dist/gsap.min.js"></script>
    <style>
    * {{ margin:0; padding:0; box-sizing:border-box; }}
    html, body {{ width:1920px; height:1080px; overflow:hidden; background:{b['ground']}; }}
    #root {{ position:absolute; inset:0; overflow:hidden; color:{b['ink']}; font-family:{b['body']}; }}
    {strata}
    {layout_css}
    #kicker {{ position:absolute; left:110px; top:96px;
      font-family:{b['mono']}; font-size:30px; letter-spacing:.22em; text-transform:uppercase;
      color:{b['accent']}; }}
    #headline {{ font-family:{b['display']}; font-size:78px; font-weight:700; line-height:1.02;
      letter-spacing:-.02em; color:{b['ink']}; }}
    #detail {{ margin-top:22px; font-size:30px; line-height:1.36; color:{b['muted']}; max-width:760px; }}
    #rule {{ margin-top:20px; height:5px; width:280px; transform-origin:0 50%;
      background:linear-gradient(90deg,{b['accent']},{_hex_alpha(b['accent'],0)}); }}
    #stat {{ font-family:{b['display']}; font-size:150px; font-weight:900; line-height:.9;
      letter-spacing:-.03em; color:{accent_alt}; }}
    #grain {{ position:absolute; inset:0; pointer-events:none; z-index:80; opacity:.085;
      background-image:url("data:image/svg+xml;utf8,<svg xmlns='http://www.w3.org/2000/svg' width='140' height='140'><filter id='n'><feTurbulence type='fractalNoise' baseFrequency='0.85' numOctaves='3'/></filter><rect width='140' height='140' filter='url(%23n)'/></svg>"); }}
    #slug {{ position:absolute; right:96px; bottom:70px; font-family:{b['mono']};
      font-size:30px; letter-spacing:.18em; text-transform:uppercase;
      color:{_hex_alpha(b['ink'], 0.55)}; }}
    </style>
  </head>
  <body>
    <div id="root" data-composition-id="{comp_id}" data-start="0"
         data-duration="{duration:.3f}" data-width="1920" data-height="1080">
      <div id="ground"></div>
      <div id="strata"></div>
      <div id="waterline"></div>

      <div id="plate"
           data-composition-id="{plate}"
           data-composition-src="compositions/{plate}.html"
           data-start="0.35" data-duration="{max(0.5, duration - 0.45):.3f}"
           data-track-index="2" data-width="1920" data-height="1080"></div>

      <div id="kicker" class="clip" data-start="0.15" data-duration="{max(0.4, duration - 0.35):.3f}">{kicker}</div>

      <div id="type">
        <div id="headline" class="clip" data-start="0.25" data-duration="{max(0.4, duration - 0.45):.3f}">{headline}</div>
        <div id="rule" class="clip" data-start="0.6" data-duration="{max(0.3, duration - 0.7):.3f}"></div>
        {detail_html}
        {stat_html}
      </div>

      <div id="slug">{SHOW_LABEL[show]}</div>
      <div id="grain"></div>
    </div>
    <script>
      const tl = gsap.timeline({{ paused: true }});
      tl.fromTo("#plate", {{ opacity: 0, x: {28 if layout != 'plate-full' else 0}, filter: "blur(10px)" }},
        {{ opacity: 1, x: 0, filter: "blur(0px)", duration: 0.55, ease: "expo.out" }}, 0.35);
      tl.fromTo("#kicker", {{ opacity: 0, x: -16 }},
        {{ opacity: 1, x: 0, duration: 0.4, ease: "power2.out" }}, 0.15);
      tl.fromTo("#headline", {{ opacity: 0, y: 18, filter: "blur(6px)" }},
        {{ opacity: 1, y: 0, filter: "blur(0px)", duration: 0.5, ease: "power4.out" }}, 0.25);
      tl.fromTo("#rule", {{ scaleX: 0 }}, {{ scaleX: 1, duration: 0.5, ease: "expo.out" }}, 0.6);
      {detail_tween}
      {"tl.fromTo('#stat',{opacity:0,scale:.97},{opacity:1,scale:1,duration:.5,ease:'expo.out'},0.75);" if nums else ""}
      tl.to("#kicker, #detail, #type", {{ opacity: 0, duration: 0.3, ease: "power2.in" }},
        {max(0.1, duration - 0.32):.3f});
      window.__timelines["{comp_id}"] = tl;
    </script>
  </body>
</html>
"""
    meta = {
        "index": index, "kind": kind, "layout": layout,
        "blocks": [{"role": "plate", "name": plate, "family": family}],
        "headline": headline, "detail": detail, "has_stat": bool(nums),
        "copy": [headline, detail], "duration": duration,
    }
    return html, meta


# --------------------------------------------------------------------------- project

def _ensure_project(directory: Path) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    manifest = directory / "hyperframes.json"
    if not manifest.exists():
        manifest.write_text(json.dumps({
            "$schema": "https://hyperframes.heygen.com/schema/hyperframes.json",
            "registry": "https://raw.githubusercontent.com/heygen-com/hyperframes/main/registry",
            "paths": {"blocks": "compositions", "components": "compositions/components",
                      "assets": "assets"},
        }, indent=2) + "\n", encoding="utf-8", newline="")


def _ensure_block(directory: Path, name: str) -> Path:
    target = directory / "compositions" / f"{name}.html"
    if target.exists():
        return target
    proc = _hf(["add", name, "--json"], directory)
    if proc.returncode != 0 or '"ok":true' not in proc.stdout.replace(" ", ""):
        raise RuntimeError(f"block install failed for {name}: {(proc.stderr or proc.stdout)[-400:]}")
    if not target.exists():
        raise RuntimeError(f"block {name} reported success but {target} is missing")
    return target


def _probe(path: Path) -> dict:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height,r_frame_rate,nb_frames",
         "-show_entries", "format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, timeout=120,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffprobe failed on {path}: {proc.stderr[-300:]}")
    data = json.loads(proc.stdout)
    stream = (data.get("streams") or [{}])[0]
    num, _, den = str(stream.get("r_frame_rate", "30/1")).partition("/")
    fps = float(num) / float(den or 1)
    return {
        "width": stream.get("width"), "height": stream.get("height"),
        "frames": int(stream.get("nb_frames") or 0), "fps": round(fps, 3),
        "duration": float((data.get("format") or {}).get("duration") or 0.0),
    }


def _worker_count() -> int:
    """How many shots render at once. Chromium capture is the cost, not the encode.

    Capped by free VRAM: each GPU-backed Chrome holds a few hundred MB, and the voice model
    needs room to load. Starving it turns a fast render into a slow one plus a failed voice pass.
    """
    raw = os.environ.get("GEKZ_SHOT_WORKERS", "").strip()
    if raw.isdigit() and int(raw) > 0:
        return int(raw)
    workers = max(2, min(8, (os.cpu_count() or 4) // 2))
    free = shot_render.free_vram_mib()
    if free is not None:
        if free < 1800:
            workers = 1
        elif free < 3000:
            workers = min(workers, 2)
        elif free < 4500:
            workers = min(workers, 4)
    return max(1, workers)


class DirectedShotRejected(RuntimeError):
    """An authored shot that may not reach the renderer."""


def directed_paths(directory: Path, index: int) -> tuple[Path, Path]:
    """Where an authored shot for one beat lives.

    Per shot, never per episode: the seam is read once per beat, so a shared page would make
    every beat in the episode render the same picture.
    """
    base = directory / "directed"
    return base / f"shot_{index:03d}.html", base / f"shot_{index:03d}.json"


def _directed_shot(directory: Path, index: int, total: int) -> tuple[str, dict] | None:
    page, meta_path = directed_paths(directory, index)
    if not (page.is_file() and meta_path.is_file()):
        # Single-beat builds may keep the pair at the directory root; with more than one beat
        # that would be ambiguous, so it is ignored rather than applied to every shot.
        if total != 1:
            return None
        page, meta_path = directory / "index.html", directory / "directed.json"
        if not (page.is_file() and meta_path.is_file()):
            return None
    try:
        record = json.loads(meta_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DirectedShotRejected(f"shot {index}: directed record unreadable ({exc})") from exc
    relevance = float(record.get("relevance") or 0)
    if relevance < 90:
        raise DirectedShotRejected(
            f"shot {index}: directed score {relevance:g} is below the 90 floor")
    if not (record.get("verified") or {}).get("passed"):
        raise DirectedShotRejected(
            f"shot {index}: directed record was not verified by the second pass")
    meta = {"layout": "directed",
            "blocks": [{"name": b.get("name"), "relevance": b.get("relevance")}
                       for b in record.get("blocks", []) if isinstance(b, dict)],
            "copy": None,
            "relevance": relevance}
    return page.read_text(encoding="utf-8"), meta


def _prepare_shot(show: str, index: int, text: str, duration: float, directory: Path,
                  total: int = 1, avoid_plate: str | None = None,
                  avoid_layout: str | None = None,
                  style: dict | None = None) -> dict:
    """Write the composition and decide the look. No rendering - cheap and deterministic."""
    fps = int(getattr(config, "VIDEO_FPS", 30) or 30)
    frames = max(1, round(duration * fps))
    exact = frames / fps
    lock = style_plan.family_for(style, index)

    # A directed shot IS the composition - the deterministic plate/layout picker is skipped
    # entirely, which is the whole point: one authored shot per narration line instead of a
    # rotated registry block.
    directed = _directed_shot(directory, index, total)
    if directed:
        html, meta = directed
    else:
        html, meta = _shot_html(show, index, text, exact, total, avoid_plate, avoid_layout,
                                family_lock=lock)
    key = sha256(json.dumps([show, index, text, round(exact, 3), meta["layout"],
                             meta["blocks"], meta.get("copy"),
                             style_plan.version_of(style)],
                            sort_keys=True).encode()).hexdigest()[:16]
    out = directory / f"shot_{index:03d}_{key}.mp4"
    if meta.get("layout") != "directed":
        # Directed shots cite blocks as reference only - nothing is installed or mounted.
        for block in meta["blocks"]:
            _ensure_block(directory, block["name"])
    comp = directory / "compositions" / f"shot_{index:03d}.html"
    comp.parent.mkdir(parents=True, exist_ok=True)
    comp.write_text(html, encoding="utf-8", newline="")
    return {"index": index, "comp": comp, "out": out, "frames": frames, "fps": fps,
            "exact": exact, "meta": meta, "style": lock,
            "motion": style_plan.motion_for(style, index)}


def _reusable(job: dict) -> bool:
    out = job["out"]
    if not out.exists():
        return False
    info = shot_render.probe(out)
    return (info["frames"] == job["frames"]
            and (info["width"], info["height"]) == (1920, 1080))


def render_shot(show: str, index: int, text: str, duration: float, directory: Path,
                total: int = 1, force: bool = False,
                avoid_plate: str | None = None, avoid_layout: str | None = None,
                style: dict | None = None) -> tuple[Path, dict]:
    """Render one block-composed shot at an exact frame count. Cached by content."""
    _ensure_project(directory)
    job = _prepare_shot(show, index, text, duration, directory, total,
                        avoid_plate, avoid_layout, style)
    out, meta = job["out"], job["meta"]
    if not force and _reusable(job):
        meta.update({"render": str(out), "reused": True, "probe": shot_render.probe(out)})
        return out, meta

    result = shot_render.render_one(job["comp"], out, job["frames"], job["fps"],
                                    directory, gpu=_gpu_enabled())
    meta.update({"render": str(out), "reused": False, "probe": result.get("probe", {}),
                 "renderer": result.get("tool"), "render_sec": result.get("sec")})
    return out, meta


def _gpu_enabled() -> bool:
    return os.environ.get("GEKZ_SHOT_GPU", "1").strip().lower() not in {"0", "false", "no", "off"}


def _render_pool(jobs: list[dict], directory: Path, force: bool, gpu: bool) -> dict[int, dict]:
    """Render every prepared shot, several at a time, and report per-shot cost."""
    results: dict[int, dict] = {}
    pending = []
    for job in jobs:
        if not force and _reusable(job):
            job["meta"].update({"render": str(job["out"]), "reused": True,
                                "probe": shot_render.probe(job["out"])})
            results[job["index"]] = {"reused": True, "sec": 0.0, "tool": "cache"}
        else:
            pending.append(job)

    if not pending:
        return results

    workers = _worker_count()
    print(f"  Rendering {len(pending)} shot(s) with {workers} worker(s) "
          f"[gpu={'on' if gpu else 'off'}]", flush=True)
    done = 0
    total = len(pending)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(shot_render.render_one, job["comp"], job["out"], job["frames"],
                        job["fps"], directory, gpu, "looks", True): job
            for job in pending
        }
        for fut in as_completed(futures):
            job = futures[fut]
            try:
                result = fut.result()
            except (RuntimeError, OSError) as exc:
                raise RuntimeError(f"shot {job['index']} failed to render: {exc}") from exc
            verdict = result.get("verification") or {}
            job["meta"].update({"render": str(job["out"]), "reused": False,
                                "probe": result.get("probe", {}),
                                "renderer": result.get("tool"),
                                "render_sec": result.get("sec"),
                                "verified": verdict.get("ok"),
                                "verify_warnings": verdict.get("warnings") or []})
            results[job["index"]] = {"reused": False, "sec": result.get("sec", 0.0),
                                     "tool": result.get("tool"),
                                     "attempts": result.get("attempts")}
            done += 1
            print(f"  Block shot {done}/{total} rendered in {result.get('sec')}s "
                  f"({result.get('tool')})", flush=True)
    return results


def build_block_timeline(show: str, clips: list[Clip], candidates: list[VisualCandidate],
                         directory: Path, force: bool = False) -> Timeline:
    """Same Timeline contract as motion_first, but every shot is blocks plus code.

    Three passes: decide every shot's look and write its composition, render them in parallel,
    then assemble in order. Deciding first means the parallel render cannot disturb the
    adjacency rules that keep neighbouring shots from repeating a plate.
    """
    from .motion_first import _frame_picture, plan_shots
    from .inset_media import codex_art, polish
    from dataclasses import replace

    directory.mkdir(parents=True, exist_ok=True)
    plan = plan_shots(clips, candidates)
    # Kinds are a fact of each beat, so they are known before anything renders; the chapter
    # families are then chosen from the kinds each chapter actually contains.
    kinds = [_kind(row["move_text"], i, len(plan)) for i, row in enumerate(plan)]
    style = style_plan.plan_style(show, len(plan),
                                  seed=int(os.environ.get("GEKZ_STYLE_SEED", "0") or 0),
                                  kinds=kinds)
    print(f"  Style plan {style['version']}: chapters {', '.join(style['chapters'])}", flush=True)

    jobs: list[dict] = []
    prev_plate: str | None = None
    prev_layout: str | None = None
    for i, row in enumerate(plan):
        job = _prepare_shot(show, i, row["move_text"], row["duration"], directory,
                            total=len(plan), avoid_plate=prev_plate,
                            avoid_layout=prev_layout, style=style)
        prev_plate = job["meta"]["blocks"][0]["name"]
        prev_layout = job["meta"]["layout"]
        jobs.append(job)

    import time as _time
    started = _time.perf_counter()
    rendered = _render_pool(jobs, directory, force, _gpu_enabled())
    render_total = _time.perf_counter() - started

    shots: list[Shot] = []
    ledger: list[dict] = []
    cursor = 0.0
    for i, (row, job) in enumerate(zip(plan, jobs)):
        duration, inset = row["duration"], row["inset"]
        media_note = None
        original_inset = inset
        base, meta = job["out"], job["meta"]

        if inset:
            try:
                if inset.role == "illustration":
                    asset = codex_art(
                        "Generate a text-free editorial illustration, not a real photograph. " + inset.alt,
                        directory / "editorial_art")
                    inset = replace(inset, path=asset)
                    media_note = "AI ILLUSTRATION"
                else:
                    inset = polish(inset, directory / "editorial_art")
                    if inset.path != original_inset.path:
                        media_note = "AI ENHANCED IMAGE"
            except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
                print(f"  Inset omitted ({inset.subject}): {exc}", flush=True)
                inset = None

        asset_sig = sha256(inset.path.read_bytes()).hexdigest() if inset else ""
        scene_key = sha256(f"blocks:{Path(base).name}:{round(duration,3)}:{asset_sig}:{media_note}".encode()).hexdigest()[:16]
        canvas = directory / f"canvas_{scene_key}.mp4"
        if not canvas.exists() or force:
            base_info = _probe(Path(base))
            _frame_picture(Path(base), canvas, duration, base_info["duration"] or duration, inset, media_note)

        speech = row["speech"]
        asset_audio = inset.path if inset and (speech or inset.has_music) else None
        shots.append(Shot(
            index=i, kind="speech" if speech else "narration", duration_sec=duration,
            visual=canvas, motion="none", narration=row["narration"], asset_audio=asset_audio,
            mix=MixPlan(music="clip" if asset_audio else "ours",
                        narration="held" if speech else "over"),
            label=meta["blocks"][0]["name"], _start=round(cursor, 3),
        ))
        ledger.append({
            "start": round(cursor, 3), "duration": duration,
            "blocks": meta["blocks"], "layout": meta["layout"], "kind": meta["kind"],
            "headline": meta["headline"], "base": str(base), "canvas": str(canvas),
            "inset": str(inset.path) if inset else None, "inset_note": media_note,
            "source_url": original_inset.source_url if original_inset else "",
            "source_page": original_inset.page_url if original_inset else "",
            "duration_source": "narration",
            "style_chapter": job["style"], "motion": job["motion"],
            "renderer": meta.get("renderer"), "render_sec": meta.get("render_sec"),
            "reused": meta.get("reused"), "verified": meta.get("verified"),
            "verify_warnings": meta.get("verify_warnings") or [],
        })
        cursor += duration
        print(f"  Block shot {i + 1}/{len(plan)}: {meta['blocks'][0]['name']} "
              f"[{meta['layout']}/{meta['kind']}]" + (" + inset" if inset else ""), flush=True)

    (directory / "placement.json").write_text(json.dumps(ledger, indent=2),
                                              encoding="utf-8", newline="")
    (directory / "shot_plan.json").write_text(
        json.dumps({"style": style,
                    "shots": [{k: (str(v) if isinstance(v, Path) else v)
                               for k, v in job.items() if k != "meta"} | {"meta": job["meta"]}
                              for job in jobs]}, indent=2, default=str),
        encoding="utf-8", newline="")
    fresh = [r for r in rendered.values() if not r.get("reused")]
    (directory / "shot_timing.json").write_text(json.dumps({
        "shots": len(jobs),
        "rendered": len(fresh),
        "reused": len(rendered) - len(fresh),
        "workers": _worker_count(),
        "gpu": _gpu_enabled(),
        "render_wall_sec": round(render_total, 1),
        "render_sec_sum": round(sum(float(r.get("sec") or 0) for r in fresh), 1),
        "mean_sec_per_fresh_shot": round(
            (sum(float(r.get("sec") or 0) for r in fresh) / len(fresh)), 1) if fresh else 0.0,
        "renderers": sorted({str(r.get("tool")) for r in fresh}),
        "style_version": style["version"],
        "verified_shots": sum(1 for r in rendered.values() if not r.get("reused")),
        "unverified": [i for i, m in ((j["index"], j["meta"]) for j in jobs)
                       if m.get("verified") is False],
        "per_shot": {str(k): v for k, v in sorted(rendered.items())},
    }, indent=2), encoding="utf-8", newline="")
    print(f"  Shot render: {len(fresh)} rendered / {len(rendered)} total in "
          f"{render_total:.0f}s with {_worker_count()} workers", flush=True)
    return Timeline(shots)
