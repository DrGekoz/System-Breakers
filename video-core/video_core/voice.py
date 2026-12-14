"""The single audio seam.

Everything the three shows broadcast is voiced through ``HiggsVoice.synthesise``. Callers get
back ``Clip`` objects whose ``duration_sec`` is measured from the file on disk, so no other
module ever needs to estimate speech timing.

Contract with the Higgs TTS shim (``F:/aaaaaVIBECODING/HiggsTTS/higgs_service.py``):

    GET  /health          -> JSON status
    POST /tts             -> multipart form, returns audio/wav
         fields: text, instruction, seed, voice_wav_path
         file:   voice_wav (preferred; staged by the shim)

The shim maps the free-text ``instruction`` onto Higgs control tags itself, so this module
passes plain language (see ``config.REGISTERS``) and never writes ``<|emotion:...|>`` tags.
"""

from __future__ import annotations

import json
import mimetypes
import os
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
import wave
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Sequence

from . import config


class TTSError(RuntimeError):
    """Raised when narration cannot be produced. Never swallowed into silence."""


class TTSServiceDown(TTSError):
    """Raised when the shim is not reachable, with the exact command to fix it."""


# Signatures the backend leaves when it is killed mid-chunk rather than refusing a line.
# 2026-12-07 sauce run: the model was loaded on a card with ~1.8 GB headroom, the CUDA
# backend was killed, and the shim reported "WinError 10054 ... forcibly closed".
_DEAD_BACKEND_RE = re.compile(
    r"WinError 10054|forcibly closed|Connection (?:aborted|reset)|"
    r"no usable audio produced|shim HTTP 5\d\d",
    re.IGNORECASE,
)


def free_vram_mib() -> int | None:
    """Free VRAM in MiB, or None when nvidia-smi cannot be asked.

    Used by the launcher preflight and after a restart so the failure is reported as
    "the card is full" instead of showing up as a truncated clip twenty minutes later.
    """
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=20,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    lines = [line.strip() for line in (out.stdout or "").splitlines() if line.strip()]
    if not lines:
        return None
    try:
        return int(float(lines[0]))
    except ValueError:
        return None


# --------------------------------------------------------------------------- text


_TAG_RE = re.compile(r"<\|\s*(?:emotion|style|prosody|sfx)\s*:[^|]*\|>", re.IGNORECASE)
_BRACKET_CUE_RE = re.compile(r"\[[^\]]{1,40}\]")
_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+")


def strip_tags(text: str) -> str:
    """Remove Higgs control tags and bracketed delivery cues from display text."""
    out = _TAG_RE.sub("", text or "")
    out = _BRACKET_CUE_RE.sub("", out)
    return " ".join(out.split())


def word_count(text: str) -> int:
    return len(re.findall(r"[\w'’\-]+", strip_tags(text)))


def chunk_text(text: str, max_chars: int = config.TTS_MAX_CHARS) -> list[str]:
    """Split narration into sentence-sized chunks of at most ``max_chars``.

    Chunking exists for one concrete reason: the shim's known failure mode is a runaway clip
    on long input (its log has a 163 s clip where 7.4 s was expected). Short chunks bound the
    damage and let a single bad sentence be retried without re-voicing the paragraph.
    """
    text = " ".join((text or "").split())
    if not text:
        return []

    sentences: list[str] = []
    for para in text.split("\n\n"):
        para = para.strip()
        if not para:
            continue
        for s in _SENTENCE_RE.split(para):
            s = s.strip()
            if s:
                sentences.append(s)

    chunks: list[str] = []
    current = ""
    for sentence in sentences:
        if len(sentence) > max_chars:
            if current:
                chunks.append(current)
                current = ""
            chunks.extend(_hard_split(sentence, max_chars))
            continue
        candidate = f"{current} {sentence}".strip() if current else sentence
        if len(candidate) <= max_chars:
            current = candidate
        else:
            chunks.append(current)
            current = sentence
    if current:
        chunks.append(current)
    return chunks


