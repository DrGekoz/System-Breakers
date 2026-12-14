"""Turn clips, assets and moves into a shot list.

The spine is the shot list, not the narration. Every shot has a real duration:

  * a narration shot lasts exactly as long as its measured audio clip, and the voice plays
    over it;
  * a speech-clip shot lasts as long as the downloaded video, and the voice is HELD for it
    (Joe's rule: never talk over someone else's speech);
  * an overlay never adds duration — it is composited on top of a shot that already exists.

That is what keeps the finished video in sync: there is no word-per-second estimate anywhere
in this module.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from . import config
from .audio_class import AudioClass, MixPlan
from .voice import Clip

DEFAULT_SPEECH_SHOT_EVERY = 4
DEFAULT_MAX_SPEECH_SHOTS = 6
KEN_BURNS_CYCLE = ("zoom_in", "pan_left", "zoom_out", "pan_right", "zoom_in_slow", "pan_up")


@dataclass
class Shot:
    index: int
    kind: str  # narration | speech
    duration_sec: float
    visual: Path
    motion: str = "zoom_in"
    narration: Clip | None = None
    asset_audio: Path | None = None
    mix: MixPlan = field(default_factory=lambda: MixPlan(music="ours", narration="over"))
    label: str = ""

    @property
    def start_sec(self) -> float:
        return self._start

    _start: float = 0.0

    def as_dict(self) -> dict:
        return {
            "index": self.index,
            "kind": self.kind,
            "start_sec": round(self._start, 3),
            "duration_sec": round(self.duration_sec, 3),
            "visual": str(self.visual),
            "motion": self.motion,
            "narration": str(self.narration.path) if self.narration else None,
            "narration_text": self.narration.display_text if self.narration else "",
            "asset_audio": str(self.asset_audio) if self.asset_audio else None,
            "music": self.mix.music,
            "voice": self.mix.narration,
            "label": self.label,
        }


@dataclass
class Timeline:
    shots: list[Shot]

    @property
    def duration_sec(self) -> float:
        return round(sum(s.duration_sec for s in self.shots), 3)

    def narration_seconds(self) -> float:
        return round(sum(s.duration_sec for s in self.shots if s.kind == "narration"), 3)

    def as_dict(self) -> dict:
        return {
            "duration_sec": self.duration_sec,
            "narration_seconds": self.narration_seconds(),
            "shots": [s.as_dict() for s in self.shots],
        }


@dataclass
class VisualCandidate:
    """An asset, flattened to what the timeline needs."""

    path: Path
    role: str = "ui"
    alt: str = ""
    is_video: bool = False
    duration_sec: float = 0.0
    audio: AudioClass | None = None
    subject: str = ""
    source_url: str = ""
    page_url: str = ""

    @property
    def has_speech(self) -> bool:
        return bool(self.audio and self.audio.kind == "speech")

    @property
    def has_music(self) -> bool:
        return bool(self.audio and self.audio.kind == "music")


def _relevance(text: str, candidate: VisualCandidate) -> int:
    words = {w for w in "".join(c.lower() if c.isalnum() else " " for c in text).split() if len(w) > 3}
    blob = f"{candidate.alt} {candidate.path.stem}".lower()
    return sum(1 for w in words if w in blob)


def assign_visuals(
    clips: list[Clip],
    candidates: list[VisualCandidate],
) -> list[VisualCandidate | None]:
    """Match each narration clip to its best unused visual, then spread what is left.

    Best-match first, so a tool's own screenshot lands on the sentence that introduces it;
    anything unmatched afterwards is spread over the remaining shots so no image is reused
    while another sits unused (Joe hates long stretches of one repeated image).
    """
    images = [c for c in candidates if not c.is_video]
    if not images:
        return [None] * len(clips)

    assignment: list[VisualCandidate | None] = [None] * len(clips)
    remaining = list(images)

    # pass 1: keyword match, strongest pairing first
    pairs: list[tuple[int, int, int]] = []
    for i, clip in enumerate(clips):
        for j, cand in enumerate(remaining):
            score = _relevance(clip.display_text, cand)
            if score:
                pairs.append((score, i, j))
    pairs.sort(key=lambda p: p[0], reverse=True)
    used_clips: set[int] = set()
    used_idx: set[int] = set()
    for score, i, j in pairs:
        if i in used_clips or j in used_idx:
            continue
        assignment[i] = remaining[j]
        used_clips.add(i)
        used_idx.add(j)

    # pass 2: spread the leftovers evenly across unmatched shots
    leftovers = [c for j, c in enumerate(remaining) if j not in used_idx]
    open_slots = [i for i in range(len(clips)) if assignment[i] is None]
    if leftovers and open_slots:
        step = max(1, len(open_slots) // max(1, len(leftovers)))
        for k, slot in enumerate(open_slots):
            assignment[slot] = leftovers[min(len(leftovers) - 1, k // step)]

    # pass 3: anything still empty repeats the previous visual rather than going black
    for i in range(len(clips)):
        if assignment[i] is None:
            assignment[i] = assignment[i - 1] if i else (candidates[0] if candidates else None)

    return assignment


def build_timeline(
    clips: list[Clip],
    candidates: list[VisualCandidate],
    speech_shot_every: int = DEFAULT_SPEECH_SHOT_EVERY,
    max_speech_shots: int = DEFAULT_MAX_SPEECH_SHOTS,
    fallback_visual: Path | None = None,
    max_shot_sec: float = 6.0,
) -> Timeline:
    if not clips:
        raise ValueError("cannot build a timeline with no narration clips")

    images = [c for c in candidates if not c.is_video]
    speech_videos = [c for c in candidates if c.is_video and c.has_speech]
    music_videos = [c for c in candidates if c.is_video and c.has_music]
    silent_videos = [c for c in candidates if c.is_video and c.audio and c.audio.kind == "silent"]

    assignment = assign_visuals(clips, candidates)
    default_visual = fallback_visual or (
        images[0].path if images else (candidates[0].path if candidates else None)
    )
    if default_visual is None:
        raise ValueError("no usable visuals for the timeline")

    shots: list[Shot] = []
    motion_i = 0
    speech_i = 0
    music_i = 0

    def next_motion() -> str:
        nonlocal motion_i
        m = KEN_BURNS_CYCLE[motion_i % len(KEN_BURNS_CYCLE)]
        motion_i += 1
        return m

    for i, clip in enumerate(clips):
        # Insert a speech clip before this narration beat, on a fixed rhythm.
        if (
            speech_videos
            and speech_i < len(speech_videos)
            and speech_i < max_speech_shots
            and speech_shot_every > 0
            and i > 0
            and i % speech_shot_every == 0
        ):
            sv = speech_videos[speech_i]
            speech_i += 1
            shots.append(
                Shot(
                    index=len(shots),
                    kind="speech",
                    duration_sec=round(sv.duration_sec, 3),
                    visual=sv.path,
                    motion="none",
                    narration=None,
                    asset_audio=sv.path,
                    mix=MixPlan(music="clip", narration="held"),
                    label=f"speech clip {sv.path.name}",
                )
            )

        asset = assignment[i]
        visual = asset.path if asset else default_visual

        # A music-only clip may replace the still for this beat, keeping the narration.
        if (
            music_videos
            and asset is not None
            and not asset.is_video
            and music_i < len(music_videos)
            and i % 5 == 3
        ):
            mv = music_videos[music_i]
            music_i += 1
            shots.append(
                Shot(
                    index=len(shots),
                    kind="narration",
                    duration_sec=round(clip.duration_sec, 3),
                    visual=mv.path,
                    motion="none",
                    narration=clip,
                    asset_audio=mv.path,
                    mix=MixPlan(music="clip", narration="over"),
                    label=f"music clip {mv.path.name}",
                )
            )
            continue

        shots.append(
            Shot(
                index=len(shots),
                kind="narration",
                duration_sec=round(clip.duration_sec, 3),
                visual=visual,
                motion=next_motion(),
                narration=clip,
                asset_audio=None,
                mix=MixPlan(music="ours", narration="over"),
                label=asset.path.name if asset else "fallback",
            )
        )

    # Silent clips can take over a still's slot without changing the mix.
    if silent_videos:
        for n, shot in enumerate(shots):
            if shot.kind != "narration" or shot.asset_audio is not None:
                continue
            if n % 7 != 5:
                continue
            sv = silent_videos[n % len(silent_videos)]
            shot.visual = sv.path
            shot.motion = "none"
            shot.label = f"silent clip {sv.path.name}"

    for shot in shots:
        shot._start = round(sum(s.duration_sec for s in shots[: shot.index]), 3)

    timeline = Timeline(shots=shots)
    if max_shot_sec and max_shot_sec > 0:
        still_pool = [c.path for c in images] or [c.path for c in candidates]
        timeline = subdivide_shots(timeline, still_pool, max_shot_sec)
    return timeline


def subdivide_shots(
    timeline: Timeline,
    visuals: list[Path],
    max_sec: float = 6.0,
) -> Timeline:
    """Cut long narration beats into shorter visual beats without touching the audio.

    A 13-second beat on one still is the dull-image problem: the voice is fine, the picture
    dies. Each long shot is split into equal sub-shots that sum to exactly the original
    duration, the narration stays on the first sub-shot so no audio is duplicated or moved,
    and the picture changes underneath it.
    """
    if not visuals:
        return timeline

    pool = [v for v in visuals if Path(v).is_file()] or visuals
    fps = float(config.VIDEO_FPS)
    out: list[Shot] = []
    cursor = 0.0
    visual_i = 0
    motion_i = 0

    for shot in timeline.shots:
        pieces = max(1, int(-(-shot.duration_sec // max_sec)))  # ceil
        if pieces == 1:
            # Renumber EVERY shot, split or not: mixing kept-original indices with
            # len(out) numbering lets a later shot collide with an earlier one and
            # silently overwrite its segment file.
            shot.index = len(out)
            shot._start = round(cursor, 3)
            cursor += shot.duration_sec
            out.append(shot)
            continue

        remaining = shot.duration_sec
        for part in range(pieces):
            if part == pieces - 1:
                dur = round(remaining, 3)
            else:
                raw = remaining / (pieces - part)
                # Snap to the frame grid: rounding each piece to milliseconds lets a
                # 6-way split drift ~0.3s over a 26s timeline, and drift is the one thing
                # this pipeline promises not to have.
                dur = round(round(raw * fps) / fps, 3)
                if dur <= 0:
                    dur = round(raw, 3)
            remaining = round(remaining - dur, 3)
            visual = shot.visual if part == 0 else pool[visual_i % len(pool)]
            if part:
                visual_i += 1
            motion = shot.motion if part == 0 else KEN_BURNS_CYCLE[motion_i % len(KEN_BURNS_CYCLE)]
            if part:
                motion_i += 1
            out.append(
                Shot(
                    index=len(out),
                    kind=shot.kind,
                    duration_sec=dur,
                    visual=visual,
                    motion=motion,
                    narration=shot.narration if part == 0 else None,
                    asset_audio=shot.asset_audio if part == 0 else None,
                    mix=shot.mix if part == 0 else MixPlan(music=shot.mix.music, narration="over"),
                    label=shot.label if part == 0 else f"{shot.label} (cont.)",
                )
            )
            out[-1]._start = round(cursor, 3)
            cursor += dur

    return Timeline(shots=out)


def narration_gap_report(timeline: Timeline) -> dict:
    """Sanity facts the pipeline logs: how much voice actually plays, and any held beats."""
    held = [s for s in timeline.shots if s.mix.narration == "held"]
    return {
        "total_sec": timeline.duration_sec,
        "voice_sec": timeline.narration_seconds(),
        "held_sec": round(sum(s.duration_sec for s in held), 3),
        "held_shots": len(held),
        "clip_music_shots": sum(1 for s in timeline.shots if s.mix.music == "clip"),
        "shots": len(timeline.shots),
    }
