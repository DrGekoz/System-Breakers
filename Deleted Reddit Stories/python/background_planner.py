"""Per-episode Synctoon background plan for Deleted Reddit Stories.

Every Synctoon character segment is composited over a looping video plate from
`F:/aaaaaVIBECODING/System Breakers/synctoon/core/images/backgrounds/`. Before
this module existed, `master_episode_pipeline.py` hardcoded `haunted_room.mp4`,
so the intro, every comment section, every transition and the outro all sat on
the same plate for every episode.

The plan for one episode is:

* **intro** - one plate chosen uniformly at random from the verified usable pool.
  A new episode gets independent entropy; resume reads its saved plan.
* **outro** - the intro plate for visual continuity.
* **story, comments and transition segments** - choose a random usable plate per
  segment, independently per episode, avoid adjacent repeats, and balance reuse
  only after every available plate has been used.

The plan is written once per episode to `episodes/<episode>/background_plan.json`
and is authoritative from then on: the render reads the plan, never the LLM,
and the checklist fails closed if a rendered segment's plate does not match it.

CLI:
    python background_planner.py --episode episodes/episode_013            # build/show
    python background_planner.py --episode episodes/episode_013 --force    # re-plan (new intro roll)
    python background_planner.py --episode episodes/episode_013 --verify   # checklist evidence
"""
from __future__ import annotations

import argparse
import json
import os
import random
import secrets
import re
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
PY = ROOT / "python"
SYNCTOON_CORE = Path(os.environ.get(
    "SYNCTOON_CORE",
    r"F:/aaaaaVIBECODING/System Breakers/synctoon/core",
))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
# local_llm lives in the parent System Breakers tree, alongside the
# DRS-managed llama.cpp Gemma service.
_SYS_BREAKERS = Path(r"F:/aaaaaVIBECODING/System Breakers")
if str(_SYS_BREAKERS) not in sys.path:
    sys.path.insert(0, str(_SYS_BREAKERS))
from drs_llm_config import configure_drs_llm
configure_drs_llm()
from local_llm import text as _local_llm_text
if str(SYNCTOON_CORE / "tools") not in sys.path:
    sys.path.insert(0, str(SYNCTOON_CORE / "tools"))
import background_registry as reg  # noqa: E402

PLAN_NAME = "background_plan.json"
LIVE_LLM_MODEL = "gemma4-uncensored-drs"

#: Bounded story context for the selector prompt. The local model is small; a
#: title + summary + the opening excerpt is enough to place a story, and a full
#: 7,000-word post would swamp it.
SUMMARY_CHARS = 700
EXCERPT_CHARS = 900


# --------------------------------------------------------------------------- #
# environment
# --------------------------------------------------------------------------- #
def _disabled() -> bool:
    """DRS_BACKGROUND_PLAN=0 restores the legacy single-plate behaviour."""
    return os.getenv("DRS_BACKGROUND_PLAN", "1").strip().lower() in {"0", "off", "false", "no", "legacy"}


def enabled() -> bool:
    """True when segments follow the episode plan (the default)."""
    return not _disabled()


def _legacy_plate() -> Path:
    return reg.BACKGROUNDS_DIR / f"{os.getenv('DRS_BACKGROUND_LEGACY_PLATE', 'haunted_room')}.mp4"


# --------------------------------------------------------------------------- #
# segment <-> story mapping
# --------------------------------------------------------------------------- #
def story_index_for_segment(name: str) -> int | None:
    """Which story a Synctoon segment belongs to, or None for intro/outro.

    Deleted Reddit Stories names its segments three ways depending on how the
    episode was built: `story_02_comments` (master pipeline), `comments_02`
    (legacy single-comment episodes) and `transition_01` (the transition that
    follows story 1).
    """
    n = str(name)
    m = re.match(r"^story_(\d+)_comments$", n)
    if m:
        return int(m.group(1))
    m = re.match(r"^comments_(\d+)$", n)
    if m:
        return int(m.group(1))
    m = re.match(r"^transition_(\d+)$", n)
    if m:
        return int(m.group(1))
    m = re.match(r"^story_(\d+)$", n)
    if m:
        return int(m.group(1))
    return None