def _hard_split(sentence: str, max_chars: int) -> list[str]:
    """Split an over-long sentence at commas, then at spaces, never mid-word."""
    parts: list[str] = []
    buffer = ""
    for piece in re.split(r"(?<=[,;:])\s+", sentence):
        if len(piece) > max_chars:
            if buffer:
                parts.append(buffer)
                buffer = ""
            words: list[str] = []
            for w in piece.split():
                trial = f"{' '.join(words)} {w}".strip()
                if len(trial) > max_chars and words:
                    parts.append(" ".join(words))
                    words = [w]
                else:
                    words.append(w)
            if words:
                parts.append(" ".join(words))
            continue
        candidate = f"{buffer} {piece}".strip() if buffer else piece
        if len(candidate) <= max_chars:
            buffer = candidate
        else:
            parts.append(buffer)
            buffer = piece
    if buffer:
        parts.append(buffer)
    return [p for p in parts if p]


# --------------------------------------------------------------------------- clips


@dataclass(frozen=True)
class Clip:
    """One voiced chunk. ``duration_sec`` is measured, never estimated."""

    text: str
    path: Path
    duration_sec: float
    words: int
    register: str
    seed: int
    attempts: int = 1
    extra: dict = field(default_factory=dict, compare=False, hash=False)

    @property
    def display_text(self) -> str:
        return strip_tags(self.text)

    @property
    def words_per_second(self) -> float:
        return self.words / self.duration_sec if self.duration_sec > 0 else 0.0


# --------------------------------------------------------------------------- measurement


def measure_duration(path: Path) -> float:
    """Duration in seconds, from the file itself."""
    path = Path(path)
    try:
        with wave.open(str(path), "rb") as w:
            frames = w.getnframes()
            rate = w.getframerate() or 1
            return frames / float(rate)
    except (wave.Error, EOFError, OSError):
        pass

    import subprocess

    proc = subprocess.run(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(path),
        ],
        capture_output=True, text=True, timeout=60,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        raise TTSError(f"cannot measure duration of {path}: {proc.stderr.strip()[:200]}")
    return float(proc.stdout.strip())


# --------------------------------------------------------------------------- multipart


def _multipart(fields: dict[str, str], file_field: str, file_path: Path) -> tuple[bytes, str]:
    boundary = f"----gekz{uuid.uuid4().hex}"
    crlf = b"\r\n"
    body = bytearray()

    for name, value in fields.items():
        if value is None:
            continue
        body += f"--{boundary}".encode() + crlf
        body += f'Content-Disposition: form-data; name="{name}"'.encode() + crlf + crlf
        body += str(value).encode("utf-8") + crlf

    ctype = mimetypes.guess_type(str(file_path))[0] or "audio/wav"
    body += f"--{boundary}".encode() + crlf
    body += (
        f'Content-Disposition: form-data; name="{file_field}"; '
        f'filename="{Path(file_path).name}"'
    ).encode() + crlf
    body += f"Content-Type: {ctype}".encode() + crlf + crlf
    body += Path(file_path).read_bytes() + crlf
    body += f"--{boundary}--".encode() + crlf

    return bytes(body), f"multipart/form-data; boundary={boundary}"


# --------------------------------------------------------------------------- client


