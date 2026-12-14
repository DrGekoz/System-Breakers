"""Classify the audio inside a downloaded clip, and decide how to mix it.

Joe's rule, which this module exists to implement:

    a video is assumed to have music if it does not have speech

So every clip lands in exactly one of three states, and each state has a fixed
consequence for our music bed and our narration:

    silent                -> our music keeps playing, narration plays over the clip
    not silent, no speech -> clip has its own music; our bed fades out and the clip's
                             music is ducked to our normal music-bed level
    speech                -> narration is HELD; the clip gets its own beat

A classification failure is treated as speech, because the one outcome we must never
produce is our narrator talking across someone else's voice.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

CUDA_DLL_PREPENDED = False


def _prepend_nvidia_cuda_dlls() -> None:
    """ctranslate2 ships CUDA 12 DLLs inside nvidia-* wheels but never puts them on PATH.

    Without this, faster-whisper loads on ``cuda`` and then fails at ``transcribe()`` with
    "Library cublas64_12.dll is not found" and silently falls back to CPU. This machine's
    torch is CUDA 13, so the pip nvidia packages are the only source of the 12.x runtime.
    """
    global CUDA_DLL_PREPENDED
    if CUDA_DLL_PREPENDED:
        return
    try:
        import nvidia  # noqa: F401

        ns_file = getattr(nvidia, "__file__", None)
        if not ns_file:
            CUDA_DLL_PREPENDED = True
            return
        root = Path(ns_file).parent
    except Exception:  # noqa: BLE001
        CUDA_DLL_PREPENDED = True
        return

    parts = [str(p) for p in root.glob("*/bin") if p.is_dir()]
    if parts:
        os.environ["PATH"] = os.pathsep.join(parts) + os.pathsep + os.environ.get("PATH", "")
    CUDA_DLL_PREPENDED = True


# --------------------------------------------------------------------------- types


@dataclass(frozen=True)
class AudioClass:
    kind: str  # silent | music | speech
    mean_db: float
    peak_db: float
    speech_seconds: float
    reason: str = ""

    @property
    def has_speech(self) -> bool:
        return self.kind == "speech"

    @property
    def has_music(self) -> bool:
        return self.kind == "music"


@dataclass(frozen=True)
class MixPlan:
    """What the mixer must do for one clip's slot."""

    music: str  # "ours" | "clip"
    narration: str  # "over" | "held"

    @classmethod
    def for_class(cls, audio: AudioClass) -> "MixPlan":
        if audio.kind == "speech":
            return cls(music="clip", narration="held")
        if audio.kind == "music":
            return cls(music="clip", narration="over")
        return cls(music="ours", narration="over")


# --------------------------------------------------------------------------- measurement


def loudness(path: Path) -> tuple[float, float, bool]:
    """(mean_db, peak_db, has_audio_stream) via ffmpeg volumedetect."""
    path = Path(path)
    proc = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-nostats", "-i", str(path),
            "-af", "volumedetect", "-f", "null", "-",
        ],
        capture_output=True, text=True, timeout=300,
    )
    text = proc.stderr or ""
    has_audio = "Audio:" in text
    if not has_audio:
        return -91.0, -91.0, False

    def grab(label: str) -> float:
        import re

        m = re.search(rf"{label}:\s*(-?[\d.]+) dB", text)
        return float(m.group(1)) if m else -91.0

    return grab("mean_volume"), grab("max_volume"), True


def _speech_seconds(path: Path, process) -> float:
    total = 0.0
    segments, _info = process.transcribe(str(path), vad_filter=True, language="en")
    for seg in segments:
        if getattr(seg, "no_speech_prob", 0.0) > 0.75:
            continue
        text = (seg.text or "").strip()
        if len(text) < 2:
            continue
        total += max(0.0, float(seg.end) - float(seg.start))
    return total


_WHISPER = None


def _whisper():
    global _WHISPER
    if _WHISPER is None:
        _prepend_nvidia_cuda_dlls()
        from faster_whisper import WhisperModel

        try:
            _WHISPER = WhisperModel("base", device="cuda", compute_type="float16")
        except Exception:  # noqa: BLE001
            _WHISPER = WhisperModel("base", device="cpu", compute_type="int8")
    return _WHISPER


# --------------------------------------------------------------------------- classifier


SILENT_DB = -50.0
SPEECH_MIN_SECONDS = 0.35
SPEECH_MIN_FRACTION = 0.02


class ClipAudioClassifier:
    """Cached, fail-safe classification of clip audio."""

    def __init__(self, cache_path: Path | None = None, enabled: bool = True) -> None:
        self.cache_path = Path(
            cache_path
            or Path("C:/Users/josep/AppData/Local/hermes/cache/scratch/gekz_audio_class.json")
        )
        self.enabled = enabled
        self._cache: dict[str, dict] = {}
        if self.cache_path.is_file():
            try:
                self._cache = json.loads(self.cache_path.read_text())
            except json.JSONDecodeError:
                self._cache = {}

    def _key(self, path: Path) -> str:
        st = path.stat()
        return f"{path.name}:{st.st_size}:{int(st.st_mtime)}"

    def classify(self, path: Path, duration: float | None = None) -> AudioClass:
        path = Path(path)
        if not self.enabled:
            return AudioClass("speech", 0.0, 0.0, 0.0, "classifier disabled - assuming speech")

        key = self._key(path)
        if key in self._cache:
            c = self._cache[key]
            return AudioClass(**c)

        try:
            mean_db, peak_db, has_audio = loudness(path)
            if not has_audio or mean_db < SILENT_DB:
                result = AudioClass("silent", mean_db, peak_db, 0.0, "no audible audio")
            else:
                dur = duration or _duration(path)
                speech = _speech_seconds(path, _whisper())
                if speech >= max(SPEECH_MIN_SECONDS, dur * SPEECH_MIN_FRACTION):
                    result = AudioClass("speech", mean_db, peak_db, speech,
                                        f"{speech:.2f}s of speech")
                else:
                    result = AudioClass("music", mean_db, peak_db, 0.0,
                                        "audible, no speech - treating as music")
        except Exception as exc:  # noqa: BLE001
            result = AudioClass("speech", 0.0, 0.0, 0.0, f"classification failed: {exc}")

        self._cache[key] = {
            "kind": result.kind,
            "mean_db": result.mean_db,
            "peak_db": result.peak_db,
            "speech_seconds": result.speech_seconds,
            "reason": result.reason,
        }
        self._save()
        return result

    def plan(self, path: Path, duration: float | None = None) -> MixPlan:
        return MixPlan.for_class(self.classify(path, duration))

    def _save(self) -> None:
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self.cache_path.write_text(json.dumps(self._cache, indent=2))
        except OSError:
            pass


def _duration(path: Path) -> float:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True, timeout=60,
    )
    try:
        return float(proc.stdout.strip())
    except (TypeError, ValueError):
        return 0.0


def classify_folder(folder: Path) -> dict[str, AudioClass]:
    classifier = ClipAudioClassifier()
    out: dict[str, AudioClass] = {}
    for path in sorted(Path(folder).glob("*")):
        if path.suffix.lower() in {".mp4", ".mov", ".webm", ".m4v", ".mkv"}:
            out[path.name] = classifier.classify(path)
    return out


if __name__ == "__main__":  # pragma: no cover - manual debugging entry
    target = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(".")
    for name, cls in classify_folder(target).items():
        print(f"{name:48s} {cls.kind:7s} mean={cls.mean_db:6.1f} speech={cls.speech_seconds:5.2f}s  {cls.reason}")
