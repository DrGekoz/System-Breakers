"""Adaptive original-music planner for Deleted Reddit Stories.

Uses only the original ACE-Step 1.5 library under cache/music/original. No
legacy, downloaded, or uncertain audio pool is accepted. Plans are
 deterministic per episode while matching story text to emotion/intensity tags.
"""
from __future__ import annotations
import json, random, re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LIBRARY = ROOT / "cache" / "music" / "original" / "library.json"

EMOTION_RULES = {
    "opening_slow_piano_padded_strings": {"opening", "intro", "begin", "calm", "reflective"},
    "sad_piano_strings": {"grief", "loss", "dead", "death", "sad", "cry", "lonely", "mourning"},
    "suspense_low_pulse": {"dark", "strange", "unknown", "shadow", "watch", "stalking", "quiet"},
    "suspense_rising": {"fear", "horror", "chase", "danger", "panic", "trapped", "escape"},
    "angry_dread": {"rage", "angry", "violent", "blood", "attack", "revenge", "fight"},
    "dark_ambient_room": {"room", "house", "night", "empty", "haunted", "dream"},
    "triumphant_survival": {"survive", "saved", "escape", "victory", "return", "finally"},
    "outro_slow_resolve": {"outro", "ending", "after", "resolve", "remember"},
    # --- expansion tracks (2026-10-08) ---
    "drone_sub_hum": {"drone", "hum", "oppressive", "dread", "tension", "deep"},
    "heartbeat_tension": {"heartbeat", "pulse", "rhythm", "counting", "thump"},
    "forest_night_ambience": {"forest", "woods", "trees", "nature", "outside", "outdoors", "camping", "night"},
    "wind_howling_desolate": {"wind", "howling", "desolate", "lonely", "cold", "outside", "outdoors", "exposed"},
    "creepy_music_box": {"music", "box", "lullaby", "childhood", "toy", "nursery", "twisted"},
    "church_organ_dread": {"church", "organ", "chapel", "cathedral", "funeral", "gothic", "sacred"},
    "chase_panic_strings": {"chase", "running", "panic", "flee", "fast", "frantic", "pursuit"},
    "eerie_synth_pad": {"synth", "spacey", "alien", "void", "cosmic", "electronic", "atmospheric"},
}


def _words(text):
    return set(re.findall(r"[a-z]{4,}", (text or "").lower()))


def load_library():
    if not LIBRARY.exists():
        raise FileNotFoundError(f"Original ACE-Step library missing: {LIBRARY}")
    data = json.loads(LIBRARY.read_text(encoding="utf-8"))
    tracks = data.get("tracks") or []
    if data.get("backend") != "ace-step-1.5" or not data.get("original_text_prompts_only"):
        raise RuntimeError("music library is not marked as ACE-Step original-only")
    if data.get("legacy_audio_allowed", True) or not tracks:
        raise RuntimeError("music library is empty or permits legacy audio")
    # Track files are numbered (01_..16_) for sort order, but the
    # emotion rules and positional defaults use the unprefixed name.
    # Strip the leading "NN_" here so every downstream name matches.
    for track in tracks:
        name = str(track.get("name") or "")
        m = re.match(r"^\d{2}_(.+)$", name)
        if m:
            track["name"] = m.group(1)
    return tracks


def choose(text, position, total, seed):
    tracks = load_library()
    names = {t.get("name") for t in tracks}
    if position == 0:
        name = "opening_slow_piano_padded_strings"
    elif position is not None and position >= total - 1:
        name = "outro_slow_resolve"
    else:
        words = _words(text)
        scores = []
        for track in tracks:
            label = track.get("name", "")
            tags = set(track.get("tags", [])) | set(EMOTION_RULES.get(label, set()))
            scores.append((len(words & tags), label, track))
        scores.sort(key=lambda x: (-x[0], x[1]))
        top = [x for x in scores if x[0] == scores[0][0]]
        rng = random.Random(f"{seed}:{position}")
        name = rng.choice(top)[1]
    if name not in names:
        # Positional default or tie-pick named a track that is not
        # in the library (library was expanded/renamed): fall back
        # to the strongest text match instead of crashing.
        words = _words(text)
        scores = []
        for track in tracks:
            label = track.get("name", "")
            tags = set(track.get("tags", [])) | set(EMOTION_RULES.get(label, set()))
            scores.append((len(words & tags), label, track))
        scores.sort(key=lambda x: (-x[0], x[1]))
        name = scores[0][1]
    return next(track for track in tracks if track["name"] == name)


def _plan_is_current(plan: dict, sections: list[dict]) -> bool:
    planned = plan.get("sections") or []
    if len(planned) != len(sections):
        return False
    for rec, section in zip(planned, sections):
        if rec.get("label") != section.get("label"):
            return False
        if rec.get("text_sha256_16") != _sha16(section.get("text") or ""):
            return False
    return True


def _sha16(text: str) -> str:
    import hashlib
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


def build_plan(ep: Path, sections: list[dict], force=False) -> dict:
    out = ep / "music_plan.json"
    # Freshness: the plan is only reused when EVERY section's
    # text still matches what was planned. A scrape that replaces
    # the story transcripts must re-plan - otherwise a stale plan
    # from a previous episode (or a test) would survive the new
    # content and the bed would not match the stories.
    if out.exists() and not force:
        try:
            existing = json.loads(out.read_text(encoding="utf-8"))
        except Exception:
            existing = None
        if existing and _plan_is_current(existing, sections):
            return existing
    seed = f"drs-music-{ep.name}"
    picks = []
    for i, section in enumerate(sections):
        # Sections are STORIES ONLY (the CLI derives them from
        # story_NN_transcript.txt). The positional opening/outro
        # rules belonged to the old intro/outro segments, which
        # are not part of the story bed - every story's track is
        # decided by its OWN text. The positional rules stay in
        # choose() for callers that still pass intro/outro
        # sections, but the story plan never triggers them.
        track = choose(section.get("text", ""), None, len(sections), seed)
        picks.append({
            "index": i,
            "label": section.get("label", f"section_{i:02d}"),
            "track": track["name"],
            "path": track["path"],
            "emotion": track["emotion"],
            "tags": track["tags"],
            "reason": "adaptive text/emotion match",
            "text_sha256_16": _sha16(section.get("text") or ""),
        })
    plan = {
        "version": 2,
        "backend": "ace-step-1.5",
        "original_only": True,
        "opening_rule": "slow piano with padded strings",
        "seed": seed,
        "sections": picks,
    }
    out.write_text(json.dumps(plan, indent=2), encoding="utf-8")
    return plan


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    # Sections come from the episode's own story transcripts:
    # one section per story, labelled with its number so the
    # plan mirrors the render order. Text matching (choose)
    # decides the track for EVERY story - the opening/outro
    # positional rules apply only to the intro/outro segments,
    # which are separate sections outside the story bed.
    ep = Path(args.episode)
    sections = []
    for t in sorted(ep.glob("story_*_transcript.txt")):
        if "_comments_" in t.name:
            continue
        m = re.match(r"story_(\d+)_", t.name)
        if not m:
            continue
        num = int(m.group(1))
        sj = ep / f"story_{num:02d}.json"
        title = ""
        if sj.exists():
            try:
                title = str(json.loads(sj.read_text(
                    encoding="utf-8")).get("title") or "")
            except Exception:
                title = ""
        sections.append({
            "label": f"story_{num:02d}",
            "story": num,
            "title": title,
            "text": t.read_text(encoding="utf-8"),
        })
    print(json.dumps(build_plan(ep, sections, args.force),
                     indent=2))
