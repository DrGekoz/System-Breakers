"""Plan (and, with --generate, create) the story background pool.

The channel rule is one background video per story, never reused inside an
episode. Episodes 19-33 carry 20 stories each, so the pool must hold at least
20 videos or the render cannot satisfy the rule.

This module owns two jobs:

1. **Planning** - write `episodes/<episode>/story_backgrounds.json` mapping each
   story index to one pool video, so `render_episode_chunked.py` renders the
   background it planned instead of re-deriving one from a sorted glob on every
   resume. Written from the episode's own story titles, matched against the pool
   by keyword, then de-duplicated within the episode.

2. **Growing the pool** (`--generate`) - the pool has no upstream source; the 18
   existing videos were hand-supplied and nothing on this box regenerates them.
   `--generate` asks the local Gemma 4 cpp server for scene briefs, renders each one as a still with
   the remote `rygel` GPT Image 2 backend (which costs the local GPU nothing),
   and turns each still into a 60 s Ken Burns background video at the pool's
   exact stream profile with FFmpeg.

The generated video MUST match the pool profile or the stream-copy concat
mis-times every segment (see `render_episode_chunked.CANON_FPS`):
1280x720, 30000/1001 fps, yuv420p, no audio.

    python plan_story_backgrounds.py --check
    python plan_story_backgrounds.py --episode episodes/episode_019
    python plan_story_backgrounds.py --generate --count 4
"""
from __future__ import annotations

import argparse
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
# local_llm lives in the parent System Breakers tree, next to the
# managed LM Studio Gemma 4 runtime it delegates to.
_SYS_BREAKERS = Path(r"F:/aaaaaVIBECODING/System Breakers")
if str(_SYS_BREAKERS) not in sys.path:
    sys.path.insert(0, str(_SYS_BREAKERS))
from drs_llm_config import configure_drs_llm
configure_drs_llm()
from local_llm import text as _local_llm_text
POOL = ROOT / "assets" / "backgrounds"
PLAN_NAME = "story_backgrounds.json"
LIVE_LLM_MODEL = "gemma-4-e4b-uncensored-hauhaucs-aggressive"

# Must match the pool exactly (probe with ffprobe). A mismatch makes the
# stream-copy concat double-book a segment's duration: the picture runs at half
# speed while the audio stays correct, and every file still probes fine.
POOL_WIDTH = 1280
POOL_HEIGHT = 720
POOL_FPS = "30000/1001"
POOL_TIMESCALE = 30000
POOL_SECONDS = 60

# The pool's existing look: dimmed, desaturated, unsettling, no people in focus,
# no text. Every generated background must read as the same channel.
STYLE_SUFFIX = (
    "cinematic horror background plate, dim and desaturated, cold blue-green "
    "color grade, heavy vignette, soft film grain, ominous and empty, no people, "
    "no faces, no text, no logos, no watermark, shallow depth of field, "
    "moody low-key lighting, unsettling atmosphere, 16:9"
)

_STOPWORDS = {
    "the", "and", "was", "for", "with", "that", "this", "his", "her", "she", "him",
    "had", "but", "not", "when", "then", "they", "them", "from", "were", "would",
    "about", "into", "there", "what", "been", "have", "just", "like", "some",
    "very", "after", "before", "one", "two", "out", "all", "who", "you", "your",
    "our", "their", "its", "did", "got", "could", "should", "still", "over",
    "back", "down", "again", "because", "every", "went", "now", "my", "me", "he",
    "she's", "i'm", "don't", "can't", "it's", "are", "was", "were", "been",
}


def pool() -> list[Path]:
    return sorted(POOL.glob("*.mp4"))