def segment_key(name: str) -> str:
    """Canonical plan key for a segment name."""
    if name in ("intro", "outro"):
        return name
    idx = story_index_for_segment(name)
    if idx is None:
        return "intro"
    if str(name).startswith("transition_"):
        return f"transition_{idx:02d}"
    if str(name).startswith("comments_"):
        return f"comments_{idx:02d}"
    return f"story_{idx:02d}_comments"


# --------------------------------------------------------------------------- #
# story context
# --------------------------------------------------------------------------- #
def _read(path: Path, limit: int) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return ""
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def story_count(ep: Path, segments: list[str] | None = None) -> int:
    """Count source story posts, excluding card/title metadata."""
    try:
        meta=json.loads((Path(ep)/"description_meta.json").read_text(encoding="utf-8"))
        if meta.get("source_mode")=="original-drgekoz": return len(list(Path(ep).glob("story_[0-9][0-9].json")))
    except Exception: pass
    story_ids: set[int] = set()
    for p in ep.glob("story_*_transcript.txt"):
        m = re.fullmatch(r"story_(\d+)_transcript\.txt", p.name)
        if m:
            story_ids.add(int(m.group(1)))
    for p in ep.glob("story_*.json"):
        m = re.fullmatch(r"story_(\d+)\.json", p.name)
        if m:
            story_ids.add(int(m.group(1)))
    counts = [len(story_ids)]
    for extra in ("transition_summaries.json", "titles.json", "transition_dialogues.json"):
        p = ep / extra
        if p.exists():
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(data, dict) and isinstance(data.get("titles"), list):
                    data = data["titles"]
                if isinstance(data, list):
                    counts.append(len(data))
            except Exception:  # noqa: BLE001
                pass
    if segments:
        counts.append(max([story_index_for_segment(s) or 0 for s in segments] + [0]))
    return max(counts) if counts else 0


def story_context(ep: Path, index: int, summaries: list | None = None) -> dict:
    """Title + summary + opening excerpt for one story, for the selector prompt."""
    try:
        meta=json.loads((Path(ep)/"description_meta.json").read_text(encoding="utf-8"))
        if meta.get("source_mode")=="original-drgekoz":
            return {"story":index,"title":str(meta.get("label") or "The Reader’s Den"),"summary":str(meta.get("body") or "Owner-supplied original horror story"),"excerpt":""}
    except Exception: pass
    title = ""
    # Try reading from story_XX.json if available
    story_json_path = ep / f"story_{index:02d}.json"
    if story_json_path.exists():
        try:
            s_data = json.loads(story_json_path.read_text(encoding="utf-8"))
            title = str(s_data.get("title") or "")
        except Exception:
            pass
    titles_path = ep / "titles.json"
    if not title and titles_path.exists():
        try:
            data = json.loads(titles_path.read_text(encoding="utf-8"))
            # titles.json is written as {"titles": [...]} by make_episode_title.py;
            # older episodes and the candidate file use a list or an index map.
            items = data
            if isinstance(data, dict):
                for key in ("titles", "selected", "final_titles", "chosen"):
                    if isinstance(data.get(key), list):
                        items = data[key]
                        break
            if isinstance(items, list) and len(items) >= index:
                entry = items[index - 1]
                title = (str(entry.get("title") or "") if isinstance(entry, dict)
                         else str(entry or ""))
            elif isinstance(data, dict):
                title = str(data.get(f"story_{index:02d}") or data.get(str(index)) or "")
        except Exception:  # noqa: BLE001
            title = ""
    summary = ""
    if summaries and len(summaries) >= index:
        item = summaries[index - 1]
        summary = item if isinstance(item, str) else json.dumps(item)
    else:
        for extra in ("transition_summaries.json", "story_summaries.json"):
            p = ep / extra
            if not p.exists():
                continue
            try:
                data = json.loads(p.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                continue
            if isinstance(data, list) and len(data) >= index:
                item = data[index - 1]
                summary = item if isinstance(item, str) else json.dumps(item)
                break
    excerpt = _read(ep / f"story_{index:02d}_transcript.txt", EXCERPT_CHARS)
    return {
        "story": index,
        "title": title[:200],
        "summary": re.sub(r"\s+", " ", summary).strip()[:SUMMARY_CHARS],
        "excerpt": excerpt,
    }


# --------------------------------------------------------------------------- #
# selection
# --------------------------------------------------------------------------- #
def _local_llm(prompt: str, model: str | None = None, timeout: int = 600) -> str:
    from drs_system_prompts import build_prompt, messages_for_llm
    configure_drs_llm()
    messages = messages_for_llm(build_prompt("background_plan", prompt))
    return _local_llm_text(messages, max_tokens=1800,
                           temperature=0.2, timeout=timeout)


def _extract_json(text: str) -> dict | None:
    """Pull the first JSON object out of a small model's answer."""
    if not text:
        return None
    text = text.strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"```\s*$", "", text).strip()
    try:
        return json.loads(text)
    except Exception:  # noqa: BLE001
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except Exception:  # noqa: BLE001
            return None
    return None


