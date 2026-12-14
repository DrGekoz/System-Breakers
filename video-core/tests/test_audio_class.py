"""Tests for the clip-audio rule table. No GPU: whisper and loudness are stubbed."""

from __future__ import annotations

import math
import struct
import wave
from pathlib import Path

import pytest

from video_core import audio_class
from video_core.audio_class import AudioClass, ClipAudioClassifier, MixPlan, loudness


def write_wav(path: Path, seconds: float, amplitude: float = 0.0, rate: int = 16000) -> Path:
    frames = int(seconds * rate)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        if amplitude <= 0:
            data = b"\x00\x00" * frames
        else:
            data = b"".join(
                struct.pack("<h", int(amplitude * 32767 * math.sin(2 * math.pi * 440 * i / rate)))
                for i in range(frames)
            )
        w.writeframes(data)
    return path


@pytest.fixture()
def classifier(tmp_path):
    return ClipAudioClassifier(cache_path=tmp_path / "cache.json")


# --------------------------------------------------------------------------- rule table


def test_speech_holds_narration_and_uses_clip_audio():
    plan = MixPlan.for_class(AudioClass("speech", -20, -10, 3.0))
    assert plan.music == "clip"
    assert plan.narration == "held"


def test_music_only_keeps_narration_over_clip_music():
    plan = MixPlan.for_class(AudioClass("music", -22, -8, 0.0))
    assert plan.music == "clip"
    assert plan.narration == "over"


def test_silent_clip_keeps_our_music():
    plan = MixPlan.for_class(AudioClass("silent", -91, -91, 0.0))
    assert plan.music == "ours"
    assert plan.narration == "over"


# --------------------------------------------------------------------------- measurement


def test_loudness_reports_silence(tmp_path):
    path = write_wav(tmp_path / "silent.wav", 1.0, 0.0)
    mean, peak, has_audio = loudness(path)
    assert has_audio
    assert mean < -50


def test_loudness_reports_a_tone(tmp_path):
    path = write_wav(tmp_path / "tone.wav", 1.0, 0.5)
    mean, peak, has_audio = loudness(path)
    assert has_audio
    assert mean > -40


# --------------------------------------------------------------------------- classification


def test_silent_clip_classified_silent(classifier, tmp_path):
    path = write_wav(tmp_path / "silent.wav", 2.0, 0.0)
    result = classifier.classify(path)
    assert result.kind == "silent"


def test_audible_without_speech_is_music(classifier, tmp_path, monkeypatch):
    path = write_wav(tmp_path / "tone.wav", 2.0, 0.5)
    monkeypatch.setattr(audio_class, "_speech_seconds", lambda p, proc: 0.0)
    monkeypatch.setattr(audio_class, "_whisper", lambda: object())
    result = classifier.classify(path)
    assert result.kind == "music"


def test_audible_with_speech_is_speech(classifier, tmp_path, monkeypatch):
    path = write_wav(tmp_path / "tone.wav", 4.0, 0.5)
    monkeypatch.setattr(audio_class, "_speech_seconds", lambda p, proc: 3.0)
    monkeypatch.setattr(audio_class, "_whisper", lambda: object())
    result = classifier.classify(path)
    assert result.kind == "speech"
    assert result.speech_seconds == pytest.approx(3.0)


def test_classification_failure_is_treated_as_speech(classifier, tmp_path, monkeypatch):
    path = write_wav(tmp_path / "tone.wav", 2.0, 0.5)

    def boom(*_a, **_k):
        raise RuntimeError("detector exploded")

    monkeypatch.setattr(audio_class, "_speech_seconds", boom)
    monkeypatch.setattr(audio_class, "_whisper", lambda: object())
    result = classifier.classify(path)
    assert result.kind == "speech"
    assert "failed" in result.reason


def test_disabled_classifier_assumes_speech(tmp_path):
    path = write_wav(tmp_path / "silent.wav", 1.0, 0.0)
    classifier = ClipAudioClassifier(cache_path=tmp_path / "c.json", enabled=False)
    assert classifier.classify(path).kind == "speech"


def test_classification_is_cached(classifier, tmp_path, monkeypatch):
    path = write_wav(tmp_path / "tone.wav", 2.0, 0.5)
    calls = {"n": 0}

    def counting(p, proc):
        calls["n"] += 1
        return 0.0

    monkeypatch.setattr(audio_class, "_speech_seconds", counting)
    monkeypatch.setattr(audio_class, "_whisper", lambda: object())

    classifier.classify(path)
    classifier.classify(path)
    assert calls["n"] == 1

    # A fresh classifier reading the same cache must not re-run the detector.
    again = ClipAudioClassifier(cache_path=classifier.cache_path)
    monkeypatch.setattr(audio_class, "_speech_seconds", lambda p, proc: 9.0)
    assert again.classify(path).kind == "music"


def test_plan_matches_classification(classifier, tmp_path, monkeypatch):
    path = write_wav(tmp_path / "tone.wav", 4.0, 0.5)
    monkeypatch.setattr(audio_class, "_speech_seconds", lambda p, proc: 3.0)
    monkeypatch.setattr(audio_class, "_whisper", lambda: object())
    plan = classifier.plan(path)
    assert plan == MixPlan(music="clip", narration="held")
