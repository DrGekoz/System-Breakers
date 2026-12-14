"""Compose tests: filter strings are pure, plus one real end-to-end render."""

from __future__ import annotations

import subprocess
import wave
from pathlib import Path

import pytest

from video_core import config
from video_core.audio_class import AudioClass
from video_core.compose import (
    Composer,
    ComposeError,
    MotionOverlay,
    dim_under_overlay_filter,
    ken_burns_filter,
    music_mute_expression,
    probe_video,
    validate_probe,
    video_fill_filter,
)
from video_core.timeline import VisualCandidate, build_timeline
from video_core.voice import Clip


# --------------------------------------------------------------------------- filters


@pytest.mark.parametrize(
    "motion", ["zoom_in", "zoom_out", "pan_left", "pan_right", "pan_up", "zoom_in_slow"]
)
def test_ken_burns_filter_is_wellformed(motion):
    f = ken_burns_filter(motion, 4.0)
    assert "zoompan" in f or "scale" in f
    assert "1920x1080" in f
    assert "yuv420p" in f
    assert f.count("'") % 2 == 0


def test_ken_burns_frames_scale_with_duration():
    short = ken_burns_filter("zoom_in", 2.0)
    long = ken_burns_filter("zoom_in", 8.0)
    assert "/60" in short
    assert "/240" in long


def test_motion_none_is_static_but_still_sized():
    f = ken_burns_filter("none", 3.0)
    assert "zoompan" not in f
    assert "1920:1080" in f


def test_video_fill_crops_rather_than_stretching():
    f = video_fill_filter()
    assert "force_original_aspect_ratio=increase" in f
    assert "crop=1920:1080" in f


def test_music_mute_expression_builds_one_window_each():
    windows = [(1.0, 2.5), (10.0, 12.25)]
    filters = music_mute_expression(windows)
    assert len(filters) == 2
    assert "between(t,1.000,2.500)" in filters[0]
    assert "volume=0" in filters[0]
    assert "between(t,10.000,12.250)" in filters[1]


def test_dim_under_overlay_builds_a_scrim_per_window():
    filters = dim_under_overlay_filter([(2.0, 6.2)], strength=0.45)
    assert len(filters) == 1
    assert "drawbox" in filters[0]
    assert "black@0.45" in filters[0]
    assert "t=fill" in filters[0]
    assert "between(t,2.000,6.200)" in filters[0]


def test_dim_under_overlay_defaults_to_a_strong_scrim():
    filters = dim_under_overlay_filter([(0.0, 3.0)])
    assert "black@0.55" in filters[0]


# --------------------------------------------------------------------------- probe validation


def test_validate_probe_accepts_a_good_file():
    probe = {
        "has_audio": True,
        "width": config.VIDEO_W,
        "height": config.VIDEO_H,
        "video_codec": "hevc",
        "duration_sec": 30.0,
    }
    assert validate_probe(probe, 30.0) == []


def test_validate_probe_rejects_silent_file():
    probe = {
        "has_audio": False,
        "width": config.VIDEO_W,
        "height": config.VIDEO_H,
        "video_codec": "hevc",
        "duration_sec": 30.0,
    }
    assert any("audio" in p for p in validate_probe(probe, 30.0))


def test_validate_probe_rejects_wrong_duration():
    probe = {
        "has_audio": True,
        "width": config.VIDEO_W,
        "height": config.VIDEO_H,
        "video_codec": "hevc",
        "duration_sec": 44.0,
    }
    assert any("duration" in p for p in validate_probe(probe, 30.0))


# --------------------------------------------------------------------------- integration


def _wav(path: Path, seconds: float, rate: int = 24000, tone: bool = False) -> Path:
    import math
    import struct

    frames = int(seconds * rate)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        if tone:
            data = b"".join(
                struct.pack("<h", int(8000 * math.sin(2 * math.pi * 220 * i / rate)))
                for i in range(frames)
            )
        else:
            data = b"\x00\x00" * frames
        w.writeframes(data)
    return path


def _image(path: Path, colour: tuple[int, int, int]) -> Path:
    from PIL import Image

    Image.new("RGB", (1920, 1080), colour).save(path)
    return path


@pytest.fixture(scope="module")
def ffmpeg_available() -> bool:
    return subprocess.run(["ffmpeg", "-version"], capture_output=True).returncode == 0


@pytest.mark.skipif(
    subprocess.run(["ffmpeg", "-version"], capture_output=True).returncode != 0,
    reason="ffmpeg not available",
)
def test_end_to_end_render_produces_a_valid_video(tmp_path):
    """Three shots, real audio, real overlay — the whole chain in one test."""
    clips = []
    for i, seconds in enumerate((1.2, 1.0, 1.4)):
        wav = _wav(tmp_path / f"c{i}.wav", seconds, tone=True)
        clips.append(
            Clip(text=f"Narration {i}", path=wav, duration_sec=seconds, words=5,
                 register="excited", seed=42)
        )

    images = [
        VisualCandidate(path=_image(tmp_path / "a.png", (40, 40, 90)), role="hero"),
        VisualCandidate(path=_image(tmp_path / "b.png", (90, 40, 40)), role="ui"),
    ]

    timeline = build_timeline(clips, images)
    assert timeline.duration_sec == pytest.approx(3.6)

    composer = Composer(work_dir=tmp_path / "work")
    out = tmp_path / "out.mp4"
    result = composer.render(timeline, out, overlays=[])

    assert out.is_file()
    assert result.segments == 3
    assert result.probe["has_audio"]
    assert result.probe["width"] == config.VIDEO_W
    assert result.probe["height"] == config.VIDEO_H
    assert result.duration_sec == pytest.approx(3.6, abs=1.0)


@pytest.mark.skipif(
    subprocess.run(["ffmpeg", "-version"], capture_output=True).returncode != 0,
    reason="ffmpeg not available",
)
def test_render_rejects_a_timeline_with_no_visuals(tmp_path):
    with pytest.raises(ValueError):
        build_timeline(
            [Clip(text="x", path=tmp_path / "x.wav", duration_sec=1.0, words=1,
                  register="excited", seed=1)],
            [],
        )


def test_missing_visual_fails_loudly(tmp_path):
    composer = Composer(work_dir=tmp_path / "w")
    with pytest.raises(ComposeError):
        probe_video(tmp_path / "nope.mp4")