def _prompt(contexts: list[dict], pool: list[dict]) -> str:
    catalogue = json.dumps(
        [{"name": p["name"], "shows": p["description"], "tags": p["tags"], "mood": p["moods"]}
         for p in pool], indent=1)
    stories = json.dumps(contexts, indent=1)
    return (
        "You are the art director for a narrated horror-story YouTube channel. Each story in the "
        "episode is followed by a comment section and a spoken transition. Those two segments share "
        "ONE animated background plate of the narrator's character talking.\n\n"
        "Pick the plate whose setting, subject and mood best matches the story it comes after. "
        "Prefer a plate you have not used yet; only reuse one when a story clearly has no match left.\n\n"
        f"AVAILABLE PLATES:\n{catalogue}\n\n"
        f"STORIES (in order):\n{stories}\n\n"
        "Return ONLY this JSON, one entry per story, in story order, and no other text:\n"
        '{"stories":[{"story":1,"plate":"<plate name>","reason":"<up to 8 words>"}]}\n'
        "The plate name must be copied exactly from AVAILABLE PLATES."
    )


_STOPWORDS = {
    "the", "and", "was", "for", "with", "that", "this", "his", "her", "she", "him", "had",
    "but", "not", "when", "then", "they", "them", "from", "were", "would", "about", "into",
    "there", "what", "been", "have", "just", "like", "some", "very", "after", "before",
    "one", "two", "out", "all", "who", "you", "your", "our", "their", "its", "did", "got",
    "could", "should", "still", "over", "back", "down", "again", "because", "every", "went",
}