class HiggsVoice:
    """Client for the resident Higgs TTS shim."""

    def __init__(
        self,
        host: str = config.HIGGS_HOST,
        port: int = config.HIGGS_PORT,
        voice_wav: Path | str = config.DRS_VOICE_WAV,
        timeout: int = 600,
    ) -> None:
        self.host = host
        self.port = port
        self.voice_wav = Path(voice_wav)
        self.timeout = timeout

    # -- service ---------------------------------------------------------

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def health(self, timeout: float = 4.0) -> dict | None:
        try:
            with urllib.request.urlopen(f"{self.base_url}/health", timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", "replace") or "{}")
        except (urllib.error.URLError, socket.timeout, json.JSONDecodeError, OSError):
            return None

    def reference_text(self) -> str:
        """The words spoken in the reference audio, from the sidecar ``.txt``.

        Higgs clones the timbre from the audio but needs this to lock the speaker. An empty
        string silently produces a different-sounding voice, so a missing transcript is
        treated as a configuration error, not a default.
        """
        side = Path(self.voice_wav).with_suffix(".txt")
        if side.is_file():
            return side.read_text(encoding="utf-8", errors="replace").strip()
        return ""

    def ensure_ready(self) -> dict:
        """Fail fast, loudly, with the fix. Never return an empty result."""
        if not self.voice_wav.is_file():
            raise TTSError(
                f"voice reference missing: {self.voice_wav}\n"
                "Restore the approved reference WAV; no alternate speaker is selected."
            )
        # Service first: a dead shim is the most common failure and the most actionable.
        status = self.health()
        if status is None:
            raise TTSServiceDown(
                f"Higgs TTS shim not reachable at {self.base_url}\n{config.HIGGS_LAUNCH_HINT}"
            )
        # Then the quiet killer: cloning without a reference transcript yields a voice that
        # is not the person in the reference, and nothing about the output looks wrong.
        if not self.reference_text():
            raise TTSError(
                f"voice reference transcript missing: {Path(self.voice_wav).with_suffix('.txt')}\n"
                "Higgs needs the reference transcript or it clones a different-sounding voice.\n"
                "Regenerate it with faster-whisper and save it beside the reference."
            )
        return status

    # -- synthesis -------------------------------------------------------

    def speak(
        self,
        text: str,
        out_path: Path,
        instruction: str = "",
        seed: int = 42,
    ) -> Path:
        """Voice one chunk. Returns the written path; raises ``TTSError`` on failure."""
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)

        fields = {
            "text": text,
            "instruction": instruction,
            "seed": str(seed),
            "voice_wav_path": str(self.voice_wav),
        }
        # Send the reference transcript explicitly. Without it Higgs clones the timbre but
        # invents the voice, which sounds like a stranger reading the script.
        ref_text = self.reference_text()
        if ref_text:
            fields["ref_text"] = ref_text
        body, content_type = _multipart(fields, "voice_wav", self.voice_wav)
        req = urllib.request.Request(
            f"{self.base_url}/tts",
            data=body,
            headers={"Content-Type": content_type, "Content-Length": str(len(body))},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                payload = r.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read()[:400].decode("utf-8", "replace")
            raise TTSError(f"shim HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, socket.timeout, OSError) as exc:
            raise TTSError(f"shim request failed: {exc}") from exc

        if len(payload) < 1024:
            raise TTSError(f"shim returned {len(payload)} bytes, not audio")
        if payload[:4] != b"RIFF":
            raise TTSError(f"shim returned non-WAV payload ({payload[:16]!r})")

        tmp = out_path.with_suffix(".part")
        tmp.write_bytes(payload)
        tmp.replace(out_path)
        return out_path

    def synthesise(
        self,
        text: str,
        register: str,
        out_dir: Path,
        prefix: str = "clip",
        max_chars: int = config.TTS_MAX_CHARS,
        seed: int = 42,
        wps: float | None = None,
        progress: Callable[[int, int, Clip], None] | None = None,
        reuse: dict[str, str] | None = None,
    ) -> list[Clip]:
        """Voice a whole passage into ordered clips with measured durations.

        ``reuse`` maps an existing clip filename to the text it was voiced from. A clip is
        kept when the text still matches and its measured duration is sane, so a run that
        died at clip 40 of 68 resumes at 41 instead of re-voicing all 68 (2026-12-09).
        """
        out_dir = Path(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

        instruction = config.REGISTERS.get(register, "")
        expected_wps = wps or config.REGISTER_WPS.get(register, config.WPS_DEFAULT)
        chunks = chunk_text(text, max_chars=max_chars)
        if not chunks:
            return []

        clips: list[Clip] = []
        total = len(chunks)
        timings: list[dict] = []
        gen_total = 0.0
        audio_total = 0.0
        wall_start = time.perf_counter()
        for index, chunk in enumerate(chunks):
            # No expression/emotion tags, ever (Joe, 2026-12-13). Strip before the chunk is
            # measured or voiced, so word counts, duration sanity and the audio all agree.
            chunk = strip_tags(chunk)
            started = time.perf_counter()
            clip = self._speak_guarded(
                chunk=chunk,
                index=index,
                out_dir=out_dir,
                prefix=prefix,
                instruction=instruction,
                register=register,
                seed=seed,
                expected_wps=expected_wps,
                reuse=reuse,
            )
            elapsed = time.perf_counter() - started
            gen_total += elapsed
            audio_total += clip.duration_sec
            rtf = (elapsed / clip.duration_sec) if clip.duration_sec > 0 else 0.0
            timings.append({
                "index": index,
                "gen_sec": round(elapsed, 2),
                "audio_sec": round(clip.duration_sec, 2),
                "rtf": round(rtf, 2),
                "words": clip.words,
                "text": chunk[:80],
            })
            print(f"    [voice] clip {index + 1}/{total} gen {elapsed:.1f}s | "
                  f"audio {clip.duration_sec:.1f}s | rtf {rtf:.1f}x", flush=True)
            clips.append(clip)
            if progress:
                progress(index + 1, total, clip)

        wall = time.perf_counter() - wall_start
        summary = {
            "clips": len(clips),
            "audio_sec": round(audio_total, 1),
            "gen_sec": round(gen_total, 1),
            "wall_sec": round(wall, 1),
            "rtf_overall": round((gen_total / audio_total), 2) if audio_total else None,
            "per_clip": timings,
        }
        try:
            (out_dir / "voice_timing.json").write_text(
                json.dumps(summary, indent=2), encoding="utf-8", newline="")
        except OSError:
            pass
        if clips:
            print(f"    [voice] TOTAL {len(clips)} clips | audio {audio_total:.1f}s "
                  f"| gen {gen_total:.1f}s | wall {wall:.1f}s "
                  f"| {summary['rtf_overall']}x realtime", flush=True)
        return clips

    # -- internals -------------------------------------------------------

    def _speak_guarded(
        self,
        *,
        chunk: str,
        index: int,
        out_dir: Path,
        prefix: str,
        instruction: str,
        register: str,
        seed: int,
        expected_wps: float,
        reuse: dict[str, str] | None = None,
    ) -> Clip:
        target = out_dir / f"{prefix}{index:03d}.wav"

        # Resume: keep a clip that was voiced from this exact text and still measures sane.
        # A changed script changes the chunking, so the text comparison is what makes this
        # safe - never the filename alone.
        if reuse and target.name in reuse and reuse[target.name] == chunk and target.is_file():
            duration = measure_duration(target)
            ok, _reason = _duration_sane(duration, word_count(chunk), expected_wps)
            if ok:
                return Clip(
                    text=chunk,
                    path=target,
                    duration_sec=round(duration, 3),
                    words=word_count(chunk),
                    register=register,
                    seed=seed,
                    attempts=0,
                )

        try:
            return self._speak_with_retries(
                chunk=chunk, index=index, target=target, instruction=instruction,
                register=register, seed=seed, expected_wps=expected_wps,
            )
        except TTSError as first_error:
            first_message = str(first_error)

        # Split fallback. Long comma-separated runs (model names, SKUs, feature lists) make
        # Higgs run away or return 502 "no usable audio" on EVERY seed, so the retry ladder
        # cannot save it and one bad line used to cost the whole episode. The text is voiced
        # in pieces and joined, which is text-identical output. Two pieces covers most lines;
        # a 3- or 4-way split catches the long lists (sauce ep001 clip 61, 2026-12-09).
        variants = _split_variants(chunk)
        if not variants:
            raise TTSError(first_message)

        for parts in variants:
            staged: list[Clip] = []
            try:
                for part_index, part in enumerate(parts):
                    part_target = out_dir / f"{prefix}{index:03d}_part{part_index}.wav"
                    staged.append(
                        self._speak_with_retries(
                            chunk=part, index=index, target=part_target,
                            instruction=instruction, register=register,
                            seed=seed + 7919 * (part_index + 1), expected_wps=expected_wps,
                        )
                    )
                _concat_wavs([clip.path for clip in staged], target)
                duration = measure_duration(target)
                ok, reason = _duration_sane(duration, word_count(chunk), expected_wps)
                if not ok:
                    raise TTSError(f"split chunk {index} still insane: {reason}")
                return Clip(
                    text=chunk,
                    path=target,
                    duration_sec=round(duration, 3),
                    words=word_count(chunk),
                    register=register,
                    seed=seed,
                    attempts=config.TTS_ATTEMPTS + 1,
                )
            except TTSError:
                continue
            finally:
                for clip in staged:
                    try:
                        clip.path.unlink()
                    except OSError:
                        pass

        raise TTSError(first_message)

    def _service_alive(self) -> bool:
        """True when the shim answers and its backend is not reported down.

        A 500 for one stubborn line is not a dead backend - restarting the whole stack for
        it would cost two minutes and change nothing. Only a shim that has stopped
        answering, or one that says its backend is gone, is worth a restart.
        """
        status = self.health()
        if not status:
            return False
        if status.get("backend_ok") is False:
            return False
        return True

    def restart_service(self) -> str:
        """Restart the Higgs stack after the backend dies mid-run.

        Returns a one-line description of what happened, for the failure message. Never
        raises: a restart that cannot be performed must surface as the original TTS error
        plus this reason, not as an unrelated traceback in the middle of an episode.
        """
        script = Path(config.HIGGS_SERVICE_PY)
        if not script.is_file():
            return f"control script missing at {script}"
        try:
            proc = subprocess.run(
                [sys.executable, str(script), "restart"],
                capture_output=True, text=True, timeout=config.HIGGS_RESTART_WAIT_S,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return f"restart failed: {exc}"
        deadline = time.time() + config.HIGGS_RESTART_WAIT_S
        while time.time() < deadline:
            status = self.health()
            if status and status.get("backend_ok"):
                free = free_vram_mib()
                return (f"restarted (rc={proc.returncode}, free VRAM {free} MiB)"
                        if free is not None else f"restarted (rc={proc.returncode})")
            time.sleep(5)
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()[-1:] or [""]
        return f"restart rc={proc.returncode} but the shim never reported backend_ok: {detail[0][:160]}"

    def _speak_with_retries(
        self,
        *,
        chunk: str,
        index: int,
        target: Path,
        instruction: str,
        register: str,
        seed: int,
        expected_wps: float,
    ) -> Clip:
        words = word_count(chunk)
        last_error = "unknown"
        attempts = 0
        restarted = False

        while attempts < config.TTS_ATTEMPTS:
            attempts += 1
            attempt_seed = seed + (attempts - 1) * 1009
            try:
                self.speak(chunk, target, instruction=instruction, seed=attempt_seed)
                duration = measure_duration(target)
                ok, reason = _duration_sane(duration, words, expected_wps)
                if ok:
                    return Clip(
                        text=chunk,
                        path=target,
                        duration_sec=round(duration, 3),
                        words=words,
                        register=register,
                        seed=attempt_seed,
                        attempts=attempts,
                    )
                last_error = reason
            except TTSError as exc:
                last_error = str(exc)
                # One restart per chunk, and it does not consume an attempt: the retry
                # after a restart is the real test of whether the clip can be voiced.
                if (not restarted and config.HIGGS_AUTO_RESTART
                        and _DEAD_BACKEND_RE.search(last_error)
                        and not self._service_alive()):
                    restarted = True
                    reason = self.restart_service()
                    last_error = f"{last_error} | {reason}"
                    attempts -= 1
                    continue

            if attempts < config.TTS_ATTEMPTS:
                time.sleep(config.TTS_BACKOFF_SEC[min(attempts - 1, len(config.TTS_BACKOFF_SEC) - 1)])

        raise TTSError(
            f"could not voice chunk {index} after {attempts} attempts: {last_error}\n"
            f"  text: {chunk[:120]!r}"
        )


def _bisect_text(chunk: str) -> list[str] | None:
    """Split at the comma/space nearest the midpoint; None when too short."""
    text = chunk.strip()
    if word_count(text) < 6:
        return None
    mid = len(text) // 2
    window = text[max(0, mid - 60): mid + 60]
    candidates = [i for i, ch in enumerate(window) if ch in ",;:"]
    if candidates:
        cut = max(0, mid - 60) + min(candidates, key=lambda i: abs(i - min(60, mid)))
    else:
        spaces = [i for i in range(len(window)) if window[i] == " "]
        if not spaces:
            return None
        cut = max(0, mid - 60) + min(spaces, key=lambda i: abs(i - min(60, mid)))
    left, right = text[:cut].strip().rstrip(",;:"), text[cut:].strip(" ,;:")
    if word_count(left) < 3 or word_count(right) < 3:
        return None
    return [left, right]


def _split_evenly(chunk: str, parts: int) -> list[str] | None:
    """Split a comma-heavy list sentence into roughly equal pieces.

    A single bisect is not enough for a feature list ("PCI, MMU, Pre-GSP and GSP-RM boot,
    nvidia-smi and NVML, hwmon sensors, clocks, power, thermals, NVENC ..."): each half is
    still a 20-word list and Higgs keeps running away on it. The sauce ep001 run on
    2026-12-09 died at clip 61 of 68 on exactly that line, so the fallback climbs 2 -> 3 -> 4
    pieces until every piece voices at a sane length. Text is unchanged, only the seams move.
    """
    text = chunk.strip()
    if parts < 2:
        return None
    cuts: list[int] = []
    for i in range(1, parts):
        target = round(len(text) * i / parts)
        window_start = max(0, target - 80)
        window = text[window_start: target + 80]
        commas = [window_start + j for j, ch in enumerate(window) if ch in ",;:"]
        if commas:
            cut = min(commas, key=lambda c: abs(c - target))
        else:
            spaces = [window_start + j for j, ch in enumerate(window) if ch == " "]
            if not spaces:
                return None
            cut = min(spaces, key=lambda c: abs(c - target))
        if cuts and cut <= cuts[-1]:
            continue
        cuts.append(cut)
    if len(cuts) != parts - 1:
        return None
    pieces: list[str] = []
    previous = 0
    for cut in cuts + [len(text)]:
        piece = text[previous:cut].strip().strip(",;:").strip()
        previous = cut
        if not piece:
            return None
        pieces.append(piece)
    if any(word_count(piece) < 2 for piece in pieces):
        return None
    return pieces


def _split_variants(chunk: str) -> list[list[str]]:
    """Progressively finer fallbacks for a chunk the shim keeps running away on."""
    variants: list[list[str]] = []
    seen: set[tuple[str, ...]] = set()
    two = _bisect_text(chunk)
    if two:
        variants.append(two)
        seen.add(tuple(two))
    for parts in (3, 4):
        split = _split_evenly(chunk, parts)
        if split and tuple(split) not in seen:
            variants.append(split)
            seen.add(tuple(split))
    return variants


def _concat_wavs(paths: Sequence[Path], out: Path) -> None:
    """Join same-format mono/stereo WAVs into one file."""
    if not paths:
        raise TTSError("cannot concatenate an empty clip list")
    with wave.open(str(paths[0]), "rb") as first:
        params = first.getparams()
    out.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(out), "wb") as sink:
        sink.setparams(params)
        for path in paths:
            with wave.open(str(path), "rb") as src:
                if src.getparams()[:3] != params[:3]:
                    raise TTSError(f"clip format mismatch: {path}")
                sink.writeframes(src.readframes(src.getnframes()))


def _duration_sane(duration: float, words: int, wps: float) -> tuple[bool, str]:
    """Reject the shim's known runaway and truncated-output failures."""
    if words <= 0:
        return True, ""
    expected = words / max(wps, 0.5)
    if duration > expected * config.RUNAWAY_RATIO and duration > expected + config.RUNAWAY_MIN_SLACK_SEC:
        return False, f"runaway clip {duration:.1f}s (expected {expected:.1f}s)"
    if duration < expected * 0.3 and expected > 2.0:
        return False, f"truncated clip {duration:.1f}s (expected {expected:.1f}s)"
    return True, ""


def synthesise(
    text: str,
    register: str,
    out_dir: Path,
    *,
    prefix: str = "clip",
    progress: Callable[[int, int, Clip], None] | None = None,
) -> list[Clip]:
    """Convenience wrapper around a default ``HiggsVoice``."""
    voice = HiggsVoice()
    voice.ensure_ready()
    return voice.synthesise(text, register, out_dir, prefix=prefix, progress=progress)


def total_duration(clips: Sequence[Clip]) -> float:
    return round(sum(c.duration_sec for c in clips), 3)


def join_texts(clips: Iterable[Clip]) -> str:
    return " ".join(c.display_text for c in clips).strip()
