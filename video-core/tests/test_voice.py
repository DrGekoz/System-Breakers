"""Tests for the voice seam. No GPU, no network beyond a local stub server."""

from __future__ import annotations

import io
import re
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from video_core import config
from video_core.voice import (
    Clip,
    HiggsVoice,
    TTSError,
    TTSServiceDown,
    _duration_sane,
    chunk_text,
    measure_duration,
    strip_tags,
    word_count,
)


# --------------------------------------------------------------------------- fixtures


def make_wav(path: Path, seconds: float, rate: int = 24000) -> Path:
    frames = int(seconds * rate)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(b"\x00\x00" * frames)
    return path


class _StubShim(BaseHTTPRequestHandler):
    """Minimal stand-in for the Higgs shim."""

    mode = "good"  # good | runaway | broken
    calls: list[dict] = []

    def log_message(self, *args):  # silence
        return

    def do_GET(self):  # noqa: N802
        if self.path.startswith("/health"):
            body = b'{"status":"ok","model":"stub"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_error(404)

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        text_match = re.search(rb'name="text"\r\n\r\n(.*?)\r\n--', raw, re.S)
        text = text_match.group(1).decode() if text_match else ""
        _StubShim.calls.append({"text": text, "bytes": length})

        if _StubShim.mode == "broken":
            self.send_error(500, "boom")
            return

        words = max(1, len(text.split()))
        seconds = words / 2.9
        if _StubShim.mode == "runaway" or (
            _StubShim.mode == "runaway_once" and len(_StubShim.calls) == 1
        ):
            seconds = 25.0
        buf = io.BytesIO()
        with wave.open(buf, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(24000)
            w.writeframes(b"\x00\x00" * int(seconds * 24000))
        payload = buf.getvalue()

        self.send_response(200)
        self.send_header("Content-Type", "audio/wav")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


@pytest.fixture()
def shim():
    _StubShim.mode = "good"
    _StubShim.calls = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), _StubShim)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture()
def voice_ref(tmp_path: Path) -> Path:
    return make_wav(tmp_path / "ref.wav", 1.0)


@pytest.fixture()
def client(shim, voice_ref, tmp_path):
    return HiggsVoice(host="127.0.0.1", port=shim, voice_wav=voice_ref, timeout=30)


# --------------------------------------------------------------------------- chunking


def test_chunk_text_keeps_sentences_intact():
    text = "First sentence here. Second one follows it. And a third to be sure."
    chunks = chunk_text(text, max_chars=45)
    assert all(len(c) <= 45 for c in chunks)
    assert "".join(chunks).replace(" ", "") == text.replace(" ", "")
    assert chunks[0].startswith("First")


def test_chunk_text_splits_overlong_sentence_on_commas():
    long_sentence = (
        "This single sentence is enormously long, far longer than any sane chunk limit, "
        "because it keeps going with clause after clause, and it never once stops."
    )
    chunks = chunk_text(long_sentence, max_chars=60)
    assert len(chunks) > 1
    assert all(len(c) <= 60 for c in chunks)
    assert all(c.strip() for c in chunks)


def test_chunk_text_empty():
    assert chunk_text("") == []
    assert chunk_text("   \n\n  ") == []


# --------------------------------------------------------------------------- text utils


def test_strip_tags_removes_control_tags_and_cues():
    raw = '<|emotion:enthusiasm|>Big news today [laughs] and it is wild.'
    assert strip_tags(raw) == "Big news today and it is wild."


def test_word_count_ignores_tags():
    assert word_count('<|emotion:anger|>Three real words') == 3


# --------------------------------------------------------------------------- duration guard


def test_duration_sane_accepts_normal():
    ok, _ = _duration_sane(duration=3.5, words=10, wps=2.9)
    assert ok


def test_duration_sane_rejects_runaway():
    ok, reason = _duration_sane(duration=163.6, words=21, wps=2.9)
    assert not ok
    assert "runaway" in reason


def test_duration_sane_rejects_truncated():
    ok, reason = _duration_sane(duration=0.4, words=40, wps=2.9)
    assert not ok
    assert "truncated" in reason


def test_duration_sane_tolerates_short_line():
    ok, _ = _duration_sane(duration=1.0, words=2, wps=2.9)
    assert ok


# --------------------------------------------------------------------------- measurement


def test_measure_duration_reads_wav(tmp_path):
    path = make_wav(tmp_path / "a.wav", 2.5)
    assert measure_duration(path) == pytest.approx(2.5, abs=0.01)


def test_measure_duration_missing_file(tmp_path):
    with pytest.raises(TTSError):
        measure_duration(tmp_path / "nope.wav")


# --------------------------------------------------------------------------- service


