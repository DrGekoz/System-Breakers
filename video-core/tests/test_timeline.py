"""Timeline tests: measured durations, held beats, and no orphaned visuals."""

from __future__ import annotations

from pathlib import Path

import pytest

from video_core.audio_class import AudioClass
from video_core.timeline import (
    VisualCandidate,
    assign_visuals,
    build_timeline,
    narration_gap_report,
)
from video_core.voice import Clip


def clip(name: str, seconds: float, text: str = "") -> Clip:
    return Clip(
        text=text or f"Narration {name} about a thing that happened.",
        path=Path(f"/fake/{name}.wav"),
        duration_sec=seconds,
        words=10,
        register="excited",
        seed=42,
    )


def img(name: str, alt: str = "") -> VisualCandidate:
    return VisualCandidate(path=Path(f"/fake/{name}.png"), role="ui", alt=alt)


def vid(name: str, seconds: float, kind: str) -> VisualCandidate:
    return VisualCandidate(
        path=Path(f"/fake/{name}.mp4"),
        role="demo",
        is_video=True,
        duration_sec=seconds,
        audio=AudioClass(kind, -20, -8, 2.0),
    )


# --------------------------------------------------------------------------- basic


def test_total_duration_is_sum_of_measured_clips():
    clips = [clip("a", 3.0), clip("b", 4.5), clip("c", 2.25)]
    tl = build_timeline(clips, [img("one"), img("two")])
    assert tl.duration_sec == pytest.approx(9.75)
    assert tl.narration_seconds() == pytest.approx(9.75)


def test_every_clip_appears_exactly_once_in_order():
    clips = [clip("a", 3.0), clip("b", 2.0), clip("c", 1.0)]
    tl = build_timeline(clips, [img("one")])
    placed = [s.narration.path.name for s in tl.shots if s.narration]
    assert placed == ["a.wav", "b.wav", "c.wav"]


def test_shots_are_contiguous():
    clips = [clip("a", 3.0), clip("b", 2.0), clip("c", 4.0)]
    tl = build_timeline(clips, [img("one")])
    cursor = 0.0
    for shot in tl.shots:
        assert shot.start_sec == pytest.approx(cursor)
        cursor += shot.duration_sec
    assert cursor == pytest.approx(tl.duration_sec)


def test_no_timeline_without_clips():
    with pytest.raises(ValueError):
        build_timeline([], [img("one")])


def test_no_visuals_raises():
    with pytest.raises(ValueError):
        build_timeline([clip("a", 2.0)], [])


# --------------------------------------------------------------------------- speech clips


def test_speech_clip_creates_held_beat():
    clips = [clip(str(i), 2.0) for i in range(8)]
    tl = build_timeline(
        clips, [img("a"), vid("talker", 6.0, "speech")], speech_shot_every=4
    )
    held = [s for s in tl.shots if s.mix.narration == "held"]
    assert len(held) == 1
    assert held[0].kind == "speech"
    assert held[0].narration is None
    assert held[0].duration_sec == pytest.approx(6.0)
    # the video is longer than the narration would have been, and that is the point
    assert tl.duration_sec > sum(c.duration_sec for c in clips)


def test_held_beat_never_carries_narration():
    clips = [clip(str(i), 2.0) for i in range(9)]
    tl = build_timeline(clips, [vid("talker", 5.0, "speech")], speech_shot_every=3)
    for shot in tl.shots:
        if shot.mix.narration == "held":
            assert shot.narration is None
            assert shot.asset_audio is not None


def test_speech_shots_are_capped():
    clips = [clip(str(i), 1.0) for i in range(60)]
    tl = build_timeline(
        clips,
        [vid(f"t{i}", 4.0, "speech") for i in range(10)],
        speech_shot_every=2,
        max_speech_shots=3,
    )
    assert sum(1 for s in tl.shots if s.kind == "speech") == 3


def test_music_clip_keeps_narration():
    clips = [clip(str(i), 3.0) for i in range(6)]
    tl = build_timeline(clips, [img("a"), vid("bed", 20.0, "music")])
    music_shots = [s for s in tl.shots if s.mix.music == "clip" and s.kind == "narration"]
    assert music_shots
    for shot in music_shots:
        assert shot.narration is not None
        assert shot.mix.narration == "over"
        # duration still comes from the narration, not the clip
        assert shot.duration_sec == pytest.approx(3.0)


# --------------------------------------------------------------------------- visuals


def test_keyword_match_binds_tool_to_its_sentence():
    clips = [
        clip("a", 2.0, "Ollama lets you run models locally on your own machine."),
        clip("b", 2.0, "ComfyUI wires nodes together for image generation."),
    ]
    assets = [img("x", "a screenshot of the ComfyUI node graph"), img("y", "the Ollama terminal")]
    assignment = assign_visuals(clips, [assets[1], assets[0]])
    assert assignment[0] is assets[1]
    assert assignment[1] is assets[0]


