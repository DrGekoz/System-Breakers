"""Episode runtime tests: the reuse path must not lose narration text."""

from __future__ import annotations

import json
import wave
from pathlib import Path

import pytest

from video_core import shows
from video_core.episode import EpisodeRunner, next_episode_number, slugify
from video_core.voice import chunk_text


def make_wav(path: Path, seconds: float, rate: int = 24000) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * int(seconds * rate))
    return path


@pytest.fixture()
def runner(tmp_path, monkeypatch):
    r = EpisodeRunner.__new__(EpisodeRunner)
    r.spec = shows.SHOWS["radio"]
    r.show_dir = tmp_path
    r.target_minutes = 9.0
    r.restart = False
    from video_core.episode import Episode

    r.ep = Episode(show="radio", number=1, slug="ep001", root=tmp_path / "ep001")
    r.ep.root.mkdir(parents=True, exist_ok=True)
    r.ep.script = [
        {"kind": "cold_open", "title": "Cold open",
         "paragraphs": ["Something enormous happened in technology today and it matters a lot."]},
    ]
    return r


def test_slugify_strips_wild_characters():
    assert slugify("OpenAI's $1.2B round!!!") == "openai-s-1-2b-round"
    assert slugify("") == "episode"


def test_next_episode_number_starts_at_one_and_increments(tmp_path):
    assert next_episode_number(tmp_path) == 1
    (tmp_path / "episodes" / "ep001").mkdir(parents=True)
    (tmp_path / "episodes" / "ep002").mkdir(parents=True)
    assert next_episode_number(tmp_path) == 3


def test_reused_clips_keep_their_real_text(runner, tmp_path):
    """Regression: placeholders made every shot textless, killing motion and captions."""
    voice = runner.ep.root / "voice"
    voice.mkdir(parents=True, exist_ok=True)
    files = [make_wav(voice / f"n{i:03d}.wav", 2.0) for i in range(2)]
    expected = chunk_text(runner.narration_text())

    clips = runner._clips_from_disk(files)
    assert len(clips) == len(files)
    assert clips[0].text == expected[0]
    assert clips[0].display_text  # not blank


def test_reused_clips_prefer_the_persisted_map(runner, tmp_path):
    voice = runner.ep.root / "voice"
    voice.mkdir(parents=True, exist_ok=True)
    files = [make_wav(voice / "n000.wav", 1.5), make_wav(voice / "n001.wav", 1.5)]
    (voice / "narration_map.json").write_text(
        json.dumps({"n000.wav": "First saved line.", "n001.wav": "Second saved line."}),
        encoding="utf-8",
    )
    clips = runner._clips_from_disk(files)
    assert clips[0].text == "First saved line."
    assert clips[1].text == "Second saved line."


def test_reused_clips_have_measured_durations(runner):
    voice = runner.ep.root / "voice"
    voice.mkdir(parents=True, exist_ok=True)
    files = [make_wav(voice / "n000.wav", 3.25)]
    clips = runner._clips_from_disk(files)
    assert clips[0].duration_sec == pytest.approx(3.25, abs=0.01)


class _FakeLLM:
    def __init__(self, payload: dict) -> None:
        self.payload = payload
        self.model = 'fake-model'
        self.last_response_model = 'fake-model'

    def json_call(self, *args, **kwargs) -> dict:  # noqa: ARG002
        return dict(self.payload)


def test_metadata_never_prefixes_an_audio_credit(runner):
    """Joe, 2026-12-07: the description must never carry a TTS engine credit line.

    ep001 shipped "This audio was created with Boson AI's Higgs Audio: <link>" and he called it out
    by name, so this asserts the writer itself cannot emit one - not just that publish scrubs it.
    """
    runner.llm = _FakeLLM({'title': 'One story, told properly', 'tags': ['a', 'b'],
                           'description': 'First paragraph.\n\nSecond paragraph.'})
    runner.ep.entries = [{'url': 'https://example.com/story', 'title': 'Story'}]
    meta = runner.metadata()
    assert 'boson' not in meta['description'].lower()
    assert 'higgs' not in meta['description'].lower()
    assert 'created with' not in meta['description'].lower()
    assert meta['description'].startswith('First paragraph.')
    assert 'https://example.com/story' in meta['description']