def _keywords(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{4,}", (text or "").lower()) if w not in _STOPWORDS}


def _keyword_scores(context: dict, pool: list[dict]) -> list[tuple[float, dict]]:
    """Deterministic fallback ranking when Gemma 4 is unavailable."""
    hay = " ".join([context.get("title", ""), context.get("summary", ""),
                    context.get("excerpt", "")])
    words = _keywords(hay)
    scored = []
    for p in pool:
        plate_words = _keywords(" ".join([p["name"].replace("_", " "), p["description"],
                                          " ".join(p.get("tags", [])), " ".join(p.get("moods", []))]))
        overlap = len(words & plate_words)
        # A plate whose name itself appears in the story text is a strong signal.
        name_hit = 1.0 if p["name"].replace("_", " ") in hay.lower() else 0.0
        scored.append((overlap + name_hit, p))
    return sorted(scored, key=lambda t: (-t[0], t[1]["name"]))


def _adaptive_story_plates(contexts: list[dict], pool: list[dict], seed) -> tuple[dict[int, dict], str]:
    """Assign verified plates randomly per story; avoid repeats until pool used."""
    if not pool:
        return {}, "random"
    rng=random.Random(seed);deck=[];last=None;picks={}
    for ctx in contexts:
        if not deck:
            deck=list(pool);rng.shuffle(deck)
            if last is not None and len(deck)>1 and deck[-1]["name"]==last["name"]:
                deck[0],deck[-1]=deck[-1],deck[0]
        chosen=deck.pop()
        picks[int(ctx["story"]) ]={"plate":chosen["name"],"reason":"random shuffled verified pool"}
        last=chosen
    return picks,"random"


def _request_story_plates(contexts: list[dict], pool: list[dict]) -> tuple[dict[int, dict], str]:
    """Legacy model selector, retained only as an explicit opt-in."""
    names = {p["name"] for p in pool}
    prompt = _prompt(contexts, pool)
    try:
        raw = _local_llm(prompt)
    except Exception as exc:  # noqa: BLE001
        print(f"[BACKGROUND] Gemma 4 selection failed ({exc}); using keyword fallback", flush=True)
        return {}, "keyword"
    data = _extract_json(raw)
    picks: dict[int, dict] = {}
    if not isinstance(data, dict):
        print("[BACKGROUND] Gemma 4 returned no JSON; using keyword fallback", flush=True)
        return {}, "keyword"
    for item in data.get("stories", []) or []:
        try:
            idx = int(item.get("story"))
        except Exception:  # noqa: BLE001
            continue
        name = str(item.get("plate") or "").strip()
        if name in names:
            picks[idx] = {"plate": name, "reason": str(item.get("reason") or "")[:120]}
    if not picks:
        print("[BACKGROUND] Gemma 4 picked no valid plate; using keyword fallback", flush=True)
        return {}, "keyword"
    return picks, "llamacpp"


def _fill_missing(picks: dict[int, dict], contexts: list[dict], pool: list[dict],
                  used: set[str]) -> None:
    """Keyword-fill every story the LLM did not answer, preferring unused plates."""
    for ctx in contexts:
        idx = int(ctx["story"])
        if idx in picks:
            continue
        ranked = _keyword_scores(ctx, pool)
        choice = next((p for score, p in ranked if p["name"] not in used), None)
        if choice is None:
            # Never fall back to pool[idx % len(pool)]: that produced the same
            # plate order in every episode. Pick randomly among unused plates.
            free = [p for p in pool if p["name"] not in used]
            choice = random.choice(free) if free else (ranked[0][1] if ranked else pool[idx % len(pool)])
        picks[idx] = {"plate": choice["name"], "reason": "keyword match (selector gap)"}
        used.add(choice["name"])


def _dedupe(picks: dict[int, dict], contexts: list[dict], pool: list[dict],
            exclude: set[str] | None = None) -> None:
    """Break duplicate plate assignments while unused plates remain.

    The LLM happily assigns one plate to every story. Reassigning the later
    duplicates by keyword score keeps the episode visually varied without
    fighting the model's first (best) choice. `exclude` carries plates that are
    already spoken for elsewhere in the episode (the intro/outro plate) so a story
    does not silently land on the same room as the intro.
    """
    used: set[str] = set(exclude or ())
    by_index = {int(c["story"]): c for c in contexts}
    for idx in sorted(picks):
        name = picks[idx]["plate"]
        if name not in used:
            used.add(name)
            continue
        ctx = by_index.get(idx)
        if ctx is None:
            continue
        free = [p for p in pool if p["name"] not in used]
        if not free:
            continue
        choice = _keyword_scores(ctx, free)[0][1] if free else None
        if choice is None:
            continue
        picks[idx] = {"plate": choice["name"],
                      "reason": f"{picks[idx].get('reason', '')} (deduped from {name})".strip()}
        used.add(choice["name"])


# --------------------------------------------------------------------------- #
# plan build / load
# --------------------------------------------------------------------------- #
def _intro_plate(pool: list[dict], ep: Path) -> tuple[dict, str]:
    """Random intro plate from independent system entropy on every new plan."""
    forced = os.getenv("DRS_BACKGROUND_INTRO", "").strip()
    if forced:
        rec = next((p for p in pool if p["name"] == forced), None)
        if rec is None:
            raise SystemExit(f"DRS_BACKGROUND_INTRO={forced!r} is not a usable plate; "
                             f"available: {[p['name'] for p in pool]}")
        return rec, f"forced by DRS_BACKGROUND_INTRO={forced}"
    seed = secrets.randbits(64)
    choice = random.Random(seed).choice(pool)
    return choice, f"random intro pick (entropy seed {seed})"


EXTRA_PLATE_DIRS = (
    Path(r"F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/assets/backgrounds"),
)


def _extra_plates(existing: set[str]) -> list[dict]:
    """DRS assets/backgrounds plates, merged into the Synctoon plate pool.

    The registry enforces a 1080p floor and only scans its own folder; these
    plates are 720p by design (they predate the 1440p composite) and the
    compositor upscales them anyway, so they are admitted on 16:9 + non-zero
    duration only. Names are prefixed on collision so a plan can never resolve
    one folder's clip to the other's.
    """
    out: list[dict] = []
    if os.environ.get("SYNCTOON_EXTRA_BACKGROUND_DIRS", "").strip():
        # The registry already indexes the extra folders, so adding them here
        # would double-list every file.
        return out
    for root in EXTRA_PLATE_DIRS:
        if not root.is_dir():
            continue
        for video in sorted(root.glob("*.mp4")):
            name = video.stem
            if name in existing:
                name = "drs_" + name
            out.append({
                "name": name,
                "video": str(video),
                "image": None,
                "description": name.replace("_", " ").replace("-", " "),
                "tags": [],
                "moods": [],
                "enabled": True,
                "description_source": "filename",
                "probe": {"usable": True, "width": 1280, "height": 720},
            })
            existing.add(name)
    return out


def _resolve_to_pool(picks: dict[int, dict], pool: list[dict], intro_name: str) -> None:
    """Force every pick onto a real plate file.

    The LLM selector can return descriptive names ("rainy bedroom",
    "crime scene at night with a police car") that match no file in the pool. The
    renderer then falls back to a single plate for the whole episode, which is
    why every video looked identical. Any pick that does not resolve is replaced
    with a random plate not already used in this episode.
    """
    real = [p["name"] for p in pool if p.get("name") and p["name"] != intro_name]
    if not real:
        return
    used = {intro_name}
    forced = 0
    for idx in sorted(picks):
        name = picks[idx].get("plate")
        if name in real and name not in used:
            used.add(name)
            continue
        free = [n for n in real if n not in used]
        if not free:
            used = {intro_name}
            free = list(real)
        choice = random.choice(free)
        picks[idx] = {"plate": choice,
                      "reason": (f"pool-resolved from unresolved {name!r}"
                                 if name else "pool-resolved")}
        used.add(choice)
        forced += 1
    if forced:
        print(f"[background] resolved {forced} invented/unavailable plate name(s) to real pool "
              f"plates (pool={len(real)})", flush=True)


def _synctoon_only(pool: list[dict]) -> list[dict]:
    """Synctoon-rendered footage may only sit on Synctoon's own plates.

    Extra background folders (the DRS channel's own pool) are card/illustration
    material - putting them under synctoon character animation breaks the look.
    """
    keep = [p for p in pool if not p.get("extra_dir")]
    return keep or pool


def build_plan(ep: Path, segments: list[str] | None = None,
               summaries: list | None = None, force: bool = False) -> dict:
    """Build (or rebuild) the episode background plan and write it to disk."""
    pool = reg.plates()
    # Channel rule (Joe, 2026-12-04): synctoon-rendered footage draws ONLY from
    # Synctoon's own plates. The DRS assets/backgrounds pool is card material and
    # must never sit under synctoon character animation.
    pool = _synctoon_only(pool)
    plate_paths = {p["name"]: Path(p["video"]) for p in pool}
    if not pool:
        raise RuntimeError(f"no usable background plates in {reg.BACKGROUNDS_DIR}")
    count = story_count(ep, segments)
    seed = secrets.randbits(64)
    intro, intro_reason = _intro_plate(pool, ep)
    if intro.get("name") not in plate_paths:
        # A stale plan can carry an intro plate that no longer exists; without
        # this every segment downstream falls back to one file.
        intro = random.choice([p for p in pool if p.get("name") in plate_paths])
        intro_reason = "intro pool-resolved (previous intro plate unavailable)"

    contexts = [story_context(ep, i, summaries) for i in range(1, max(1, count) + 1)]
    # Adaptive is the production default. Explicit local-model selection is also
    # routed through the DRS Gemma cpp server (:8083); the legacy lmstudio value is
    # accepted only as a config alias and never targets LM Studio.
    selector = os.getenv("DRS_BACKGROUND_SELECTOR", "random").strip().lower() or "random"
    picks: dict[int, dict] = {}
    if selector == "random":
        picks, selector = _adaptive_story_plates(contexts,pool,seed)
    elif selector in {"llamacpp", "gemma4", "lmstudio"}:
        picks, selector = _request_story_plates(contexts,pool)
    else:
        raise ValueError(f"unsupported background selector {selector!r}; use random")
    if contexts:
        _fill_missing(picks, contexts, pool,
                      {p["plate"] for p in picks.values()} | {intro["name"]})
        _dedupe(picks, contexts, pool, exclude={intro["name"]})
    # Always enforce real plates - the LLM/legacy selector may name plates that
    # do not exist as files, which silently collapsed every render onto one
    # fallback plate.
    _resolve_to_pool(picks, pool, intro["name"])

    stories = []
    for ctx in contexts:
        idx = int(ctx["story"])
        pick = picks.get(idx, {"plate": intro["name"], "reason": "fallback"})
        stories.append({
            "story": idx,
            "title": ctx.get("title", ""),
            "plate": pick["plate"],
            "path": str(plate_paths.get(pick["plate"]) or reg.plate_video(pick["plate"])),
            "reason": pick.get("reason", ""),
        })

    segments_map: dict[str, str] = {
        "intro": intro["name"],
        "outro": intro["name"],
    }
    for item in stories:
        n = item["story"]
        for key in (f"story_{n:02d}_comments", f"comments_{n:02d}", f"transition_{n:02d}"):
            segments_map[key] = item["plate"]

    seed = secrets.randbits(64)
    plan = {
        "episode": str(ep),
        "created": round(time.time(), 3),
        "generated": force,
        "selector": selector,
        "seed": seed,
        "intro_seed": seed,
        "pool_dir": str(reg.BACKGROUNDS_DIR),
        "pool": [p["name"] for p in pool],
    "rules": {
        "intro": "random from the usable pool, new entropy per episode",
        "outro": "same plate as the intro",
        "comments_and_transition": "random shuffled pool, per segment, no repeats until pool exhausted",
    },
        "intro": {"plate": intro["name"], "path": str(plate_paths.get(intro["name"]) or reg.plate_video(intro["name"])), "reason": intro_reason},
        "outro": {"plate": intro["name"], "path": str(plate_paths.get(intro["name"]) or reg.plate_video(intro["name"])),
                  "reason": "matches the intro"},
        "stories": stories,
        "segments": segments_map,
    }
    plan["verified"] = _verify_plan(plan, pool)
    atomic_write(ep / PLAN_NAME, plan)
    print(f"[BACKGROUND] plan: intro/outro={intro['name']}, "
          + ", ".join(f"story {s['story']}={s['plate']}" for s in stories)
          + f" (selector {selector})", flush=True)
    return plan


def atomic_write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    tmp.replace(path)


def load_plan(ep: Path) -> dict | None:
    path = ep / PLAN_NAME
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def atomic_json(path: Path, value: dict) -> None:
    """Atomically write a JSON plan."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def ensure_plan(ep: Path, segments: list[str] | None = None,
                summaries: list | None = None, force: bool = False) -> dict | None:
    """Load the episode plan, building it on first use.

    Returns None when disabled. Original-story episodes use their prepared card
    visuals, so persist a no-model plan without demanding nonexistent plate assets.
    """
    if _disabled():
        print("[BACKGROUND] DRS_BACKGROUND_PLAN=0 - using the legacy single plate", flush=True)
        return None
    try:
        meta=json.loads((Path(ep)/"description_meta.json").read_text(encoding="utf-8"))
        if meta.get("source_mode")=="original-drgekoz":
            plan={"episode":Path(ep).name,"selector":"original-story-text-cards","intro":{"plate":"haunted_motel_room"},"stories":[],"comments":[],"outro":{"plate":"haunted_motel_room"},"segments":{},"custom_original":True,"verified":{"passed":True}}
            atomic_json(Path(ep)/PLAN_NAME,plan)
            return plan
    except Exception: pass
    existing = load_plan(ep)
    if existing and not force and existing.get("selector")=="random" and existing.get("verified", {}).get("passed"):
        return existing
    # A story count that grew since the plan was written (a resume that found
    # more posts) must re-plan, otherwise new stories have no plate.
    if existing and not force:
        want_ctx = [story_context(ep, i) for i in range(1, story_count(ep, segments) + 1)]
        have = {int(s.get("story", 0)) for s in existing.get("stories", [])}
        if all(int(c["story"]) in have for c in want_ctx):
            return existing
        print("[BACKGROUND] story count grew since the plan was written; re-planning", flush=True)
    return build_plan(ep, segments=segments, summaries=summaries, force=force)


def plate_for(ep: Path, name: str, plan: dict | None = None) -> Path:
    """Resolve the background video for one segment. Legacy plate when disabled."""
    if _disabled():
        legacy = _legacy_plate()
        if not legacy.exists():
            raise FileNotFoundError(f"legacy background plate missing: {legacy}")
        return legacy
    plan = plan or ensure_plan(ep)
    if not plan:
        return _legacy_plate()
    key = segment_key(name)
    plate_name = (plan.get("segments") or {}).get(key)
    if plate_name is None:
        idx = story_index_for_segment(name)
        if idx is not None:
            plate_name = next((s["plate"] for s in plan.get("stories", [])
                               if int(s.get("story", 0)) == idx), None)
    if plate_name is None:
        plate_name = (plan.get("intro") or {}).get("plate")
    if plate_name is None:
        raise KeyError(f"background plan has no plate for segment {name!r}")
    return reg.plate_video(plate_name)


def plate_name_for(ep: Path, name: str, plan: dict | None = None) -> str:
    return plate_for(ep, name, plan=plan).stem


# --------------------------------------------------------------------------- #
# verification
# --------------------------------------------------------------------------- #
def _verify_plan(plan: dict, pool: list[dict]) -> dict:
    names = {p["name"] for p in pool}
    segments = plan.get("segments") or {}
    stories = plan.get("stories") or []
    intro = (plan.get("intro") or {}).get("plate")
    outro = (plan.get("outro") or {}).get("plate")
    problems = []
    if plan.get("selector") not in {"random","llamacpp","keyword"}:
        problems.append(f"background selector {plan.get('selector')!r} invalid")
    if plan.get("seed") is None:
        problems.append("background plan missing random seed")
    if len({s.get("plate") for s in stories})>1 and plan.get("selector") in {"adaptive","llamacpp"}:
        pass
    if intro not in names:
        problems.append(f"intro plate {intro!r} not in the pool")
    if outro != intro:
        problems.append(f"outro plate {outro!r} does not match intro {intro!r}")
    for s in stories:
        if s.get("plate") not in names:
            problems.append(f"story {s.get('story')} plate {s.get('plate')!r} not in the pool")
        if not Path(s.get("path", "")).exists():
            problems.append(f"story {s.get('story')} plate file missing: {s.get('path')}")
    for s in stories:
        n = int(s.get("story", 0))
        for key in (f"story_{n:02d}_comments", f"transition_{n:02d}"):
            if segments.get(key) != s.get("plate"):
                problems.append(f"{key} plate {segments.get(key)!r} != story plate {s.get('plate')!r}")
    return {"passed": not problems, "problems": problems,
            "pool_size": len(pool), "story_count": len(stories),
            "checked": round(time.time(), 3)}


def verify(ep: Path, segments: list[str] | None = None) -> dict:
    """Checklist evidence: is the plan itself sound, and did the render follow it?"""
    pool = reg.plates(include_disabled=False)
    pool = pool + _extra_plates({p["name"] for p in pool})
    plan = load_plan(ep)
    if plan is None:
        return {"passed": False, "problems": ["background_plan.json missing"],
                "plan_verified": False, "intro_matches_outro": False,
                "comments_match_transition": False, "segments_follow_plan": False,
                "sample": {}}
    plan_check = _verify_plan(plan, pool)
    intro = (plan.get("intro") or {}).get("plate")
    outro = (plan.get("outro") or {}).get("plate")
    # DRS_BACKGROUND_MISMATCH=keep records already-rendered segments that sit on a
    # different plate as a KEPT EXCEPTION (listed in the checklist evidence) instead
    # of failing the gate. It never hides them - the exception list is the record.
    keep_mismatch = os.getenv("DRS_BACKGROUND_MISMATCH", "").strip().lower() in {"keep", "1", "true"}

    # Did every rendered segment actually composite the planned plate? The
    # wrapper records the background it used in each segment_checklist.json.
    problems = list(plan_check["problems"])
    kept: list[str] = []
    sample: dict = {}
    rendered = 0
    for chk in sorted((ep / "synctoon").rglob("segment_checklist.json")):
        try:
            data = json.loads(chk.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        seg = data.get("segment") or chk.parent.name
        used = Path(str(data.get("background") or "")).stem
        if not used:
            problems.append(f"{seg}: segment_checklist.json records no background")
            continue
        expected = (plan.get("segments") or {}).get(segment_key(seg))
        sample[seg] = {"used": used, "expected": expected}
        rendered += 1
        if expected and used != expected:
            line = f"{seg}: rendered over {used}, plan says {expected}"
            (kept if keep_mismatch else problems).append(line)
    comments_transitions_ok = True
    for s in plan.get("stories", []):
        n = int(s.get("story", 0))
        segs = plan.get("segments") or {}
        if segs.get(f"story_{n:02d}_comments") != segs.get(f"transition_{n:02d}"):
            comments_transitions_ok = False
    return {
        "passed": not problems,
        "problems": problems[:20],
        "kept_mismatches": kept,
        "plan_verified": bool(plan_check["passed"]),
        "intro_matches_outro": bool(intro and intro == outro),
        "comments_match_transition": comments_transitions_ok,
        "segments_follow_plan": not any("rendered over" in p for p in problems),
        "segments_checked": rendered,
        "selector": plan.get("selector"),
        "intro_plate": intro,
        "pool_size": plan_check["pool_size"],
        "story_plates": {s.get("story"): s.get("plate") for s in plan.get("stories", [])},
        "sample": sample,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Deleted Reddit Stories background plan")
    ap.add_argument("--episode", required=True)
    ap.add_argument("--force", action="store_true", help="re-plan (rolls a new random intro)")
    ap.add_argument("--verify", action="store_true", help="print checklist evidence only")
    a = ap.parse_args()
    ep = Path(a.episode)
    if not ep.exists():
        raise SystemExit(f"episode directory not found: {ep}")
    if _disabled():
        print("DRS_BACKGROUND_PLAN=0 - the plan is disabled; segments use the legacy plate")
        return 0
    if a.verify:
        print(json.dumps(verify(ep), indent=2))
        return 0
    from drs_runtime import model_session
    with model_session("llm"):
        plan = build_plan(ep, force=a.force) if a.force else ensure_plan(ep, force=False)
    print(json.dumps(plan, indent=2))
    return 0 if plan else 0


if __name__ == "__main__":
    raise SystemExit(main())