def test_assets_are_not_reused_while_unused_ones_remain():
    clips = [clip(str(i), 1.0, "generic narration with no keywords") for i in range(4)]
    assets = [img("a"), img("b"), img("c"), img("d")]
    assignment = assign_visuals(clips, assets)
    assert len({id(a) for a in assignment if a}) == 4


def test_shortage_repeats_visibly_rather_than_going_black():
    clips = [clip(str(i), 1.0) for i in range(6)]
    assignment = assign_visuals(clips, [img("only")])
    assert all(a is not None for a in assignment)


# --------------------------------------------------------------------------- report


def test_gap_report_counts_held_seconds():
    clips = [clip(str(i), 2.0) for i in range(8)]
    tl = build_timeline(clips, [img("a"), vid("talker", 5.0, "speech")], speech_shot_every=4)
    report = narration_gap_report(tl)
    assert report["held_shots"] == 1
    assert report["held_sec"] == pytest.approx(5.0)
    assert report["voice_sec"] == pytest.approx(16.0)
    assert report["total_sec"] == pytest.approx(tl.duration_sec)


def test_motion_cycles_across_narration_shots():
    clips = [clip(str(i), 1.0) for i in range(7)]
    tl = build_timeline(clips, [img("a"), img("b")])
    motions = [s.motion for s in tl.shots if s.kind == "narration"]
    assert len(set(motions)) >= 3


# --------------------------------------------------------------------------- subdivision


def test_long_beat_is_split_into_shorter_visual_shots():
    clips = [clip("a", 13.0)]
    tl = build_timeline(clips, [img("a"), img("b"), img("c")], max_shot_sec=6.0)
    assert len(tl.shots) == 3
    assert tl.duration_sec == pytest.approx(13.0)
    assert all(s.duration_sec <= 6.0 for s in tl.shots)


def test_subdivision_keeps_narration_on_the_first_piece_only():
    clips = [clip("a", 13.0)]
    tl = build_timeline(clips, [img("a"), img("b")], max_shot_sec=6.0)
    with_narration = [s for s in tl.shots if s.narration is not None]
    assert len(with_narration) == 1
    assert with_narration[0] is tl.shots[0]


def test_subdivision_preserves_total_duration_exactly():
    clips = [clip("a", 13.37), clip("b", 7.11)]
    tl = build_timeline(clips, [img("a"), img("b")], max_shot_sec=5.0)
    assert tl.duration_sec == pytest.approx(20.48, abs=0.002)
    assert tl.narration_seconds() == pytest.approx(13.37 + 7.11, abs=0.002)


def test_subdivision_shots_stay_contiguous():
    clips = [clip("a", 12.0)]
    tl = build_timeline(clips, [img("a"), img("b"), img("c")], max_shot_sec=4.0)
    cursor = 0.0
    for shot in tl.shots:
        assert shot.start_sec == pytest.approx(cursor, abs=0.002)
        cursor += shot.duration_sec


def test_subdivision_varies_the_visual():
    clips = [clip("a", 18.0)]
    tl = build_timeline(clips, [img("a"), img("b"), img("c"), img("d")], max_shot_sec=4.5)
    visuals = [s.visual.name for s in tl.shots]
    assert len(visuals) == 4
    assert len(set(visuals)) >= 3


def test_short_clips_are_not_subdivided():
    clips = [clip("a", 2.0), clip("b", 3.0)]
    tl = build_timeline(clips, [img("a")])
    assert len(tl.shots) == 2


def test_subdivision_can_be_disabled():
    clips = [clip("a", 13.0)]
    tl = build_timeline(clips, [img("a"), img("b")], max_shot_sec=0)
    assert len(tl.shots) == 1


def test_subdivision_indices_are_unique_and_contiguous():
    """Regression: unsplit shots kept their old index while split ones were renumbered,
    so a later shot could collide with an earlier index and overwrite its segment."""
    clips = [clip("a", 4.0), clip("b", 14.0), clip("c", 6.0), clip("d", 2.0)]
    tl = build_timeline(clips, [img("a"), img("b"), img("c")], max_shot_sec=6.0)
    indices = [s.index for s in tl.shots]
    assert len(indices) == len(set(indices)), "duplicate shot indices"
    assert indices == list(range(len(indices)))


def test_subdivision_preserves_every_narration_clip_when_mixed():
    clips = [clip("a", 3.0), clip("b", 14.0), clip("c", 5.0)]
    tl = build_timeline(clips, [img("a"), img("b")], max_shot_sec=6.0)
    placed = [s.narration.path.name for s in tl.shots if s.narration]
    assert placed == ["a.wav", "b.wav", "c.wav"]
    assert tl.duration_sec == pytest.approx(22.0, abs=0.01)
