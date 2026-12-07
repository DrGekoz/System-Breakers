#!/usr/bin/env python3
"""
render_manifest.py — adapts Split Node / Crayon Diet / Crayon Lore / Shorts
pipeline data into the Remotion renderer manifest JSON.

The Remotion engine (remotion-renderer/) reads ONE json file describing the
entire video timeline:
  {
    "width", "height", "fps",
    "audioMix": "path relative to public/ (or absolute)",
    "shots":    [ {image, duration, motion?} ... ],
    "events":   [ chapter | location | person | keyword | sfx ... ]
  }

This script mirrors the logic in system_breakers._render_video:
  - shot images = shot["image_path"] (fallback FALLBACK_BG)
  - durations  = clip_starts[i+1]-clip_starts[i] (last = tts + gap_after)
  - title events = chapter/location/person/keyword events (absolute seconds)
  - audio mix  = _ep_audio_dir(ep)/mix.wav

It can run standalone (given an episode dir + resume state) or be called from
the pipeline in place of _render_video's ffmpeg branch.

Usage:
  python render_manifest.py --episode-dir episodes/ep013 \
      --state .resume_state.json --out manifest.json [--width 1920 --height 1080]
"""
import argparse
import json
import os
import sys
from pathlib import Path

FALLBACK_BG = Path(__file__).resolve().parent.parent / "assets" / "fallback_bg.png"


def _compute_clip_starts(shots: list[dict]) -> list[float]:
    """Mirror of system_breakers._compute_clip_starts: cumulative TTS
    durations + gap_after pacing."""
    starts: list[float] = []
    t = 0.0
    for s in shots:
        starts.append(t)
        t += float(s.get("tts_duration") or s.get("duration") or 2.0)
        t += float(s.get("gap_after") or 0.0)
    return starts


def build_manifest(
    shots: list[dict],
    title_events: list[dict],
    audio_mix: str,
    out_path: str,
    width: int = 1920,
    height: int = 1080,
    fps: int = 24,
    episode_dir: Path | None = None,
) -> dict:
    """Build the manifest dict from pipeline data."""
    clip_starts = _compute_clip_starts(shots)
    m_shots = []
    # parallax clips live in <episode_dir>/parallax/shot_<idx>.mp4 (optional)
    parallax_dir = None
    if episode_dir:
        ep_p = Path(episode_dir)
        parallax_dir = ep_p / "parallax"
    for i, s in enumerate(shots):
        img = s.get("image_path") or ""
        if not img or not os.path.isfile(img):
            img = str(FALLBACK_BG) if FALLBACK_BG.is_file() else ""
        dur = (
            (clip_starts[i + 1] - clip_starts[i])
            if i < len(clip_starts) - 1
            else max(float(s.get("tts_duration") or s.get("duration") or 2.0) + float(s.get("gap_after") or 0.3), 0.4)
        )
        shot_ent = {
            "image": img,
            "duration": round(dur, 3),
            "motion": s.get("motion"),  # optional forced motion
        }
        # attach a parallax clip when one was pre-rendered for this shot
        if parallax_dir is not None:
            clip = parallax_dir / f"shot_{i:03d}.mp4"
            if clip.is_file() and clip.stat().st_size > 1000:
                shot_ent["video"] = str(clip)
        m_shots.append(shot_ent)

    # title events -> manifest events (absolute seconds)
    m_events = []
    for ev in (title_events or []):
        kind = ev.get("kind")
        start = float(ev.get("start") or 0.0)
        if kind == "chapter":
            m_events.append({
                "kind": "chapter",
                "chapterNum": int(ev.get("chapter_num") or 0),
                "title": ev.get("title") or ev.get("text") or "",
                "start": start,
                "end": float(ev.get("end") or start + 5),
                "hasArtwork": bool(ev.get("has_artwork")),
                "artwork": ev.get("artwork_path") or ev.get("image_path") or "",
            })
        elif kind in ("location", "person"):
            m_events.append({
                "kind": kind,
                "text": ev.get("text") or ev.get("display_text") or "",
                "start": start,
            })
        elif kind == "keyword":
            words = []
            for w in (ev.get("words") or []):
                words.append({
                    "text": w.get("text", ""),
                    "start": float(w.get("start") or start),
                    "end": float(w.get("end") or start + 1.2),
                })
            if not words:
                # fall back to splitting the text
                base_end = float(ev.get("end") or start + 1.2)
                for w in str(ev.get("text") or "").split():
                    words.append({"text": w, "start": start, "end": base_end})
            m_events.append({
                "kind": "keyword",
                "words": words,
                "groupStart": min((w["start"] for w in words), default=start),
                "groupEnd": max((w["end"] for w in words), default=start + 1.2) + 0.9,
            })
        elif kind == "sfx":
            m_events.append({
                "kind": "sfx",
                "type": ev.get("type") or "chapter",
                "start": start,
                "file": ev.get("file"),
                "volume": ev.get("volume"),
            })

    manifest = {
        "width": width,
        "height": height,
        "fps": fps,
        "audioMix": audio_mix,
        "shots": m_shots,
        "events": m_events,
    }
    Path(out_path).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode-dir", required=True)
    ap.add_argument("--state", default=".resume_state.json")
    ap.add_argument("--out", default="manifest.json")
    ap.add_argument("--width", type=int, default=1920)
    ap.add_argument("--height", type=int, default=1080)
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--audio", default="")
    args = ap.parse_args()

    ep_dir = Path(args.episode_dir)
    state_path = ep_dir / args.state if not os.path.isabs(args.state) else Path(args.state)

    if not state_path.is_file():
        # try the project root resume state
        state_path = Path(args.state)
    if not state_path.is_file():
        print(f"[FAIL] no resume state at {state_path}")
        return 1

    state = json.loads(state_path.read_text(encoding="utf-8"))
    shots = state.get("shots") or state.get("shot_list") or []
    title_events = state.get("title_events") or state.get("events") or []

    audio_mix = args.audio
    if not audio_mix:
        mix = ep_dir / "mix.wav"
        if mix.is_file():
            audio_mix = str(mix)

    if not shots:
        print("[FAIL] no shots in state")
        return 1

    build_manifest(shots, title_events, audio_mix, args.out, args.width, args.height, args.fps)
    print(f"[OK] manifest -> {args.out} ({len(shots)} shots, {len(title_events)} events)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