def _keywords(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{4,}", (text or "").lower()) if w not in _STOPWORDS}


def _pool_words(path: Path) -> set[str]:
    """Filename words plus any sibling .txt describing the clip."""
    words = set(path.stem.lower().replace(" or something", "").split())
    for sidecar in (path.with_suffix(".txt"), path.with_suffix(".json")):
        if sidecar.exists():
            try:
                words |= _keywords(sidecar.read_text(encoding="utf-8", errors="replace")[:2000])
            except Exception:  # noqa: BLE001
                pass
    return {w.strip(".,()") for w in words if w.strip(".,()")}


# --------------------------------------------------------------------------- #
# pool inventory
# --------------------------------------------------------------------------- #
def probe(path: Path) -> dict:
    out = subprocess.run(
        [FFPROBE, "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height,r_frame_rate",
         "-show_entries", "format=duration", "-of", "json", str(path)],
        capture_output=True, text=True)
    try:
        data = json.loads(out.stdout or "{}")
    except Exception:  # noqa: BLE001
        return {}
    stream = (data.get("streams") or [{}])[0]
    return {
        "width": stream.get("width"),
        "height": stream.get("height"),
        "fps": stream.get("r_frame_rate"),
        "duration": round(float((data.get("format") or {}).get("duration") or 0), 3),
    }


def check(strict: bool = True) -> dict:
    """Inventory the pool: count, profile conformance, and the max stories covered."""
    files = pool()
    rows, bad = [], []
    for f in files:
        info = probe(f)
        ok = (info.get("width") == POOL_WIDTH and info.get("height") == POOL_HEIGHT
              and info.get("fps") == POOL_FPS)
        rows.append({"file": f.name, "profile_ok": ok, **info})
        if not ok:
            bad.append(f.name)
    result = {
        "pool_dir": str(POOL),
        "count": len(files),
        "profile": f"{POOL_WIDTH}x{POOL_HEIGHT} @ {POOL_FPS}",
        "off_profile": bad,
        "max_stories_covered": len(files),
    }
    print(json.dumps(result, indent=2))
    if strict and bad:
        print(f"[WARN] {len(bad)} pool file(s) are off-profile: {bad}")
    return result


# --------------------------------------------------------------------------- #
# episode planning
# --------------------------------------------------------------------------- #
def _story_titles(ep: Path, count: int) -> list[str]:
    titles = []
    for extra in ("titles.json", "story_manifest.json"):
        p = ep / extra
        if not p.exists():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        items = data
        if isinstance(data, dict):
            for key in ("titles", "stories", "selected"):
                if isinstance(data.get(key), list):
                    items = data[key]
                    break
        if isinstance(items, list):
            for entry in items:
                titles.append(str(entry.get("title") if isinstance(entry, dict) else entry or ""))
    if len(titles) < count:
        for i in range(1, count + 1):
            t = ep / f"story_{i:02d}.json"
            if t.exists():
                try:
                    titles.append(str(json.loads(t.read_text(encoding="utf-8")).get("title") or ""))
                except Exception:  # noqa: BLE001
                    pass
    return [t for t in titles if t][:count]


def plan(ep: Path, force: bool = False) -> dict:
    """Write story_backgrounds.json for one episode."""
    target = ep / PLAN_NAME
    if target.exists() and not force:
        print(f"[BG] {target.name} exists; keeping it (use --force to re-plan)")
        return json.loads(target.read_text(encoding="utf-8"))
    files = pool()
    count = 0
    for p in ep.glob("story_*.json"):
        if re.fullmatch(r"story_\d+\.json", p.name):
            count = max(count, int(re.findall(r"\d+", p.name)[0]))
    for p in ep.glob("story_*_transcript.txt"):
        if re.fullmatch(r"story_(\d+)_transcript\.txt", p.name):
            count = max(count, int(re.fullmatch(r"story_(\d+)_transcript\.txt", p.name).group(1)))
    if not count:
        raise SystemExit(f"cannot determine story count for {ep}")
    if count > len(files):
        raise SystemExit(
            f"{ep.name} has {count} stories but the pool holds only {len(files)} videos.\n"
            f"Run `python python/plan_story_backgrounds.py --generate --count "
            f"{count - len(files)}` to grow the pool. Do NOT reuse a background "
            "inside an episode - the channel rule forbids it.")

    titles = _story_titles(ep, count)
    ranked = []
    for f in files:
        ranked.append((_pool_words(f), f))
    used: set[str] = set()
    chosen = {}
    for i in range(1, count + 1):
        words = _keywords(titles[i - 1]) if i - 1 < len(titles) else set()
        best, best_score = None, -1.0
        for pw, f in ranked:
            if f.name in used:
                continue
            score = len(words & pw)
            if score > best_score:
                best, best_score = f, score
        best = best or files[i - 1]
        used.add(best.name)
        chosen[str(i)] = best.name
    doc = {
        "episode": ep.name,
        "created": round(time.time(), 3),
        "story_count": count,
        "pool_count": len(files),
        "rule": "one background per story, no reuse inside an episode",
        "titles": {str(i + 1): t for i, t in enumerate(titles)},
        "stories": chosen,
    }
    target.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    print(f"[BG] planned {count} story backgrounds -> {target}")
    for i in range(1, count + 1):
        print(f"     story {i:02d} -> {chosen[str(i)]}")
    return doc


# --------------------------------------------------------------------------- #
# pool generation
# --------------------------------------------------------------------------- #
BRIEF_PROMPT = (
    "You are the art director for a narrated horror-story YouTube channel. The "
    "channel plays an atmospheric background video behind story text cards.\n\n"
    "Write {n} DISTINCT background scene briefs. Each must be:\n"
    "- a single empty LOCATION (no people, no characters, no faces)\n"
    "- visually specific: describe the room/place, the light source, the surfaces\n"
    "- a different KIND of space from the others (do not write three corridors)\n"
    "- ominous, quiet and unsettling rather than gory\n\n"
    "Return ONLY a JSON array of {n} strings, each 10-20 words, no other text.\n"
    'Example shape: ["an empty hospital ward at night, one flickering fluorescent tube, wet linoleum"]'
)

# Seed scenes so the first generated batch is never a repeat of the pool.
SEED_SCENES = [
    "an empty school swimming pool at night, chlorinated water still, overhead lights half out",
    "a deserted subway platform, stopped train at the far end, flickering fluorescent light",
    "an empty shopping mall atrium after closing, escalators frozen, skylight moonlight",
    "a derelict church nave, broken stained glass, dust in the light shafts",
    "a flooded basement corridor, ankle deep water, single bare bulb swinging",
    "an abandoned amusement park carousel, faded horses, fog rolling in",
    "a long hospital corridor at night, doors ajar, one flickering fluorescent tube",
    "an empty underground car park, painted arrows, one sodium light burning",
    "a shuttered laundromat at night, row of dryers, buzzing fluorescent tubes",
    "an empty rooftop water tower on a foggy night, distant city glow",
    "a deserted gas station forecourt, dead neon sign, wet tarmac reflections",
    "a boarded-up cinema auditorium, torn seats, projector beam cutting the dark",
    "an empty airport terminal at night, departures board frozen, vast windows",
    "a drained municipal swimming pool, cracked tiles, ladders rusted, moonlight",
    "a derelict night train carriage, torn curtains, swaying lamp light",
    "an empty church crypt, stone niches, single candle line",
    "a shuttered arcades interior, dead claw machines, neon reflections in the floor",
    "a frozen forest path at night, deep snow, headlamp glow through fog",
    "an empty mortuary cold room, steel tables, humming refrigeration",
    "a dark pedestrian underpass, tiled walls, single flickering strip light",
]


def _local_llm(prompt: str, timeout: int = 300) -> str:
    from drs_system_prompts import build_prompt, messages_for_llm
    configure_drs_llm()
    messages = messages_for_llm(build_prompt("story_backgrounds", prompt))
    return _local_llm_text(messages, max_tokens=1800, temperature=0.85, timeout=timeout)


def _briefs(count: int) -> list[str]:
    scenes: list[str] = []
    try:
        raw = _local_llm(BRIEF_PROMPT.format(n=count))
        match = re.search(r"\[.*\]", raw, re.S)
        if match:
            scenes = [s.strip() for s in json.loads(match.group(0)) if str(s).strip()]
    except Exception as exc:  # noqa: BLE001
        print(f"[BG] Gemma cpp briefs failed ({exc}); using the curated seed set")
    if len(scenes) < count:
        rng = random.Random(f"drs-bg-{count}")
        rest = [s for s in SEED_SCENES if s not in scenes]
        rng.shuffle(rest)
        scenes += rest[:count - len(scenes)]
    return scenes[:count]


def _rygel_still(scene: str, dest: Path) -> bool:
    """Render one still through the remote rygel Codex backend (no local GPU)."""
    script = Path.home() / ".hermes" / "scripts" / "rygel-imagegen.py"
    if not script.exists():
        print("[BG] rygel-imagegen.py not found; cannot generate stills")
        return False
    cmd = ["python", str(script), f"{scene}. {STYLE_SUFFIX}",
           "--name", dest.stem, "--opaque", "--size", "1536x1024",
           "--outdir", str(dest.parent)]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    except Exception as exc:  # noqa: BLE001
        print(f"[BG] rygel failed for {scene[:40]!r}: {exc}")
        return False
    if proc.returncode != 0:
        print(f"[BG] rygel rc={proc.returncode}: {(proc.stderr or proc.stdout)[-300:]}")
        return False
    produced = sorted(dest.parent.glob(f"{dest.stem}*.png"), key=lambda p: p.stat().st_mtime)
    if not produced:
        return False
    if produced[-1] != dest:
        shutil.copyfile(produced[-1], dest)
    return dest.exists() and dest.stat().st_size > 1000


def _ken_burns(still: Path, out: Path, seconds: int = POOL_SECONDS) -> bool:
    """Turn a still into a pool-profile background video with a slow push-in.

    The Ken Burns motion matters: a frozen frame behind moving text reads as a
    stall, and the existing pool is all slow dolly/push footage.
    """
    frames = int(seconds * 30000 / 1001)
    out.parent.mkdir(parents=True, exist_ok=True)
    vf = (
        # Zoom 1.00 -> 1.12 across the whole clip, eased, then hold.
        f"scale={POOL_WIDTH * 2}:{POOL_HEIGHT * 2}:force_original_aspect_ratio=increase,"
        f"crop={POOL_WIDTH * 2}:{POOL_HEIGHT * 2},"
        f"zoompan=z='min(zoom+0.000035,1.12)':d={frames}"
        f":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':s={POOL_WIDTH}x{POOL_HEIGHT}:fps={POOL_FPS},"
        f"format=yuv420p"
    )
    cmd = [FFMPEG, "-y", "-v", "error", "-loop", "1", "-i", str(still),
           "-vf", vf, "-frames:v", str(frames),
           "-c:v", "libx264", "-preset", "slow", "-crf", "20",
           "-r", POOL_FPS, "-video_track_timescale", str(POOL_TIMESCALE),
           "-pix_fmt", "yuv420p", "-an", str(out)]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        print(f"[BG] ffmpeg failed for {still.name}: {proc.stderr[-400:]}")
        return False
    info = probe(out)
    ok = (info.get("width") == POOL_WIDTH and info.get("height") == POOL_HEIGHT
          and info.get("fps") == POOL_FPS)
    if not ok:
        print(f"[BG] generated video is off-profile: {info}")
        return False
    return True


def _slug(scene: str, idx: int) -> str:
    words = [w for w in re.findall(r"[a-z]+", scene.lower()) if w not in _STOPWORDS][:6]
    return f"{idx:02d}_" + "_".join(words) if words else f"{idx:02d}_background"


def generate(count: int, start_index: int | None = None) -> list[Path]:
    """Grow the pool by `count` new background videos."""
    existing = {p.stem for p in pool()}
    index = start_index if start_index is not None else len(pool()) + 1
    # Gemma supplies scene briefs, then is released before any image generation.
    from drs_runtime import model_session
    with model_session("llm"):
        scenes = _briefs(count)
    stills = POOL.parent / "background_stills"
    made: list[Path] = []
    for offset, scene in enumerate(scenes):
        slug = _slug(scene, index + offset)
        if slug in existing:
            slug = f"{slug}_{int(time.time()) % 1000}"
        name = f"{slug}.mp4"
        target = POOL / name
        if target.exists():
            print(f"[BG] skip {name} (exists)")
            continue
        still = stills / f"{slug}.png"
        print(f"[BG] [{offset+1}/{len(scenes)}] {scene[:70]}")
        if not _rygel_still(scene, still):
            print(f"[BG] still generation failed, skipping: {scene[:50]}")
            continue
        if not _ken_burns(still, target):
            still.unlink(missing_ok=True)
            target.unlink(missing_ok=True)
            continue
        made.append(target)
        print(f"[BG]   -> {name} ({target.stat().st_size // 1024} KB)")
    print(f"[BG] pool now holds {len(pool())} videos (+{len(made)} new)")
    return made


def main() -> int:
    ap = argparse.ArgumentParser(description="Plan / grow the DRS story background pool")
    ap.add_argument("--episode", help="episode dir to write story_backgrounds.json for")
    ap.add_argument("--generate", action="store_true", help="generate new pool videos")
    ap.add_argument("--count", type=int, default=4, help="how many to generate")
    ap.add_argument("--check", action="store_true", help="pool inventory only")
    ap.add_argument("--force", action="store_true", help="re-plan even if a plan exists")
    a = ap.parse_args()

    if a.check:
        check()
        return 0
    if a.generate:
        generate(a.count)
        return 0
    if a.episode:
        ep = Path(a.episode)
        if not ep.exists():
            raise SystemExit(f"episode directory not found: {ep}")
        plan(ep, force=a.force)
        return 0
    check()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
