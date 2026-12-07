"""Locate the ffmpeg/ffprobe binaries once, for every process that needs them.

Why this exists: the pipeline shells out to bare `ffmpeg` / `ffprobe`, which
resolves through PATH. That works in Joe's interactive shell and silently fails
in anything else - a Task Scheduler entry, a WMI-detached launch, the Hermes
background terminal, or any service started without a login environment. The
symptom is `FileNotFoundError: [WinError 2] The system cannot find the file
specified` raised from `subprocess`, which reads like a missing dependency when
in fact the binary is installed and only PATH is wrong.

That exact failure killed the ep16 GPU lane at the first TTS verification:
`tts_client.duration()` -> `subprocess.check_output(["ffprobe", ...])`.

This module resolves the binaries in a fixed order and is safe to import from
anywhere:

1. `DRS_FFMPEG` / `DRS_FFPROBE` environment overrides (explicit wins).
2. A recorded absolute path in `cache/ffmpeg_path.json`, so a box that already
   resolved it never has to search again.
3. `shutil.which`, i.e. the ambient PATH.
4. Well-known install locations - WinGet's Gyan.FFmpeg package, Chocolatey,
   the System Breakers toolchain, and a scoop install.

If none of those resolve, `require()` raises a message naming every path that
was tried, instead of a bare WinError 2 from deep inside a subprocess call.

Usage: import it and use the names, never bare strings.

    from ffmpeg_tools import FFMPEG, FFPROBE
    subprocess.run([FFPROBE, "-v", "error", ...])
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RECORD = ROOT / "cache" / "ffmpeg_path.json"

_EXE = "ffmpeg.exe" if os.name == "nt" else "ffmpeg"
_EXE_PROBE = "ffprobe.exe" if os.name == "nt" else "ffprobe"

# Searched in order after PATH. Globbed because WinGet versions the package
# folder and the binary sits one level deeper inside it.
_GLOBS = (
    r"C:/Users/*/AppData/Local/Microsoft/WinGet/Packages/Gyan.FFmpeg*/**/bin/ffmpeg",
    r"C:/ProgramData/chocolatey/bin/ffmpeg.exe",
    r"C:/ProgramData/chocolatey/lib/ffmpeg*/tools/ffmpeg.exe",
    r"C:/Program Files/ffmpeg/bin/ffmpeg.exe",
    r"C:/tools/ffmpeg/bin/ffmpeg.exe",
    r"C:/Users/*/scoop/shims/ffmpeg.exe",
    r"F:/aaaaaVIBECODING/**/bin/ffmpeg.exe",
)


def _candidates(binary: str) -> list[Path]:
    out: list[Path] = []
    env = os.environ.get("DRS_FFMPEG" if binary == _EXE else "DRS_FFPROBE", "").strip()
    if env:
        out.append(Path(env))
    try:
        if RECORD.exists():
            data = json.loads(RECORD.read_text(encoding="utf-8"))
            saved = data.get(binary) or data.get("ffmpeg" if binary == _EXE else "ffprobe")
            if saved:
                out.append(Path(saved))
    except Exception:  # noqa: BLE001
        pass
    which = shutil.which(binary)
    if which:
        out.append(Path(which))
    for pattern in _GLOBS:
        try:
            out.extend(sorted(Path().glob(pattern)))
        except Exception:  # noqa: BLE001
            continue
    return out


def resolve(binary: str) -> Path | None:
    """First existing path for `binary`, recording the answer for next time."""
    for candidate in _candidates(binary):
        try:
            if candidate.exists():
                _record(binary, candidate)
                return candidate
        except OSError:
            continue
    return None


def _record(binary: str, path: Path) -> None:
    """Cache the resolution so a detached process needs no PATH at all."""
    try:
        data = json.loads(RECORD.read_text(encoding="utf-8")) if RECORD.exists() else {}
    except Exception:  # noqa: BLE001
        data = {}
    if data.get(binary) == str(path):
        return
    data[binary] = str(path)
    data["ffmpeg"] = data.get("ffmpeg") or (
        str(path) if binary == _EXE else data.get("ffmpeg"))
    if binary == _EXE_PROBE and "ffprobe" not in data:
        data["ffprobe"] = str(path)
    try:
        RECORD.parent.mkdir(parents=True, exist_ok=True)
        RECORD.write_text(json.dumps(data, indent=2), encoding="utf-8")
    except OSError:
        pass


def require(binary: str) -> str:
    found = resolve(binary)
    if not found:
        tried = os.environ.get("PATH", "")
        raise FileNotFoundError(
            f"could not locate {binary}. It is not on PATH and was not found in the "
            f"usual install locations.\nPATH was: {tried}\nSet DRS_FFMPEG / "
            f"DRS_FFPROBE to the absolute path, or install ffmpeg and add its bin "
            f"folder to the system PATH.")
    return str(found)


def ffmpeg() -> str:
    return require(_EXE)


def ffprobe() -> str:
    return require(_EXE_PROBE)


# Resolved at import so a module-level constant is enough at every call site.
FFMPEG = ffmpeg()
FFPROBE = ffprobe()


def run(args: list, **kwargs):
    """subprocess.run with a leading `ffmpeg` resolved from args[0]."""
    if args and str(args[0]) in ("ffmpeg", "ffprobe"):
        args = [ffmpeg() if args[0] == "ffmpeg" else ffprobe()] + list(args[1:])
    return subprocess.run([str(a) for a in args], **kwargs)


def check_output(args: list, **kwargs):
    if args and str(args[0]) in ("ffmpeg", "ffprobe"):
        args = [ffmpeg() if args[0] == "ffmpeg" else ffprobe()] + list(args[1:])
    return subprocess.check_output([str(a) for a in args], **kwargs)


def Popen(args: list, **kwargs):
    if args and str(args[0]) in ("ffmpeg", "ffprobe"):
        args = [ffmpeg() if args[0] == "ffmpeg" else ffprobe()] + list(args[1:])
    return subprocess.Popen([str(a) for a in args], **kwargs)


def doctor() -> dict:
    """Preflight evidence: what resolves, and does it actually run."""
    out = {}
    for name in ("ffmpeg", "ffprobe"):
        try:
            path = require(name)
        except FileNotFoundError as exc:
            out[name] = {"found": False, "error": str(exc).splitlines()[0]}
            continue
        version = ""
        try:
            proc = subprocess.run([path, "-version"], capture_output=True, text=True, timeout=30)
            version = (proc.stdout or "").splitlines()[0] if proc.returncode == 0 else ""
        except Exception as exc:  # noqa: BLE001
            version = f"failed to run: {exc}"
        out[name] = {"found": True, "path": path, "version": version}
    print(json.dumps(out, indent=2))
    return out


if __name__ == "__main__":
    info = doctor()
    sys.exit(0 if all(v.get("found") for v in info.values()) else 1)