def test_ensure_ready_raises_with_launch_hint_without_service(voice_ref):
    voice = HiggsVoice(host="127.0.0.1", port=1, voice_wav=voice_ref, timeout=1)
    with pytest.raises(TTSServiceDown) as exc:
        voice.ensure_ready()
    assert "higgs_service.py start" in str(exc.value)


def test_ensure_ready_reports_missing_voice_ref(tmp_path, shim):
    voice = HiggsVoice(host="127.0.0.1", port=shim, voice_wav=tmp_path / "absent.wav")
    with pytest.raises(TTSError) as exc:
        voice.ensure_ready()
    assert "voice reference missing" in str(exc.value)


# --------------------------------------------------------------------------- synthesis


def test_synthesise_returns_measured_clips(client, tmp_path):
    text = "One short sentence. Another short sentence follows it here."
    clips = client.synthesise(text, "excited", tmp_path / "out", prefix="c")
    assert clips
    assert all(isinstance(c, Clip) for c in clips)
    assert all(c.duration_sec > 0 for c in clips)
    assert all(c.path.is_file() for c in clips)
    assert all(c.register == "excited" for c in clips)
    # durations must equal what is actually on disk
    for c in clips:
        assert c.duration_sec == pytest.approx(measure_duration(c.path), abs=0.01)
    # contiguous numbering
    assert [c.path.name for c in clips] == [f"c{i:03d}.wav" for i in range(len(clips))]


def test_synthesise_reports_progress(client, tmp_path):
    seen: list[tuple[int, int]] = []
    client.synthesise(
        "Alpha. Beta. Gamma.",
        "sauce",
        tmp_path / "out",
        progress=lambda i, total, clip: seen.append((i, total)),
    )
    assert seen and seen[-1][0] == seen[-1][1]


def test_synthesise_retries_runaway_then_succeeds(client, tmp_path):
    """A single runaway response is retried with a new seed and then accepted."""
    text = "A perfectly ordinary news sentence about a chip."
    _StubShim.mode = "runaway_once"
    try:
        clips = client.synthesise(text, "iceberg", tmp_path / "out")
    finally:
        _StubShim.mode = "good"
    assert len(clips) == 1
    assert clips[0].attempts == 2
    assert clips[0].duration_sec < 10.0
    assert len(_StubShim.calls) == 2


def test_synthesise_raises_when_shim_always_runaway(client, tmp_path):
    _StubShim.mode = "runaway"
    try:
        with pytest.raises(TTSError) as exc:
            client.synthesise("Short line.", "iceberg", tmp_path / "out")
    finally:
        _StubShim.mode = "good"
    assert "attempts" in str(exc.value)


def test_synthesise_raises_on_http_error(client, tmp_path):
    _StubShim.mode = "broken"
    try:
        with pytest.raises(TTSError):
            client.synthesise("Short line.", "iceberg", tmp_path / "out")
    finally:
        _StubShim.mode = "good"


def test_registers_are_defined_for_every_show():
    for name in ("excited", "sauce", "iceberg"):
        assert config.REGISTERS[name].strip()


# --------------------------------------------------------------------------- identity lock
# Regression guards for the two faults Joe hit: the wrong reference file, and the voice
# changing between clips because each show carried its own emotion instruction.


def test_all_three_shows_pin_the_default_30s_reference(monkeypatch):
    """All three shows share one narrator clone, and a stray env var cannot swap it."""
    import importlib
    from video_core import shows

    monkeypatch.setenv("GEKZ_VOICE_WAV", "another-speaker.wav")
    importlib.reload(config)
    assert set(shows.SHOWS) == {"radio", "sauce", "iceberg"}
    assert config.DRS_VOICE_WAV == config.SYSTEM_BREAKERS / "voice_refs" / "gekz_default_30s.wav"
    assert HiggsVoice().voice_wav == config.DRS_VOICE_WAV


def test_reference_text_matches_the_default_30s_reference_sidecar():
    voice = HiggsVoice()
    words = voice.reference_text()
    assert words == voice.voice_wav.with_suffix(".txt").read_text(encoding="utf-8").strip()
    assert words.startswith("details of real reddit horror accounts")
    assert words.endswith("These are the stories.")


def test_default_reference_is_short_and_mono():
    """The reference is re-encoded per request: 30 s mono keeps that cost small.

    The previous 100 s stereo reference dominated TTS wall time, so length and channel
    count are guarded, not just existence.
    """
    import wave

    with wave.open(str(config.DRS_VOICE_WAV)) as w:
        seconds = w.getnframes() / float(w.getframerate())
        channels = w.getnchannels()
    assert channels == 1, f"reference must be mono, got {channels} channels"
    assert 25.0 <= seconds <= 33.0, f"reference should be ~30 s, got {seconds:.1f}s"


