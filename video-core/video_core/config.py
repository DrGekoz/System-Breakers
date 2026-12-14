"""Shared paths, tunables and per-show register definitions for the GEKZ shows."""

from __future__ import annotations

import os
from pathlib import Path

# --------------------------------------------------------------------------- paths

SYSTEM_BREAKERS = Path(__file__).resolve().parents[2]
VIDEO_CORE = Path(__file__).resolve().parents[1]

# Use the full, ear-approved recording shared with Deleted Reddit Stories.
# No environment override: these shows must not silently select another speaker.
# Default narrator clone for every show (Joe, 2026-12-13): 28.9 s, mono, cut on word
# boundaries with a matching .txt transcript. The old 100 s stereo reference was
# re-encoded on every request and dominated TTS time.
DRS_VOICE_WAV = Path(os.environ.get("GEKZ_VOICE_REF")
                     or SYSTEM_BREAKERS / "voice_refs" / "gekz_default_30s.wav")

HIGGS_HOST = os.environ.get("HIGGS_HOST", "127.0.0.1")
HIGGS_PORT = int(os.environ.get("HIGGS_PORT", "8769"))
HIGGS_LAUNCH_HINT = (
    'Start it with:  cd "F:/aaaaaVIBECODING/HiggsTTS" && python higgs_service.py start'
)

# The control script for the Higgs stack lives beside System Breakers, not inside it.
# Used only to restart the stack after the backend dies mid-run; never to start a run
# that the preflight below would refuse.
HIGGS_SERVICE_PY = SYSTEM_BREAKERS.parent / "HiggsTTS" / "higgs_service.py"

# Free VRAM the voice stage insists on BEFORE it launches the backend. The 4B Q8_0 model
# needs ~5.1 GB plus kv-cache and the desktop baseline holds ~1.7 GB of the 8 GB card;
# below this floor the backend is killed mid-clip (WinError 10054 on 2026-12-07). 0 disables.
HIGGS_MIN_FREE_VRAM_MIB = int(os.environ.get("HIGGS_MIN_FREE_VRAM_MIB", "5000"))
# Restart the stack once when a chunk fails with a dead-backend signature, then resume.
HIGGS_AUTO_RESTART = os.environ.get("HIGGS_AUTO_RESTART", "1") not in ("", "0", "false", "False", "no")
HIGGS_RESTART_WAIT_S = float(os.environ.get("HIGGS_RESTART_WAIT_S", "300"))

# --------------------------------------------------------------------------- ai models

# Image gen (CLIProxyAPI Sunburst). Keys are read by the wrapper, never here.
IMAGE_MODEL = os.environ.get("GEKZ_IMAGE_MODEL", "gpt-image-2.5-sunburst")
IMAGE_QUALITY = os.environ.get("GEKZ_IMAGE_QUALITY", "max")
IMAGE_WRAPPER = Path.home() / ".hermes/scripts/rygel-imagegen.py"

# --------------------------------------------------------------------------- voice

# Deliberately generous: a clip longer than this multiple of its expected duration is
# treated as the known shim runaway failure and regenerated with a new seed.
RUNAWAY_RATIO = 2.5
RUNAWAY_MIN_SLACK_SEC = 2.5

# Words per second are MEASURED per register, not guessed. First readings from the live
# shim on a clean 15-word line: excited 2.45, sauce 2.67, iceberg 1.86. The spread is
# large enough to matter — at 1.86 wps a 3,500-word Iceberg script runs 31 minutes, not
# the 18-25 the show is specified at, so length targets are always derived from these.
REGISTER_WPS: dict[str, float] = {
    "excited": 2.45,
    "sauce": 2.67,
    "iceberg": 1.86,
}

WPS_DEFAULT = 2.4

TTS_MAX_CHARS = 220
TTS_ATTEMPTS = 3
TTS_BACKOFF_SEC = (2.0, 5.0, 10.0)

# Delivery registers.
#
# Identity first: every show uses the SAME instruction string. Varying emotion words per
# show made Higgs re-interpret the speaker and the voice drifted between clips and between
# shows - the "swapping voices" problem. Pacing and energy now come from the writing, and
# the TTS prompt only pins the voice down.
# Pacing and emphasis come from the script. Keep this instruction free of words
# mapped to Higgs control tags (including "measured", which maps to contemplation).
_IDENTITY_LOCK = "consistent voice identity, clear natural delivery"

REGISTERS: dict[str, str] = {
    "excited": _IDENTITY_LOCK,
    "sauce": _IDENTITY_LOCK,
    "iceberg": _IDENTITY_LOCK,
}

# --------------------------------------------------------------------------- video

VIDEO_W = 1920
VIDEO_H = 1080
VIDEO_FPS = 30
VIDEO_BITRATE = "12M"
AUDIO_BITRATE = "320k"

# Mix levels (dBFS) carried over from the existing pipelines.
MUSIC_DB = -19.5
SFX_DB = -15.0
NARRATION_TARGET_LUFS = -16.0


def words_for_minutes(minutes: float, register: str) -> int:
    """How many spoken words fill ``minutes`` at this register's measured rate."""
    wps = REGISTER_WPS.get(register, WPS_DEFAULT)
    return int(minutes * 60 * wps)


def minutes_for_words(words: int, register: str) -> float:
    wps = REGISTER_WPS.get(register, WPS_DEFAULT)
    return round(words / wps / 60.0, 2)


def show_dir(show: str) -> Path:
    """Return the configured folder for a show slug, creating nothing."""
    names = {
        "radio": "GEKZ Radio",
        "sauce": "The Sauce",
        "iceberg": "Iceberg Videos",
    }
    if show not in names:
        raise ValueError(f"unknown show {show!r}; expected one of {sorted(names)}")
    return SYSTEM_BREAKERS / names[show]