def test_voice_reference_file_exists():
    assert config.DRS_VOICE_WAV.is_file(), (
        f"voice reference missing: {config.DRS_VOICE_WAV}"
    )


def test_every_register_shares_one_identity_instruction():
    """Different delivery prompts per show made Higgs re-interpret the speaker."""
    values = {name: text for name, text in config.REGISTERS.items()}
    assert len(set(values.values())) == 1, f"registers diverge: {values}"


def test_identity_instruction_does_not_ask_for_emotion():
    text = next(iter(config.REGISTERS.values())).lower()
    for banned in ("excited", "amused", "thrilled", "smug", "sceptical", "skeptical"):
        assert banned not in text, f"{banned!r} in the identity instruction risks drift"


def test_ensure_ready_refuses_to_clone_without_a_transcript(tmp_path, monkeypatch):
    """A missing reference transcript silently produces a different voice."""
    import wave

    ref = tmp_path / "ref.wav"
    with wave.open(str(ref), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000)
        w.writeframes(b"\x00\x00" * 2400)

    from video_core.voice import HiggsVoice, TTSError

    client = HiggsVoice(voice_wav=ref)
    monkeypatch.setattr(client, "health", lambda timeout=4.0: {"status": "ok"})
    with pytest.raises(TTSError) as exc:
        client.ensure_ready()
    assert "transcript" in str(exc.value).lower()

    ref.with_suffix(".txt").write_text("these are the reference words", encoding="utf-8")
    assert client.ensure_ready() == {"status": "ok"}
    assert client.reference_text() == "these are the reference words"


# ------------------------------------------------------- resume + dead-backend restart
# Card gkzdl01 (2026-12-09): the sauce run died at clip 10 of 68 and the stage had no way
# to keep the ten clips it already had. These pin both halves of the fix.


def test_resume_reuses_an_existing_clip_instead_of_re_voicing_it(tmp_path):
    text = "One short sentence here for the resume test."
    make_wav(tmp_path / "n000.wav", 2.2)
    voice = HiggsVoice(voice_wav=tmp_path / "ref.wav")

    def _boom(*_args, **_kwargs):
        raise AssertionError("a resumable clip must not be sent to the shim again")

    voice.speak = _boom  # type: ignore[assignment]
    clips = voice.synthesise(text, "excited", tmp_path, prefix="n",
                             reuse={"n000.wav": text})

    assert len(clips) == 1
    assert clips[0].attempts == 0
    assert clips[0].duration_sec == pytest.approx(2.2, abs=0.05)


def test_a_clip_whose_text_changed_is_not_reused(tmp_path):
    make_wav(tmp_path / "n000.wav", 2.2)
    voice = HiggsVoice(voice_wav=tmp_path / "ref.wav")
    calls: list[str] = []

    def _speak(text, target, instruction="", seed=42):
        calls.append(text)
        make_wav(Path(target), 2.2)
        return Path(target)

    voice.speak = _speak  # type: ignore[assignment]
    clips = voice.synthesise("A completely different line of narration.", "excited",
                             tmp_path, prefix="n",
                             reuse={"n000.wav": "the old text this file was voiced from"})

    assert calls, "a file whose recorded text does not match must be re-voiced"
    assert len(clips) == 1


def test_a_dead_backend_restarts_the_stack_once_and_retries_the_chunk(tmp_path, monkeypatch):
    state = {"calls": 0, "restarts": 0}
    voice = HiggsVoice(voice_wav=tmp_path / "ref.wav")

    def _speak(text, target, instruction="", seed=42):
        state["calls"] += 1
        if state["calls"] == 1:
            raise TTSError(
                "shim request failed: [WinError 10054] An existing connection was "
                "forcibly closed by the remote host")
        make_wav(Path(target), 2.2)
        return Path(target)

    def _restart():
        state["restarts"] += 1
        return "restarted (stub)"

    monkeypatch.setattr(voice, "speak", _speak)
    monkeypatch.setattr(voice, "restart_service", _restart)
    # The restart only fires when the shim reports down; pin that instead of relying on
    # whatever is (or is not) listening on :8769 in the real environment.
    monkeypatch.setattr(voice, "_service_alive", lambda: False)
    monkeypatch.setattr(config, "HIGGS_AUTO_RESTART", True)
    monkeypatch.setattr(config, "TTS_BACKOFF_SEC", (0.0, 0.0, 0.0))

    clips = voice.synthesise("One short sentence here for the restart test.", "excited",
                             tmp_path, prefix="n")

    assert state["restarts"] == 1
    assert state["calls"] == 2
    assert len(clips) == 1
