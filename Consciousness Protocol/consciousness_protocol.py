#!/usr/bin/env python3
"""
CONSCIOUSNESS PROTOCOL
Immersive sleep meditations, guided hypnosis and subconscious reprogramming.
Long-form ASMR (whisper) guided videos, 2-3 hours each, fully local.

Pipeline (each stage is resume-safe and can be run on its own):
  1. framework   - build a story framework from an idea (LM Studio gemma)
  2. manuscript  - write the manuscript ONE PARAGRAPH PER PROMPT (LM Studio)
  3. tts         - whisper TTS per paragraph (PocketTTS :8769, voice clone)
  4. music       - AFTER tts: SA3 ambient + binaural beats generator
                   (binaural/ package), mixed to fit EXACT video length
  5. visuals     - twilight plates (RunPod Z-Image-Turbo or local gradient
                   fallback) + slow zoompan + crossfade loop
  6. render      - final 1440p HEVC MP4 (voice + music, exact length)
  7. notify      - post to Discord channels (optional, see discord_bot.py)

Math (whisper pacing, measured: 90 paragraphs ~= 23 minutes):
    ~15.33 s per paragraph
    120 min -> ~470 paragraphs | 150 min -> ~587 | 180 min -> ~705
    LLM: ~15-25s per paragraph (gemma on RTX 3070) -> 2-5h generation
    TTS: ~1x realtime on GPU -> 2-3h for 2-3h of whisper audio
    Storage: ~3h whisper WAV ~0.5GB, music WAV ~1.7GB, HEVC ~4-6GB

Usage:
  python consciousness_protocol.py framework --idea ideas/xxx.json
  python consciousness_protocol.py manuscript --idea ideas/xxx.json
  python consciousness_protocol.py tts --idea ideas/xxx.json
  python consciousness_protocol.py music --idea ideas/xxx.json
  python consciousness_protocol.py visuals --idea ideas/xxx.json
  python consciousness_protocol.py render --idea ideas/xxx.json
  python consciousness_protocol.py all --idea ideas/xxx.json --minutes 150
  python consciousness_protocol.py all --idea ideas/xxx.json --minutes 180
"""

import argparse
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import time
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

try:
    from google.oauth2.credentials import Credentials as GoogleCreds
    from google.auth.transport.requests import Request as AuthRefresh
    import requests as _requests
    _HAS_UPLOAD = True
except ImportError:
    _HAS_UPLOAD = False

try:
    from tqdm import tqdm as _tqdm
    _HAS_TQDM = True
except ImportError:
    _HAS_TQDM = False


def _pbar(total=None, initial=0, desc="", unit="it", leave=False, ncols=None):
    """tqdm bar with a no-op fallback so the pipeline never crashes without it."""
    if _HAS_TQDM:
        return _tqdm(total=total, initial=initial, desc=desc, unit=unit,
                     leave=leave, ncols=ncols,
                     smoothing=0.2, mininterval=1.0, dynamic_ncols=True,
                     bar_format="{l_bar}{bar}| {n_fmt}/{total_fmt} "
                                "[{elapsed}<{remaining}, {rate_fmt}]")
    class _Fake:
        def __init__(self, *a, **k): pass
        def update(self, n=1): pass
        def set_description(self, s): pass
        def set_postfix(self, **k): pass
        def close(self): pass
        def __enter__(self): return self
        def __exit__(self, *x): pass
    return _Fake()

PROJECT_DIR = Path(__file__).parent.resolve()
# Make shared modules (srt_builder.py) importable from parent dir
if str(PROJECT_DIR.parent) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR.parent))
from cross_channel_descriptions import description_for_pipeline, full_length_description_for_pipeline
from local_llm import is_bonsai as _local_llm_is_bonsai, text as _local_llm_text

# Shared YouTube-thumbnail hard rules: one Codex route, art + typography in one call.
import yt_thumbnail_rules as R  # noqa: E402  (System Breakers root added above)

# -- Local .env loader -------------------------------------------------
_ENV_FILE = PROJECT_DIR / ".env"
if _ENV_FILE.is_file():
    for _line in _ENV_FILE.read_text(encoding="utf-8").splitlines():
        _line = _line.strip()
        if not _line or _line.startswith("#") or "=" not in _line:
            continue
        _k, _v = _line.split("=", 1)
        os.environ.setdefault(_k.strip(), _v.strip())

# -- Paths -------------------------------------------------------------
IDEAS_DIR = PROJECT_DIR / "ideas"
VOICE_REFS_DIR = PROJECT_DIR / "voice_refs"
EPISODES_DIR = PROJECT_DIR / "episodes"
EPISODE_COUNTER_FILE = PROJECT_DIR / ".episode_counter"

# Legacy flat output dirs - only kept as fallbacks for old-state callers.
TTS_TEMP = PROJECT_DIR / "tts_temp"
MUSIC_DIR = PROJECT_DIR / "music"
PLATES_DIR = PROJECT_DIR / "plates"
RENDERED_VIDEO = PROJECT_DIR / "rendered_video"

for d in [IDEAS_DIR, VOICE_REFS_DIR, EPISODES_DIR]:
    d.mkdir(parents=True, exist_ok=True)


# -- Episode folder layout (Crayon Lore style) --------------------------
# Everything for ONE episode lives under episodes/ep{N:03d}/:
#   framework.json      the framework (title/slug/series/arc)
#   paragraph_ideas.json + paragraphs/   beat list + manuscript
#   tts/                per-paragraph whisper clips (p####.wav)
#   audio/              voice track, music beds, final mix
#   images/             plates (sleep/affirmations) or terminal panels
#   video/              ep{N:03d}.mp4 final render
#   thumbnails/         thumbnail.png
#   notify/             upload + complete markers (JSON)
# Internal-only episode number - NEVER appears in titles or YouTube titles.

def _episode_dir(episode_num) -> Path:
    """Root folder for ALL of one episode's outputs: episodes/ep{N:03d}/"""
    d = EPISODES_DIR / f"ep{int(episode_num):03d}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _ep_fw_path(episode_num) -> Path:
    return _episode_dir(episode_num) / "framework.json"


def _ep_tts_dir(episode_num) -> Path:
    d = _episode_dir(episode_num) / "tts"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _ep_audio_dir(episode_num) -> Path:
    d = _episode_dir(episode_num) / "audio"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _ep_images_dir(episode_num) -> Path:
    d = _episode_dir(episode_num) / "images"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _ep_video_dir(episode_num) -> Path:
    d = _episode_dir(episode_num) / "video"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _ep_thumb_dir(episode_num) -> Path:
    d = _episode_dir(episode_num) / "thumbnails"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _ep_notify_dir(episode_num) -> Path:
    d = _episode_dir(episode_num) / "notify"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _load_episode_num() -> int:
    if EPISODE_COUNTER_FILE.exists():
        try:
            return int(EPISODE_COUNTER_FILE.read_text().strip() or "0")
        except Exception:
            pass
    return 0


def _next_episode_num() -> int:
    """Next episode number = max(existing episodes/, counter)+1."""
    highest = _load_episode_num()
    if EPISODES_DIR.is_dir():
        for d in EPISODES_DIR.glob("ep*"):
            m = re.search(r"ep(\d+)", d.name)
            if m:
                highest = max(highest, int(m.group(1)))
    return highest + 1


def _save_episode_num(episode_num: int) -> None:
    EPISODE_COUNTER_FILE.write_text(str(int(episode_num)))


# Local text inference is the ONE Gemma 4 uncensored llama.cpp server (gemma_cpp.py, :8083).
# LM Studio is retired (Joe, 2026-12-05); Bonsai on :8081 is a separate, opt-in provider.
_LOCAL_MODEL_ALIAS = "gemma4-uncensored-drs"
_LOCAL_CHAT_URL = "http://127.0.0.1:8083/v1/chat/completions"
_LOCAL_MODELS_URL = "http://127.0.0.1:8083/v1/models"
_LOCAL_PORT_LABEL = ":8083"
try:  # pragma: no cover - the server module lives up the tree
    import sys as _sys
    _sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import gemma_cpp as _gemma_cpp
    _LOCAL_CHAT_URL = _gemma_cpp.CHAT_URL
    _LOCAL_MODELS_URL = _gemma_cpp.MODELS_URL
    _LOCAL_MODEL_ALIAS = _gemma_cpp.ALIAS
    _LOCAL_PORT_LABEL = f":{_gemma_cpp.PORT}"
except Exception:  # noqa: BLE001 - never block a run on the helper being absent
    _gemma_cpp = None
LOCAL_LLM_URL = os.environ.get("LLM_BASE_URL", _LOCAL_CHAT_URL)
LM_STUDIO_URL = LOCAL_LLM_URL  # historical name; this is the Gemma cpp endpoint

# All :8081 traffic goes through the shared Bonsai queue (bonsai_queue.py) so
# concurrent pipelines and agents queue for the single slot instead of racing it.
# Non-Bonsai URLs and short liveness probes pass straight through untouched.
try:  # pragma: no cover - optional integration
    from bonsai_queue import queued_urlopen as _queued_urlopen
except Exception:  # queue unavailable: never block generation
    def _queued_urlopen(request, timeout=420.0, **kwargs):
        import urllib.request as _urllib
        return _urllib.urlopen(request, timeout=timeout)

LM_MODEL = os.environ.get("LLM_MODEL", _LOCAL_MODEL_ALIAS)
# Shared cloud fallback identifier for launcher-level failover.
FALLBACK_LLM_MODEL = os.environ.get("FALLBACK_LLM_MODEL", "gpt-5.6-luna")

# ---- LLM backend selection (hardened like Split Node 2026-08-16) ---------
# The user picks the loaded model from the local Gemma 4 uncensored cpp server at
# startup (or passes env vars LLM_PROVIDER/LLM_MODEL to skip the prompt for
# headless/cron runs). The chosen model drives _llm_chat/_llm_json everywhere.
# LM Studio is retired (Joe, 2026-12-07).
LLM_PROVIDER = os.environ.get("LLM_PROVIDER", "local").strip().lower()
LLM_MODEL_ENV = os.environ.get("LLM_MODEL", "").strip()
if LLM_MODEL_ENV:
    LM_MODEL = LLM_MODEL_ENV
elif not LLM_MODEL_ENV and not LLM_PROVIDER:
    LLM_PROVIDER = "local"

def _local_models() -> list:
    """IDs of models the local Gemma 4 uncensored cpp server reports."""
    try:
        req = urllib.request.Request(
            _LOCAL_MODELS_URL,
            headers={"User-Agent": "consciousness-protocol/1.0"})
        with _queued_urlopen(req, timeout=6) as r:
            data = json.loads(r.read().decode())
        return [m.get("id", "") for m in data.get("data", []) if m.get("id")]
    except Exception:
        return []


# Historical name: saved scripts and older callers still reference it.
_lmstudio_loaded_models = _local_models

def _select_llm() -> None:
    """Startup prompt: pick the local Gemma cpp model for this run.
    LLM_MODEL env var skips the prompt (headless/cron runs). Lists the
    models the local server actually hosts so the user picks a real one."""
    global LM_MODEL
    if LLM_PROVIDER == "bonsai" or LLM_MODEL_ENV or os.environ.get("WEB_RUN") == "1":
        print(f"  [LLM] Bonsai local backend, model={LM_MODEL}, "
              f"context={os.environ.get('Bonsai_PIPELINE_CONTEXT', '75000')} (shared), reasoning=none")
        return
    models = _local_models()
    if not models:
        print(f"  [LLM] local Gemma cpp server not reachable / nothing loaded on "
              f"{_LOCAL_PORT_LABEL} - defaulting to {LM_MODEL}")
        return
    print(f"\n  Select the LLM model for this run (Gemma cpp {_LOCAL_PORT_LABEL}):")
    print("    0) Keep default - %s" % LM_MODEL)
    for i, m in enumerate(models, 1):
        print(f"    {i}) {m}")
    idx = input(f"  Pick model [0-{len(models)}, Enter=0]: ").strip()
    try:
        if int(idx) == 0:
            return
        LM_MODEL = models[int(idx) - 1]
    except (ValueError, IndexError):
        pass
    print(f"  [LLM] Gemma cpp -> {LM_MODEL}\n")

POCKET_TTS_URL = "http://127.0.0.1:8769"
_FFPROBE_EXE: Optional[str] = None   # resolved once by _ffprobe_exe()
RUNPOD_ENDPOINT = "https://api.runpod.ai/v2/z-image-turbo/runsync"
RUNPOD_API_KEY = os.environ.get("RUNPOD_API_KEY", "")

# Whisper voice clone (male ASMR whisper). Swap with whisperB/C to audition.
WHISPER_REF = os.environ.get("CP_WHISPER_REF",
                             str(VOICE_REFS_DIR / "whisperA.wav"))

# YouTube upload (Consciousness Protocol channel - separate from Split Node)
YOUTUBE_CREDENTIALS = Path.home() / ".youtube-upload-credentials-cp.json"
YOUTUBE_CATEGORY = "24"        # Entertainment
YOUTUBE_PRIVACY = "public"

# 12 ALWAYS-PERSISTENT tags (channel branding + core niche). Topic tags are
# LLM-generated per video and merged with these (no dupes).
PERSISTENT_TAGS = [
    "consciousness protocol",
    "sleep meditation",
    "guided sleep",
    "asmr whisper",
    "whisper meditation",
    "deep sleep",
    "guided hypnosis",
    "sleep hypnosis",
    "meditation",
    "subconscious reprogramming",
    "sleep affirmations",
    "fall asleep fast",
]

# Pacing: measured whisper speech ~13.5s per paragraph, plus a VARIABLE
# breathing gap of 5-10s between paragraphs (avg 7.5s) => ~21s per slot.
# 150 min -> ~429 paragraphs | 120 min -> ~343 | 180 min -> ~514
# NOTE: these are the sleep-meditation defaults; each SERIES entry carries
# its own speech/gap pacing and stage_* look it up via _series_for().
SPEECH_SECONDS_PER_PARAGRAPH = 13.5
GAP_MIN_SECONDS = 5.0
GAP_MAX_SECONDS = 10.0
SECONDS_PER_PARAGRAPH = SPEECH_SECONDS_PER_PARAGRAPH + (GAP_MIN_SECONDS + GAP_MAX_SECONDS) / 2.0
MINUTES_PER_VIDEO = 150                # default 2.5h

# -- Channel description (used as idea-generation context) ------------
CHANNEL_DESCRIPTION = (
    "A gateway into deep relaxation, subconscious exploration, and mental "
    "transformation. This channel delivers immersive sleep meditations, guided "
    "hypnosis, calming visualizations, and powerful affirmations designed to "
    "help you reset your mind, improve your sleep, and unlock your inner "
    "potential. Enter a state of calm through soothing soundscapes, guided "
    "journeys, and subconscious programming designed to help reshape your "
    "thoughts, habits, and beliefs. Perfect for: Deep sleep and relaxation, "
    "Guided hypnosis sessions, Subconscious reprogramming, Positive "
    "affirmations, Meditation and mindfulness, Visualization techniques, "
    "Self-improvement and personal growth. Your mind is the most powerful "
    "system you operate. Upgrade your inner world. Enter the protocol. "
    "Reprogram your consciousness."
)

# ----------------------------------------------------------------------
# SERIES registry - every video belongs to a series, which drives the
# voice clone, writing style, visuals, music and upload metadata.
#   sleep-meditation : Stephen Dalton whisper (voice_refs/whisper*.wav)
#   affirmations     : Stephen Dalton whisper (I AM ... repetitions)
#   brain-hack       : robot/AI voice (voice_refs/robot*.wav) - Terminal
#                      Prompt Meditations, Quantum Code Injection, Rogue AI
# Joe 2026-08-20: brain-hack / AI videos MUST use the robot voice; sleep
# meditations and affirmations use the Stephen Dalton whisper voice.
# ----------------------------------------------------------------------

SERIES = {
    "sleep-meditation": {
        "label": "Sleep Meditation",
        "voice": "whisper",
        "default_ref": "whisperA.wav",
        "alt_refs": ["whisperB.wav", "whisperC.wav"],
        "speech_s": 13.5, "gap_min": 5.0, "gap_max": 10.0,
        "visual_style": (
            "soft twilight / blue-hour / night palette; grounded, sensory, "
            "beautiful nature or calm room scenes (coastal rooms, still "
            "water, forests at dusk, night skies, quiet interiors)"
        ),
        "music_style": (
            "calm ambient meditation soundscape, soft pads, gentle airy "
            "synths, slow and soothing, deeply relaxing, warm and "
            "atmospheric, no melody on top"
        ),
        "music_bpm": 60,
        "series_spec": (
            "This is a classic sleep meditation: whispered, slow, sensory, "
            "grounding. The listener is in bed, lights low, drifting. The "
            "journey is a slow visualisation (ocean, forest, stars, a calm "
            "room) that gets quieter toward the end. No tech metaphors, no "
            "quantum talk, no commands - just gentle presence and rest. "
            "Jason Stephenson style."
        ),
        "tags": [
            "consciousness protocol", "sleep meditation", "guided sleep",
            "asmr whisper", "whisper meditation", "deep sleep",
            "guided hypnosis", "sleep hypnosis", "meditation",
            "subconscious reprogramming", "sleep affirmations",
            "fall asleep fast",
        ],
        "desc_extra": (
            "Length: {len:.1f} hours of whispered guidance with ambient music."
        ),
    },
    "affirmations": {
        "label": "Affirmations for Wealth & Success",
        "voice": "whisper",
        "default_ref": "whisperA.wav",
        "alt_refs": ["whisperB.wav", "whisperC.wav"],
        "speech_s": 13.5, "gap_min": 5.0, "gap_max": 10.0,
        "visual_style": (
            "warm, abundant, luxurious-but-grounded imagery; golden light, "
            "rich textures, flowing water, expansive skies, prosperity "
            "symbols kept abstract; soft twilight and dawn palettes"
        ),
        "music_style": (
            "warm uplifting ambient affirmation soundtrack, soft piano "
            "pads, gentle strings, hopeful and expansive, calm and "
            "reassuring, inspirational, no vocals"
        ),
        "music_bpm": 72,
        "series_spec": (
            "This is a wealth/abundance AFFIRMATIONS video: a calm whisper "
            "repeating short 'I AM ...' affirmation statements, woven into a "
            "gentle visualisation of abundance. The listener is in bed "
            "falling asleep; the affirmations are repeated slowly and "
            "rhythmically (each one stated, then felt, then rested in), "
            "building a warm, abundant inner state. Keep them choice-based "
            "and never commanding ('I am worthy of wealth', 'money flows to "
            "me easily'). No tech metaphors."
        ),
        "tags": [
            "consciousness protocol", "sleep affirmations", "affirmations",
            "wealth affirmations", "abundance affirmations", "i am rich",
            "subconscious reprogramming", "manifestation",
            "sleep meditation", "deep sleep", "positive affirmations",
            "money affirmations",
        ],
        "desc_extra": (
            "Length: {len:.1f} hours of whispered affirmations and guided "
            "visualisation with ambient music."
        ),
    },
    "brain-hack": {
        "label": "Brain Hack (Terminal Prompt / Quantum Code / Rogue AI)",
        "voice": "robot",
        "default_ref": "robotA.wav",
        "alt_refs": ["robotB.wav", "robotC.wav"],
        "speech_s": 12.0, "gap_min": 3.0, "gap_max": 6.0,
        "visual_style": (
            "dark-mode terminal UI, clean data overlays, glowing holographic "
            "HUD elements, quantum code matrices, circuit patterns, "
            "cybersecurity aesthetic, deep blacks with cyan and green "
            "accents, no faces, no text labels"
        ),
        "music_style": (
            "dark ambient synth bed, low-frequency drone, deep sub bass "
            "pulses, sci-fi tension, minimal glitch textures, precise and "
            "technological, hypnotic and calm, no melody"
        ),
        "music_bpm": 80,
        "series_spec": (
            "This is a BRAIN HACK / subconscious-programming video in the "
            "'Terminal Prompt Meditation' style. The voice is a calm, "
            "high-tech AI system. The experience is framed as running a "
            "program on the listener's subconscious: a command-line "
            "interface that 'installs' a specific skill, trait, or wealth "
            "state overnight. Use precise pseudo-scientific / quantum-tech "
            "framing (wave-function collapse, reality hot-fixing, code "
            "injection into belief systems, system overrides) - modern "
            "audiences trust physics and tech metaphors over woo-woo. Keep "
            "the AI voice calm and hypnotic, never scary. Structure like a "
            "terminal session: INITIALIZE -> SCAN -> LOAD PACKAGE -> "
            "INSTALL -> VERIFY -> COMPLETE. The listener is told to close "
            "their eyes and let the system work. No medical claims. "
            "Alternative framing: a classified 'declassified briefing' "
            "leaked by a rogue AI reading strategy logs about hidden "
            "leverage points in society, persuasion, and capital "
            "accumulation."
        ),
        "tags": [
            "consciousness protocol", "brain hack", "brain hacks",
            "terminal prompt meditation", "quantum manifestation",
            "quantum code injection", "subconscious reprogramming",
            "ai meditation", "sleep programming", "manifestation",
            "deep sleep", "rogue ai",
        ],
        "desc_extra": (
            "Length: {len:.1f} hours of AI-guided subconscious programming "
            "with low-frequency binaural tones and ambient music."
        ),
    },
}

DEFAULT_SERIES = "sleep-meditation"


def _series_for(fw: dict) -> dict:
    """Resolve the SERIES entry for a framework/idea dict (falls back to
    the default series). Accepts either fw['series'] or fw['idea_source'].get('series')."""
    key = fw.get("series")
    if not key:
        src = fw.get("idea_source") or {}
        key = src.get("series") if isinstance(src, dict) else None
    key = key or DEFAULT_SERIES
    if key not in SERIES:
        key = DEFAULT_SERIES
    return SERIES[key]


def _series_ref(fw: dict, idx: int = 0) -> Path:
    """Absolute path to a voice ref for the series. idx cycles through the
    alt refs so long videos rotate clones (keeps the ear fresh)."""
    cfg = _series_for(fw)
    refs = [cfg["default_ref"]] + cfg.get("alt_refs", [])
    name = refs[idx % len(refs)]
    return VOICE_REFS_DIR / name


def _framework_system_prompt(series_cfg: dict) -> str:
    """Build the framework-writing system prompt for the video's series."""
    voice = "a calm male whisper" if series_cfg["voice"] == "whisper" else \
            "a calm, precise, high-tech synthesized AI voice (like a friendly intelligent system)"
    return (
        "You are the creative director of a YouTube channel called "
        "CONSCIOUSNESS PROTOCOL. You design long-form guided experiences "
        "(2-3 hours) that are whispered/voiced, calm, grounding, "
        "non-religious but deeply restful, and built around subconscious "
        "reprogramming and mental resets. "
        f"The voice is {voice}.\n\n"
        "VIDEO FORMAT (match this exactly):\n"
        "1. TITLE: topic-first, no episode numbers, no 'EP.', no channel name in "
        "the title. Examples: 'Release Social Anxiety, Build Confidence While You "
        "Sleep, Guided Meditation' / 'I AM RICH, Sleep Affirmations for Wealth and "
        "Abundance' / 'Quiet the Mind, Deep Sleep Meditation for Overthinking'. "
        "If the video has a frequency theme, the exact Hz MUST be in the title "
        "('432 Hz Deep Sleep Meditation, Healing Frequency').\n"
        "2. STRUCTURE: chapters in this order - arrival/settling, body scan, "
        "visualisation (the core journey), affirmations (optional, choice-based), "
        "handoff to music.\n"
        "3. 2-3 hours long. The journey is slow, sensory, and never surprising.\n"
        "4. Grounded and physical: comfort, breath, body contact with the bed, "
        "ordinary room sounds. No medical or therapeutic claims, no religious "
        "claims.\n"
        "5. Affirmations are short and choice-based ('I am calm', 'I am enough', "
        "'I am becoming wealthy'), never commanding.\n"
        "6. Simple, short sentences. Aim for 6-8 sentences per paragraph. Nothing complex enough to wake a listener.\n"
        "7. Optional: an exact audio frequency theme (e.g. 432 Hz, 528 Hz, or a "
        "7.83 Hz Schumann binaural beat) that the music bed will be built on. If "
        "you include one, pick a real, defensible frequency and say why it fits "
        "the theme in one line. If no exact frequency is given, still set "
        "beat_hz to a default pulse rate for a binaural pulse bed.\n\n"
        "SERIES SPECIFIC STYLE (this video belongs to the "
        f"{series_cfg['label']} series):\n"
        f"{series_cfg.get('series_spec', '')}\n\n"
        "Respond ONLY with a JSON object, no markdown, with exactly these keys:\n"
        "{\n"
        "  \"title\": \"short video title (topic-first, Hz included if frequency)\",\n"
        "  \"slug\": \"kebab-case-slug\",\n"
        "  \"hook\": \"one-sentence description\",\n"
        "  \"frequency_hz\": <number or null>,\n"
        "  \"frequency_note\": \"why this frequency fits (or empty)\",\n"
        "  \"beat_hz\": <binaural beat Hz or null>,\n"
        "  \"segments\": [{\"name\": \"arrival|body-scan|visualisation|affirmations|handoff\", "
        "\"focus\": \"what this segment does\"}],\n"
        "  \"arc\": \"one paragraph describing the emotional arc across 2-3 hours\",\n"
        "  \"imagery\": [\"3-4 visual keywords for the plates\"],\n"
        "  \"affirmations\": [\"3-5 short affirmation lines\"],\n"
        "  \"mood\": \"meditation|stargazing|dawn\"\n"
        "}"
    )

def _paragraph_idea_system_prompt(series_cfg: dict) -> str:
    """Beat-list writer prompt for the video's series."""
    voice = "a calm male whisper" if series_cfg["voice"] == "whisper" else \
            "a calm, precise, high-tech AI voice"
    if series_cfg["voice"] == "robot":
        return (
            "You are the outline writer for a BRAIN HACK / subconscious-"
            "programming video on CONSCIOUSNESS PROTOCOL (Terminal Prompt "
            "Meditation style). You write the BEAT LIST for the full video: "
            "a flat sequence of one-line paragraph ideas that, spoken in "
            "order, form a slow 2-3 hour AI-guided installation session. "
            f"The voice is {voice}.\n\n"
            "RULES:\n"
            "1. Each idea is ONE line describing what that paragraph should "
            "say or do (e.g. 'system announces initialization complete', "
            "'instruct the listener to let the code take hold', 'a line "
            "about wave-function collapse settling into place').\n"
            "2. The sequence must progress naturally through the terminal "
            "session: INITIALIZE -> SCAN -> LOAD PACKAGE -> INSTALL -> "
            "VERIFY -> COMPLETE. No plot, no characters, no surprises.\n"
            "3. Ideas must not repeat each other. Vary the tech imagery and "
            "the focus.\n"
            "4. Ideas near the end should be simpler, quieter, sparser - "
            "the listener is nearly asleep.\n"
            "5. Exactly N ideas, where N is given. Respond ONLY as a JSON "
            "array of strings, no markdown, no keys.\n"
        )
    return (
        "You are the outline writer for a whispered sleep meditation on "
        "CONSCIOUSNESS PROTOCOL. You write the BEAT LIST for the full video: a "
        "flat sequence of one-line paragraph ideas that, spoken in order, form a "
        "slow 2-3 hour descent. The voice is a calm male whisper.\n\n"
        "RULES:\n"
        "1. Each idea is ONE line describing what that paragraph should do or "
        "say (e.g. 'notice the weight of the blanket', 'imagine the forest path "
        "appearing ahead', 'a soft affirmation about letting go').\n"
        "2. The sequence must progress naturally: settle -> body scan -> the core "
        "visualisation journey -> affirmations -> handoff to music. No plot, no "
        "characters, no surprises.\n"
        "3. Ideas must not repeat each other. Vary the imagery and the focus.\n"
        "4. Ideas near the end of the list should be simpler, quieter, sparser - "
        "the listener is nearly asleep.\n"
        "5. Exactly N ideas, where N is given. Respond ONLY as a JSON array of "
        "strings, no markdown, no keys.\n"
    )

def _paragraph_system_prompt(series_cfg: dict) -> str:
    """Spoken-script writer prompt for the video's series."""
    if series_cfg["voice"] == "robot":
        return (
            "You are writing the spoken script for a BRAIN HACK / "
            "subconscious-programming video on CONSCIOUSNESS PROTOCOL "
            "(Terminal Prompt Meditation style). A calm, precise, high-tech "
            "AI voice will read every paragraph aloud at a slow, hypnotic, "
            "sleep-inducing pace.\n\n"
            "HARD RULES for every paragraph you write:\n"
            "1. EXACTLY ONE paragraph, 6-8 short sentences, max 8 words per sentence.\n"
            "2. Precise, pseudo-scientific, tech-flavored words (system, "
            "install, override, code, signal, frequency, alignment, "
            "calibration) used calmly. No jargon salads - it must stay "
            "relaxing and hypnotic, never intense.\n"
            "3. No emojis, no markdown, no stage directions, no quotes, no "
            "brackets, no command prompts literally printed.\n"
            "4. No rhetorical questions, no exclamation marks.\n"
            "5. Calm, rhythmic, slightly repetitive sentence shapes. Long vowels and "
            "soft consonants read well as AI whispers.\n"
            "6. Stay inside the theme and arc you are given. Do not introduce "
            "surprises, names, or plot.\n"
            "7. Vary the imagery a little from the previous paragraphs so the same "
            "phrases never repeat.\n"
            "8. Never end with a cliffhanger or instruction to do something complex.\n"
            "Write ONLY the paragraph text. Nothing else."
        )
    return (
        "You are writing the spoken script for a whispered sleep meditation on a "
        "channel called CONSCIOUSNESS PROTOCOL. A calm male whisper voice will "
        "read every paragraph aloud at a slow, sleep-inducing pace.\n\n"
        "HARD RULES for every paragraph you write:\n"
        "1. EXACTLY ONE paragraph, 6-8 short sentences, max 8 words per sentence.\n"
        "2. Simple, ordinary words. No jargon, no numbers, no lists.\n"
        "3. No emojis, no markdown, no stage directions, no quotes.\n"
        "4. No rhetorical questions, no exclamation marks.\n"
        "5. Calm, rhythmic, slightly repetitive sentence shapes. Long vowels and "
        "soft consonants read well as whispers.\n"
        "6. Stay inside the theme and arc you are given. Do not introduce "
        "surprises, names, or plot.\n"
        "7. Vary the imagery a little from the previous paragraphs so the same "
        "phrases never repeat.\n"
        "8. Never end with a cliffhanger or instruction to do something complex.\n"
        "Write ONLY the paragraph text. Nothing else."
    )

# ----------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------

def log(msg: str) -> None:
    line = f"[{datetime.now().strftime('%H:%M:%S')}] {msg}"
    if _HAS_TQDM:
        _tqdm.write(line)
    else:
        print(line, flush=True)

def _ffprobe_exe() -> str:
    """Resolve ffprobe once.

    A bare 'ffprobe' can fail inside pipeline subprocesses (PATH differences
    between the webapp, the shell, and the pipeline Python). When that
    happened the duration came back as 0.0 and stage_tts rejected clips it had
    just generated, abandoning the rest of the paragraph.
    """
    global _FFPROBE_EXE
    if _FFPROBE_EXE:
        return _FFPROBE_EXE
    cand = shutil.which("ffprobe")
    if not cand:
        for c in (Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Links" / "ffprobe.exe",
                  Path("C:/ffmpeg/bin/ffprobe.exe"),
                  Path("C:/Program Files/ffmpeg/bin/ffprobe.exe")):
            if c.exists():
                cand = str(c)
                break
    _FFPROBE_EXE = cand or "ffprobe"
    return _FFPROBE_EXE


def _wav_duration(path) -> float:
    """Pure-Python WAV duration fallback (no external tools)."""
    try:
        import wave
        with wave.open(str(path), "rb") as w:
            fr = w.getframerate() or 0
            return (w.getnframes() / fr) if fr else 0.0
    except Exception:
        return 0.0


def _get_audio_duration(path) -> float:
    try:
        r = subprocess.run(
            [_ffprobe_exe(), "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1", str(path)],
            capture_output=True, text=True, timeout=60)
        m = re.search(r"([\d.]+)", r.stdout or "")
        if m:
            return float(m.group(1))
    except Exception:
        pass
    # ffprobe missing/failed -> read the WAV header so a valid clip is never
    # reported as zero-length.
    return _wav_duration(path)


def _mp4_ok(path, min_bytes: int = 5000) -> bool:
    """True if an existing .mp4 is a complete, seekable file (has a moov
    atom / can be probed). A truncated/interrupted render has no moov atom
    and must be re-rendered, not reused."""
    try:
        p = Path(path)
        if not p.is_file() or p.stat().st_size < min_bytes:
            return False
        r = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1", str(p)],
            capture_output=True, text=True, timeout=30)
        return r.returncode == 0 and bool(r.stdout.strip())
    except Exception:
        return False

# ----------------------------------------------------------------------
# GPU watchdog: never let the LLM/TTS batch saturate the card. If the GPU
# has been >98% busy for more than 10s, dispatch pauses until it drops.
# ----------------------------------------------------------------------

def _gpu_util() -> Optional[float]:
    """Current GPU utilization % via nvidia-smi (None if unavailable)."""
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=utilization.gpu",
             "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10)
        if r.returncode == 0:
            return float(r.stdout.strip().splitlines()[0].strip())
    except Exception:
        pass
    return None

def _gpu_wait(threshold: float = 98.0, sustain: float = 10.0) -> None:
    """Block while GPU has been >threshold% busy for >sustain seconds.
    Idle GPU -> return immediately. Busy <sustain -> keep polling.
    Busy >sustain -> pause until utilization drops below threshold-8."""
    high_since = None
    while True:
        u = _gpu_util()
        if u is None:
            return
        if u >= threshold:
            if high_since is None:
                high_since = time.time()
            if time.time() - high_since > sustain:
                log(f"[gpu] {u:.0f}% for {int(time.time() - high_since)}s - "
                    f"pausing until it drops")
                while True:
                    time.sleep(3)
                    u2 = _gpu_util()
                    if u2 is not None and u2 < threshold - 8:
                        log(f"[gpu] back to {u2:.0f}% - resuming")
                        return
        else:
            return  # idle: dispatch is fine
        time.sleep(2)

LLM_BATCH = 5  # concurrent prompts per batch (beats and paragraphs)

def _llm_chat(messages: list[dict], max_tokens: int = 400, temp: float = 0.75) -> str:
    # Codex backend: use the authenticated OpenAI/Codex model directly when
    # requested, so CP can run without LM Studio. Keep each call isolated.
    if LLM_PROVIDER == "codex":
        prompt = "\\n\\n".join(
            f"{m.get('role', 'user').upper()}: {m.get('content', '')}"
            for m in messages)
        out = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "Temp" / f"cp_codex_{uuid.uuid4().hex}.txt"
        try:
            codex_cmd = shutil.which("codex.CMD") or shutil.which("codex") or "codex.CMD"
            cmd = [codex_cmd, "exec", "--skip-git-repo-check",
                   "--ephemeral", "-m", LM_MODEL, "-o", str(out), "-"]
            p = subprocess.run(cmd, input=prompt, text=True, capture_output=True,
                               timeout=420, cwd=str(PROJECT_DIR))
            if p.returncode == 0 and out.is_file():
                return out.read_text(encoding="utf-8").strip()
            log(f"  [Codex error] {(p.stderr or p.stdout)[-300:]}")
        except Exception as e:
            log(f"  [Codex error] {e}")
        finally:
            try: out.unlink(missing_ok=True)
            except Exception: pass
        return ""
    if _local_llm_is_bonsai():
        try:
            return _local_llm_text(messages, max_tokens=max_tokens, temperature=temp, timeout=420)
        except Exception as e:
            log(f"  [Bonsai error] {str(e)[:200]}")
            return ""
    data = json.dumps({
        "model": LM_MODEL,
        "messages": messages,
        "max_tokens": max_tokens,
        "temperature": temp,
    }).encode()
    req = urllib.request.Request(LM_STUDIO_URL, data=data,
                                 headers={"Content-Type": "application/json"})
    last_err = ""
    for attempt in range(2):
        try:
            with _queued_urlopen(req, timeout=180) as r:
                result = json.loads(r.read())
            return result["choices"][0]["message"]["content"].strip()
        except Exception as e:
            last_err = str(e)
            if attempt == 0:
                log(f"  [LLM retry] {last_err[:120]}")
    log(f"  [LLM error] {last_err[:200]}")
    return ""

def _llm_json(messages: list[dict]) -> Optional[dict]:
    """Ask the LLM for JSON, with repair + truncation tolerance."""
    raw = _llm_chat(messages, max_tokens=1000, temp=0.5)
    if not raw:
        return None
    raw = raw.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if not m:
        log("  [framework] no JSON found in LLM output")
        return None
    cand = re.sub(r",\s*([}\]])", r"\1", m.group(0))  # trailing commas
    try:
        return json.loads(cand)
    except Exception:
        pass
    # truncation: shorten to the last ',' that leaves valid JSON
    pos = cand.rfind(",")
    while pos > 0:
        prefix = cand[:pos]
        for closer in ("", "}", "}"):
            try:
                return json.loads(prefix + closer)
            except Exception:
                continue
        pos = cand.rfind(",", 0, pos - 1)
    log("  [framework] JSON parse failed (even after truncation repair)")
    return None

def _tts_multipart(text: str, voice_wav: str, out_path: str,
                   timeout: int = 240) -> bool:
    """PocketTTS multipart POST with voice_wav file upload (whisper clone)."""
    boundary = "----cp" + uuid.uuid4().hex
    CRLF = b"\r\n"
    body = bytearray()
    body.extend(f'--{boundary}\r\n'.encode())
    body.extend('Content-Disposition: form-data; name="text"\r\n\r\n'.encode())
    body.extend(text.encode() + CRLF)
    with open(voice_wav, "rb") as f:
        data = f.read()
    body.extend(f'--{boundary}\r\n'.encode())
    body.extend(f'Content-Disposition: form-data; name="voice_wav"; '
                f'filename="{os.path.basename(voice_wav)}"\r\n'.encode())
    body.extend(b'Content-Type: audio/wav\r\n\r\n')
    body.extend(data)
    body.extend(CRLF)
    body.extend(f'--{boundary}--\r\n'.encode())
    req = urllib.request.Request(POCKET_TTS_URL + "/tts", data=bytes(body),
                                 method="POST",
                                 headers={"Content-Type": "multipart/form-data; boundary=" + boundary})
    try:
        with _queued_urlopen(req, timeout=timeout) as r:
            raw = r.read()
        if len(raw) < 1000:
            log(f"  [TTS] too small ({len(raw)}b)")
            return False
        os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
        with open(out_path, "wb") as f:
            f.write(raw)
        return True
    except Exception as e:
        log(f"  [TTS error] {e}")
        return False

def _normalize_voice(wav_path: str) -> str:
    """Consistent whisper loudness: normalize to -18 LUFS, keep quiet feel."""
    tmp = str(wav_path) + ".norm.wav"
    r = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-i", str(wav_path),
         "-af", "loudnorm=I=-18:LRA=11:TP=-1.5", "-c:a", "pcm_s16le",
         "-ar", "24000", "-ac", "1", tmp],
        capture_output=True, text=True, timeout=90)
    if r.returncode == 0 and os.path.isfile(tmp) and os.path.getsize(tmp) > 1000:
        os.replace(tmp, str(wav_path))
    else:
        try:
            os.unlink(tmp)
        except OSError:
            pass
    return str(wav_path)

def _load_idea(idea_path: str) -> dict:
    """Resolve an idea reference to its framework dict.

    Accepts (in order):
      - a path to a framework.json (episodes/epN/framework.json or
        ideas/<slug>/framework.json from legacy runs)
      - a bare slug -> ideas/<slug>.json, which (after framework stage)
        carries a 'framework' pointer to the ep dir framework.json
      - an episodes/epN/ dir -> its framework.json
    """
    p = Path(idea_path)
    if not p.is_absolute():
        if p.parent == Path("."):
            p = IDEAS_DIR / p          # bare slug -> ideas/<slug>.json
        else:
            p = PROJECT_DIR / p        # relative path like ideas/slug/framework.json
    if p.is_dir() and p.suffix == "":
        # episodes/epN/ dir -> framework.json inside it
        if re.match(r"^ep\d+$", p.name) or (p / "framework.json").exists():
            fw_cand = p / "framework.json"
            if fw_cand.exists():
                data = json.loads(fw_cand.read_text(encoding="utf-8"))
                if not data.get("slug"):
                    data["slug"] = p.name
                return data
        p = p.with_suffix(".json")     # ideas/<slug>/ dir -> ideas/<slug>.json
    if not p.exists() and p.suffix == "":
        p = p.with_suffix(".json")
    if not p.exists():
        log(f"[FAIL] idea not found: {p}")
        sys.exit(1)
    data = json.loads(p.read_text(encoding="utf-8"))
    # ideas/<slug>.json now carries a 'framework' pointer to the ep dir
    fw_ptr = data.get("framework")
    if fw_ptr and Path(fw_ptr).exists():
        data = json.loads(Path(fw_ptr).read_text(encoding="utf-8"))
    if not data.get("slug"):
        data["slug"] = p.stem
    return data

def _series_seconds_per_para(fw: dict) -> float:
    """Per-series pacing: speech + average gap."""
    cfg = _series_for(fw)
    return cfg["speech_s"] + (cfg["gap_min"] + cfg["gap_max"]) / 2.0


def _paragraph_target(minutes: int, fw: Optional[dict] = None) -> int:
    return max(1, int(round(minutes * 60 / _series_seconds_per_para(fw or {}))))

# ----------------------------------------------------------------------
# Stage 1: framework
# ----------------------------------------------------------------------

def stage_framework(idea_path: str,
                    episode: Optional[int] = None) -> str:
    log("[TASK START] framework")
    idea = _load_idea(idea_path)
    idea_text = idea.get("idea", idea.get("title", json.dumps(idea)))
    series_cfg = _series_for(idea)
    series_key = None
    for k, v in SERIES.items():
        if v is series_cfg:
            series_key = k
            break
    messages = [
        {"role": "system", "content": _framework_system_prompt(series_cfg)},
        {"role": "user", "content": (
            f"Channel positioning: {CHANNEL_DESCRIPTION}\n\n"
            f"Create a complete {int(idea.get('target_minutes') or MINUTES_PER_VIDEO)} minute "
            f"{'guided experience' if series_cfg['voice'] == 'robot' else 'sleep meditation'} "
            f"framework for this idea: {idea_text}\n"
            f"Also use this extra direction if present: {idea.get('direction', '')}"
        )},
    ]
    log(f"[framework] generating framework (series: {series_cfg['label']})...")
    fw = _llm_json(messages)
    if not fw:
        log("[FAIL] framework generation failed")
        sys.exit(1)
    fw["idea_source"] = idea
    fw["series"] = series_key or DEFAULT_SERIES
    # Persist the target length chosen at idea selection (default 150).
    # Resume uses this instead of re-defaulting to MINUTES_PER_VIDEO.
    fw["target_minutes"] = int(idea.get("target_minutes") or MINUTES_PER_VIDEO)
    fw["created_at"] = datetime.now().isoformat(timespec="seconds")
    slug = fw.get("slug") or re.sub(r"[^a-z0-9]+", "-",
                                    (fw.get("title") or "meditation").lower()).strip("-")
    fw["slug"] = slug
    # Internal-only episode number (never in titles / YouTube titles)
    # Explicit episode param wins; otherwise next-available.
    if episode is not None:
        fw["episode_num"] = int(episode)
    else:
        fw["episode_num"] = _next_episode_num()
    _save_episode_num(fw["episode_num"])
    ep_dir = _episode_dir(fw["episode_num"])
    out_path = ep_dir / "framework.json"
    out_path.write_text(json.dumps(fw, indent=2), encoding="utf-8")
    # also keep a copy in ideas/<slug>.json so the bat launcher can find
    # the idea by name (it lists ideas/*.json)
    (IDEAS_DIR / f"{slug}.json").write_text(json.dumps({
        "idea": f"{fw.get('title')}: {fw.get('hook', '')}",
        "series": fw.get("series"),
        "framework": str(out_path),
        "episode_num": fw["episode_num"],
        "target_minutes": fw.get("target_minutes", MINUTES_PER_VIDEO),
    }, indent=2), encoding="utf-8")
    log(f"[framework] saved -> {out_path}")
    log(f"    title: {fw.get('title')}")
    log(f"    freq: {fw.get('frequency_hz')} Hz | beat: {fw.get('beat_hz')} Hz "
        f"| mood: {fw.get('mood')}")
    return str(out_path)

# ----------------------------------------------------------------------
# Stage 2a: paragraph ideas (beat list) - BATCHED, up to 5 concurrent
# ----------------------------------------------------------------------

BEAT_SLICE = 30  # beats per prompt (positional slice)

def _gen_beat_slice(fw: dict, start: int, n: int, target: int,
                    attempts: int = 3) -> list:
    """One LLM call producing n beats for positions start..start+n-1."""
    user = (
        f"Framework title: {fw.get('title')}\n"
        f"Arc: {fw.get('arc')}\n"
        f"Segments: {json.dumps(fw.get('segments', []))}\n"
        f"Affirmations to weave in: {json.dumps(fw.get('affirmations', []))}\n\n"
        f"Write exactly {n} paragraph ideas for the section from position "
        f"{start + 1} to {start + n} of {target}."
    )
    for attempt in range(attempts):
        raw = _llm_chat(
            [{"role": "system", "content": _paragraph_idea_system_prompt(_series_for(fw))},
             {"role": "user", "content": user}],
            max_tokens=2500, temp=0.8)
        m = re.search(r"\[.*\]", raw, re.DOTALL)
        batch = []
        if m:
            try:
                batch = json.loads(m.group(0))
            except Exception:
                batch = []
        if not batch:
            batch = [ln.strip().strip("- ").strip().strip('"')
                     for ln in raw.strip().splitlines()
                     if ln.strip().startswith(("-", '"'))]
        batch = [b for b in batch if isinstance(b, str) and b.strip()]
        if batch:
            return batch[:n]
        if attempt < attempts - 1:
            time.sleep(3)
    return [""] * n


def stage_paragraph_ideas(idea_path: str, minutes: Optional[int] = None) -> list:
    """LLM writes the flat beat list in slices, up to 5 slices in parallel."""
    fw = _load_idea(idea_path)
    minutes = (minutes or fw.get("target_minutes") or MINUTES_PER_VIDEO)
    minutes = int(minutes)
    target = _paragraph_target(minutes, fw)
    slug = fw.get("slug", "untitled")
    ep_num = fw.get("episode_num") or _next_episode_num()
    ep_dir = _episode_dir(ep_num)
    ideas_path = ep_dir / "paragraph_ideas.json"

    if ideas_path.exists():
        existing = json.loads(ideas_path.read_text(encoding="utf-8"))
        if len(existing) >= target:
            log(f"[paragraph-ideas] reused {len(existing)} beats "
                f"({target} needed)")
            return existing

    log(f"[paragraph-ideas] writing {target} beat ideas in slices of "
        f"{BEAT_SLICE} (up to {LLM_BATCH} concurrent)...")
    slices = []
    for start in range(0, target, BEAT_SLICE):
        slices.append((start, min(BEAT_SLICE, target - start)))

    beats: dict = {}
    pbar = _pbar(total=target, desc="paragraph-ideas", unit="beats")
    for b in range(0, len(slices), LLM_BATCH):
        _gpu_wait()
        chunk = slices[b:b + LLM_BATCH]
        with ThreadPoolExecutor(max_workers=len(chunk)) as ex:
            futs = {ex.submit(_gen_beat_slice, fw, s, n, target): s
                    for s, n in chunk}
            for f in as_completed(futs):
                s = futs[f]
                try:
                    beats[s] = f.result()
                except Exception as e:
                    log(f"  [paragraph-ideas] slice {s} failed: {e}")
                    beats[s] = [""] * (min(BEAT_SLICE, target - s))
        # checkpoint after every batch
        ordered = []
        for s, n in slices:
            ordered.extend(beats.get(s, [""] * n))
        ideas_path.write_text(json.dumps(ordered), encoding="utf-8")
        pbar.update(sum(len(beats.get(s, [])) for s, _ in chunk))
    pbar.close()
    ordered = []
    for s, n in slices:
        ordered.extend(beats.get(s, [""] * n))
    ordered = ordered[:target]
    missing = sum(1 for x in ordered if not x)
    if missing:
        log(f"[WARN] {missing}/{target} beats missing - paragraphs will "
            f"write from the arc instead")
    ideas_path.write_text(json.dumps(ordered), encoding="utf-8")
    log(f"[paragraph-ideas] COMPLETE {len(ordered)} beats -> {ideas_path}")
    return ordered

# ----------------------------------------------------------------------
# Stage 2: manuscript - BATCHED, up to 5 paragraphs in parallel
# ----------------------------------------------------------------------

def _contiguous_done(paras_dir: Path) -> int:
    """Highest i such that p0001..p{i} all exist."""
    i = 1
    while (paras_dir / f"p{i:04d}.txt").exists():
        i += 1
    return i - 1


def _gen_paragraph(fw: dict, i: int, target: int, beats: list,
                   paras_dir: Path) -> str:
    """One paragraph prompt. Returns cleaned text ('' on failure)."""
    segments = fw.get("segments", [])
    affirmations = fw.get("affirmations", [])
    seg = segments[(i // max(1, target // 10)) % len(segments)] if segments else {}
    seg_name = seg.get("name", "body")
    seg_focus = seg.get("focus", "continue the descent")
    beat = beats[i - 1] if i - 1 < len(beats) else ""
    aff_lines = "\n".join(f"- {a}" for a in affirmations[:3])
    # continuity: last contiguous paragraph only (safe under concurrency)
    prev = ""
    if i > 1 and (paras_dir / f"p{i - 1:04d}.txt").exists():
        prev = (paras_dir / f"p{i - 1:04d}.txt").read_text(
            encoding="utf-8").strip()
    user = (
        f"Framework title: {fw.get('title')}\n"
        f"Arc: {fw.get('arc')}\n"
        f"Current segment: {seg_name} — {seg_focus}\n"
        f"THIS paragraph's beat: {beat}\n"
        f"Optional affirmations to weave in gently when natural:\n{aff_lines}\n\n"
        + (f"Previous paragraph (for continuity, do not repeat it):\n{prev}\n\n"
           if prev else "")
        + f"This is paragraph {i} of {target}. Write paragraph {i} now. "
          "Write EXACTLY 4 short sentences, each 6-8 words. "
          "Do not write extra sentences or headings."
    )
    text = _llm_chat(
        [{"role": "system", "content": _paragraph_system_prompt(_series_for(fw))},
         {"role": "user", "content": user}],
        max_tokens=180, temp=0.75)
    if not text:
        return ""
    text = text.strip().replace("\n", " ").strip()
    # Hard cap to the pacing contract. The selected duration determines the
    # paragraph count; oversized LLM paragraphs must not inflate the runtime.
    parts = re.split(r"(?<=[.!?])\s+", text)
    if len(parts) > 4:
        text = " ".join(parts[:4]).strip()
    text = re.sub(r'^["\']+|["\']+$', "", text)
    if len(text.split()) > 70:
        text = " ".join(text.split()[:55]) + "."
    return text


def stage_manuscript(idea_path: str, minutes: Optional[int] = None) -> None:
    log("[TASK START] manuscript")
    fw = _load_idea(idea_path)
    minutes = (minutes or fw.get("target_minutes") or MINUTES_PER_VIDEO)
    minutes = int(minutes)
    target = _paragraph_target(minutes, fw)
    slug = fw.get("slug", "untitled")
    ep_num = fw.get("episode_num") or _next_episode_num()
    ep_dir = _episode_dir(ep_num)
    paras_dir = ep_dir / "paragraphs"
    paras_dir.mkdir(exist_ok=True)
    manuscript_path = ep_dir / "manuscript.md"
    state_path = ep_dir / ".manuscript_state.json"

    # beat list: use whatever exists (pad with "" - NEVER regenerate here)
    beats = []
    ideas_path = ep_dir / "paragraph_ideas.json"
    if ideas_path.exists():
        beats = json.loads(ideas_path.read_text(encoding="utf-8"))
    if len(beats) < target:
        beats = beats + [""] * (target - len(beats))
        log(f"[manuscript] using partial beat list "
            f"({len([b for b in beats if b])}/{target} beats)")

    done = _contiguous_done(paras_dir)
    if state_path.exists():
        done = max(done, json.loads(
            state_path.read_text(encoding="utf-8")).get("done", 0))
    log(f"[manuscript] target {target} paragraphs ({minutes} min, "
        f"{target * SECONDS_PER_PARAGRAPH / 60:.0f} min est.) — "
        f"{done} already done, batches of {LLM_BATCH} concurrent")

    pbar = _pbar(total=target, initial=done, desc="manuscript", unit="para")
    while done < target:
        _gpu_wait()
        idxs = list(range(done + 1, min(done + LLM_BATCH, target) + 1))
        with ThreadPoolExecutor(max_workers=len(idxs)) as ex:
            futs = {ex.submit(_gen_paragraph, fw, i, target, beats,
                              paras_dir): i for i in idxs}
            for f in as_completed(futs):
                i = futs[f]
                try:
                    text = f.result()
                except Exception as e:
                    log(f"  [manuscript] paragraph {i} error: {e}")
                    text = ""
                if text:
                    (paras_dir / f"p{i:04d}.txt").write_text(
                        text, encoding="utf-8")
                    with open(manuscript_path, "a", encoding="utf-8") as mf:
                        mf.write(text + "\n\n")
                else:
                    log(f"  [manuscript] paragraph {i} FAILED (will retry "
                        f"on next run)")
        new_done = _contiguous_done(paras_dir)
        if new_done == done:
            log("  [manuscript] no progress this batch - pausing 10s")
            time.sleep(10)
        done = max(done, new_done)
        state_path.write_text(json.dumps({"done": done, "target": target}),
                              encoding="utf-8")
        pbar.update(done - pbar.n)
        pbar.set_postfix(spoken_min=f"{done * SECONDS_PER_PARAGRAPH / 60:.0f}")
        if done % 30 < LLM_BATCH:
            log(f"  [manuscript] checkpoint saved ({done} paragraphs)")
    pbar.close()
    log(f"[manuscript] COMPLETE {target} paragraphs -> {manuscript_path}")

# ----------------------------------------------------------------------
# Stage 3: TTS (whisper)
# ----------------------------------------------------------------------

def stage_tts(idea_path: str) -> None:
    log("[TASK START] tts")
    fw = _load_idea(idea_path)
    slug = fw.get("slug", "untitled")
    ep_num = fw.get("episode_num") or _next_episode_num()
    ep_dir = _episode_dir(ep_num)
    paras_dir = ep_dir / "paragraphs"
    if not paras_dir.exists():
        log(f"[FAIL] no paragraphs dir for {slug} - run manuscript first")
        sys.exit(1)
    para_files = sorted(paras_dir.glob("p*.txt"),
                        key=lambda p: int(re.search(r"\d+", p.stem).group()))
    if not para_files:
        log("[FAIL] no paragraphs found")
        sys.exit(1)
    target_minutes = int(fw.get("target_minutes") or MINUTES_PER_VIDEO)
    target_paras = _paragraph_target(target_minutes, fw)
    if len(para_files) > target_paras:
        log(f"[tts] limiting {len(para_files)} paragraphs to {target_paras} "
            f"for selected {target_minutes}-minute duration")
        para_files = para_files[:target_paras]
    series_cfg = _series_for(fw)
    ref = str(_series_ref(fw))
    if not os.path.isfile(ref):
        log(f"[FAIL] series voice ref missing: {ref}")
        sys.exit(1)

    out_dir = _ep_tts_dir(ep_num)
    log(f"[tts] {len(para_files)} paragraphs, series {series_cfg['label']}, "
        f"voice ref {Path(ref).name}")
    total_done = 0
    # rotate alt refs every N clips so long videos keep the ear fresh
    rotate_every = max(1, len(para_files) // 3)
    total_sentences = sum(max(1, len(_split_into_tts_chunks(p.read_text(encoding="utf-8").strip(), 8))) for p in para_files)
    pbar = _pbar(total=total_sentences, desc="tts", unit="sentence")
    for n_i, p in enumerate(para_files):
        n = re.search(r"\d+", p.stem).group()
        ref_idx = (n_i // rotate_every) % 3
        cur_ref = str(_series_ref(fw, ref_idx))
        text = p.read_text(encoding="utf-8").strip()
        sentences = _split_into_tts_chunks(text, 8)
        if not sentences:
            sentences = [text]
        ok = True
        for s_i, sent in enumerate(sentences):
            sent = sent.strip()
            if len(sent.split()) > 8:
                sent = " ".join(sent.split()[:8])
            out = out_dir / f"p{n}_{s_i:02d}.wav"
            if out.exists() and os.path.getsize(out) > 1000:
                continue
            log(f"  [tts] generating p{n}.{s_i} ({len(sent.split())} words)")
            sent_ok = False
            for attempt in range(3):
                if _tts_multipart(sent, cur_ref, str(out)):
                    _normalize_voice(str(out))
                    d = _get_audio_duration(out)
                    wc = max(len(sent.split()), 1)
                    # d <= 0 means the duration could not be measured at all;
                    # the clip is >1KB and came back HTTP 200, so keep it
                    # rather than discarding the rest of the paragraph.
                    if d <= 0 or d >= wc * 0.12:
                        sent_ok = True
                        break
                log(f"  [tts] p{n}.{s_i} attempt {attempt + 1} failed, retrying...")
                time.sleep(2)
            if not sent_ok:
                log(f"  [tts] p{n}.{s_i} PERMANENT FAILURE (skipping)")
                ok = False
                break
        if not ok:
            pbar.update(max(1, len(sentences)))
            continue
        total_done += 1
        pbar.update(len(sentences))
        pbar.set_postfix(done=f"{total_done}", sentences=sum(1 for _ in out_dir.glob(f"p{n}_*.wav")))
    pbar.close()
    log(f"[tts] COMPLETE {total_done}/{len(para_files)} clips -> {out_dir}")

# ----------------------------------------------------------------------
# Stage 4: music (AFTER tts, fills exact length)
# ----------------------------------------------------------------------

def _build_voice_track(slug: str, out_path: Path, fw: Optional[dict] = None) -> float:
    """Concat voice clips with the series' variable gap between paragraphs.
    Returns total seconds (speech + gaps)."""
    ep_num = (fw or {}).get("episode_num")
    if ep_num is None:
        # legacy callers pass only the slug - find the newest episode with
        # tts clips for this slug
        for ep in sorted(EPISODES_DIR.glob("ep*")):
            if (ep / "tts").is_dir():
                ep_num = int(re.search(r"ep(\d+)", ep.name).group(1))
                break
    ep_dir = _ep_tts_dir(ep_num) if ep_num else _episode_dir(_next_episode_num())
    files = sorted(ep_dir.glob("p*_*.wav"),
                   key=lambda p: tuple(int(x) for x in re.findall(r"\d+", p.stem)))
    legacy = sorted([p for p in ep_dir.glob("p*.wav") if "_" not in p.stem],
                    key=lambda p: tuple(int(x) for x in re.findall(r"\d+", p.stem)))
    files = [f for f in files + legacy if os.path.getsize(f) > 1000]
    if not files:
        log("[FAIL] no TTS clips - run tts first")
        sys.exit(1)
    cfg = _series_for(fw or {})
    gap_min, gap_max = cfg.get("gap_min", GAP_MIN_SECONDS), cfg.get("gap_max", GAP_MAX_SECONDS)
    list_path = out_path.parent / f"concat_{slug}.txt"
    lines = []
    for i, f in enumerate(files):
        lines.append(f"file '{f.as_posix()}'")
        if i < len(files) - 1:
            gap = random.uniform(gap_min, gap_max)
            gap_file = out_path.parent / f"gap{i:04d}_{gap:.1f}s.wav"
            if not gap_file.exists():
                subprocess.run(
                    ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i",
                     "anullsrc=r=24000:cl=mono", "-t", f"{gap:.2f}",
                     str(gap_file)],
                    capture_output=True, timeout=60)
            lines.append(f"file '{gap_file.as_posix()}'")
    list_path.write_text("\n".join(lines), encoding="utf-8")
    r = subprocess.run(
        ["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0",
         "-i", str(list_path), "-c:a", "pcm_s16le", "-ar", "24000", "-ac", "1",
         str(out_path)],
        capture_output=True, text=True, timeout=1200)
    if r.returncode != 0 or not out_path.exists():
        log(f"[FAIL] voice concat: {r.stderr[-400:]}")
        sys.exit(1)
    return _get_audio_duration(out_path)


def _split_sentence_text(text: str) -> list[str]:
    parts = re.findall(r"[^.!?]+[.!?]*", text or "")
    out = [p.strip() for p in parts if p.strip()]
    return out if out else ([text.strip()] if text.strip() else [])


def _split_into_tts_chunks(text: str, max_words: int = 8) -> list[str]:
    out = []
    for sent in _split_sentence_text(text):
        words = sent.split()
        if not words:
            continue
        for i in range(0, len(words), max_words):
            chunk = words[i:i + max_words]
            out.append(" ".join(chunk).strip())
    return out


def _wrap_terminal_text(text: str, width: int = 58) -> list[str]:
    words = text.split()
    if not words:
        return [text]
    lines = []
    cur = []
    for w in words:
        nxt = (" ".join(cur + [w])).strip()
        if cur and len(nxt) > width:
            lines.append(" ".join(cur))
            cur = [w]
        else:
            cur.append(w)
    if cur:
        lines.append(" ".join(cur))
    return lines


def _title_hz(title: str) -> Optional[float]:
    """Pull an exact frequency from a title like '432 Hz Deep Sleep'."""
    m = re.search(r"(\d+(?:\.\d+)?)\s*hz", title, re.IGNORECASE)
    if m:
        return float(m.group(1))
    return None

def _gen_smooth_bed(freq: float, beat: Optional[float],
                    duration: float, out_path: Path,
                    log_label: str = "frequency") -> bool:
    """Smooth low-frequency bed for the whole video.

    Generates a 60s loopable clip, then STREAMS it in chunks to ``duration``
    (bounded memory - a 2.5h file never exists fully in RAM). Uses
    Hann-windowed pulse envelopes or continuous LFO modulation - NEVER hard
    square-wave gating (the old method produced on/off clicking).

    - beat present  -> true binaural: pure-sine L/R at (carrier, carrier+beat)
                       (carrier chosen low/sub-safe; beat IS the perceived Hz)
    - freq >= 30    -> smooth isochronic: freq carrier pulsed by a slow
                       brainwave-rate (beat or theme-derived) with Hann edges
    - freq < 30     -> sub-audio theme (7.83 Hz): pulse a ~120 Hz sub carrier
                       at that rate (smooth trapezoid pulses)
    The pulse/breath rate is never identical across calls - it's derived from
    the theme but jittered in 0.05-0.15 Hz so beds sound distinct per video.
    """
    try:
        import numpy as np
        import wave
    except Exception as e:
        log(f"  [music] numpy import failed: {e}")
        return False

    SR = 44100
    try:
        rng = np.random.default_rng(hash((round(freq, 3), round(beat or 0, 3))) % (2**32))
        # --- determine the pulse/breath rate ---------------------------------
        if beat and beat > 0:
            osc = float(beat)            # explicit beat rate
        elif freq and freq >= 30:
            osc = (float(freq) % 12.0) + 2.0   # map high freqs into 2-14 Hz
        else:
            osc = float(freq) if freq else 4.0 # sub-audio theme, e.g. 7.83
        if osc < 2.0:
            osc = 2.0
        if osc > 14.0:
            osc = 14.0
        # subtle jitter so it never sounds machine-perfect / identical
        osc += float(rng.uniform(-0.10, 0.10))

        clip_len = 60.0                     # loopable seed clip
        n_clip = int(SR * clip_len)
        t = np.linspace(0, clip_len, n_clip, False)
        fade = 5.0

        if beat and beat > 0:
            # --- true binaural beat (continuous, no gating) --------------------
            carrier = 120.0 if (freq and freq < 30) else 110.0
            left = np.sin(2 * np.pi * carrier * t)
            right = np.sin(2 * np.pi * (carrier + osc) * t)
            # slow 0.08 Hz breathing envelope, never fully off
            breath = 1.0 - 0.35 * (0.5 + 0.5 * np.sin(2 * np.pi * 0.08 * t))
            left *= breath
            right *= breath
            stereo_clip = np.stack([0.08 * left, 0.08 * right], axis=1)
        elif freq and freq >= 30:
            # --- smooth isochronic: Hann-windowed pulses on the exact freq ------
            pulse_period = 1.0 / osc
            n_period = max(2, int(SR * pulse_period))
            duty = rng.uniform(0.45, 0.60)
            n_on = max(4, int(n_period * duty))
            n_ramp = min(max(4, int(0.005 * SR)), n_on // 2)
            env = np.zeros(n_period)
            env[:n_ramp] = np.hanning(n_ramp * 2)[:n_ramp]
            env[-n_ramp:] = np.hanning(n_ramp * 2)[-n_ramp:]
            if len(env) > 2 * n_ramp:
                env[n_ramp:-n_ramp] = 1.0
            pulse = np.zeros(n_clip + n_period)
            pulse[:n_period] = env
            pulse = np.tile(pulse, n_clip // n_period + 1)[:n_clip]
            sig = 0.05 * np.sin(2 * np.pi * freq * t) * pulse
            stereo_clip = np.stack([sig, sig], axis=1)
        else:
            # --- sub-audio theme (Schumann 7.83 Hz): soft trapezoid pulses -----
            carrier = 120.0
            pulse_period = 1.0 / osc
            n_period = max(2, int(SR * pulse_period))
            duty = rng.uniform(0.35, 0.50)
            n_on = max(4, int(n_period * duty))
            n_ramp = max(8, int(0.003 * SR))
            env = np.zeros(n_on)
            env[:n_ramp] = np.linspace(0, 1, n_ramp) ** 2
            env[-n_ramp:] = np.linspace(1, 0, n_ramp) ** 2
            if len(env) > 2 * n_ramp:
                env[n_ramp:-n_ramp] = 1.0
            pulse = np.zeros(n_period)
            pulse[:n_on] = env
            pulse_tiled = np.tile(pulse, n_clip // n_period + 1)[:n_clip]
            sig = 0.05 * np.sin(2 * np.pi * carrier * t) * pulse_tiled
            stereo_clip = np.stack([sig, sig], axis=1)

        # stereo width: 28-sample delay on right
        delay = 28
        left, right = stereo_clip[:, 0], stereo_clip[:, 1]
        right = np.concatenate([np.zeros(delay), left[:-delay]])
        stereo_clip = np.stack([left, right], axis=1)

        # fade in/out the 60s clip (seamless loop point)
        fi = int(fade * SR)
        if fi > 0 and len(stereo_clip) > fi * 2:
            stereo_clip[:fi] *= np.linspace(0, 1, fi)[:, None]
            stereo_clip[-fi:] *= np.linspace(1, 0, fi)[:, None]

        # normalize the clip to -16 dBFS peak
        peak = np.max(np.abs(stereo_clip)) or 1.0
        stereo_clip *= (10 ** (-16.0 / 20.0)) / peak

        # --- stream the loop to disk in bounded chunks -------------------------
        # The 60s seed clip already carries its own 5s fade in/out, so the
        # full-length video naturally fades in at 0s and fades out at the end
        # (the last tiled chunk ends on the clip's fade-out). No extra work.
        full_n = int(SR * duration)
        chunk_sec = 60.0
        chunk_n = int(SR * chunk_sec)
        clip_i16 = (stereo_clip * 32767).astype(np.int16)
        with wave.open(str(out_path), 'wb') as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(SR)
            wf.setnframes(full_n)
            written = 0
            n_chunks = int(np.ceil(full_n / chunk_n))
            pbar = _pbar(total=n_chunks,
                            desc="music (binaural)", unit="clip", leave=False)
            while written < full_n:
                take = min(chunk_n, full_n - written)
                src_start = written % n_clip
                src = clip_i16[src_start:src_start + take]
                if len(src) < take:
                    src = np.concatenate([src, clip_i16[:take - len(src)]])
                wf.writeframes(src.tobytes())
                written += take
                pbar.update(1)
            pbar.close()

        log(f"  [music] {log_label} bed: {osc:.2f} Hz pulse, "
            f"looped 60s clip x{int(np.ceil(full_n / n_clip))}, {duration:.0f}s streamed")
        return True
    except Exception as e:
        log(f"  [music] {log_label} bed failed: {e}")
        return False


def _freq_bed(freq: float, beat: Optional[float], duration: float,
              out_path: Path) -> bool:
    """Exact-frequency bed for the whole video (smooth, looped).

    Delegates to _gen_smooth_bed with label "frequency".
    """
    return _gen_smooth_bed(freq, beat, duration, out_path, "frequency")


def _binaural_bed(freq: float, beat: Optional[float], duration: float,
                  out_path: Path) -> bool:
    """Exact-frequency binaural bed for the whole video (smooth, looped).

    Design (per Joe's direction):
      - The title frequency (e.g. 777 Hz / 888 Hz / 432 Hz) is the THEME,
        but the beat must SOUND low/bass (subwoofer ~120 Hz-ish).
      - Method: continuous smooth bed (true binaural when beat set, else
        smooth isochronic/trapezoid pulses) - NEVER hard square-wave gating
        (the old method produced on/off clicking).
      - Fade in 5s, fade out 5s.
      - Same volume as the music bed (SA3_MUSIC_DB), NO ducking under voice.
    """
    return _gen_smooth_bed(freq, beat, duration, out_path, "binaural")

def _sa3_track_prompt(fw: dict, idx: int, section: str) -> str:
    """LLM writes an SA3 music prompt for ONE track of the video, suited to
    the series style + this track's position/topic (Crayon Lore rules:
    LLM-generated, topic-adaptive, ends with BPM)."""
    series_cfg = _series_for(fw)
    base_style = series_cfg.get("music_style", "calm ambient meditation soundscape")
    bpm = series_cfg.get("music_bpm", 60)
    story = fw.get("arc") or fw.get("hook") or fw.get("title") or ""
    freq = fw.get("frequency_hz") or _title_hz(fw.get("title", ""))
    freq_line = ""
    if freq:
        freq_line = (f"\nThe video is themed around {freq:g} Hz. The music "
                     f"should resonate with / contain that {freq:g} Hz frequency "
                     f"in its harmonic bed. VERY calming, hypnotic, meditative, "
                     f"quiet, slow, soothing - designed for deep sleep.")
    try:
        text = _llm_chat([
            {"role": "system", "content": (
                "You write music prompts for Stable Audio 3, a text-to-music "
                "model. Given a video concept and a section of the video, write "
                "ONE music prompt that matches. Format: a short comma-separated "
                "list of genre, mood, instruments and energy, ending with the "
                "tempo as '<N> BPM'. One sentence only, under ~40 words. No "
                "labels, no quotes, no intro - just the prompt.")},
            {"role": "user", "content": (
                f"Video concept: {fw.get('title', '')} - {story}\n"
                f"Series style: {base_style}\n"
                f"Section: {section} (track {idx + 1} of a multi-track bed)\n"
                f"Default BPM if unsure: {bpm}"
                f"{freq_line}")},
        ], max_tokens=90, temp=0.7).strip().strip('"').strip()
        if not text:
            raise ValueError("empty")
        if not re.search(r"\d+\s*BPM", text, re.I):
            text = f"{text}, {bpm} BPM"
        return text
    except Exception:
        if freq:
            return (f"{base_style}, deeply calming, hypnotic, meditative, quiet, "
                    f"rooted in {freq:g} Hz, gentle sustained pads and soft "
                    f"drone, {bpm} BPM")
        return f"{base_style}, {bpm} BPM"


SA3_TRACK_SECONDS = 380.0   # 6m20s per track (SA3 chunk ceiling, max length)
SA3_XFADE = 5.0             # 5s crossfade between tracks
SA3_MUSIC_DB = -10.0        # music base level (Crayon Lore rule)
SA3_DUCK_THRESHOLD = "0.05"
SA3_DUCK_RATIO = "8"
SA3_DUCK_ATTACK = "20"
SA3_DUCK_RELEASE = "500"


def _build_sa3_music_bed(fw: dict, video_len: float) -> Optional[Path]:
    """Generate the full music bed with SA3: N x 6m20s tracks, each written
    by the LLM to suit the video, chained with 5s crossfades, tracks playing
    out in full. Returns the bed path (stereo 44.1k) or None (fallback)."""
    slug = fw.get("slug", "untitled")
    ep_num = fw.get("episode_num")
    audio_dir = _ep_audio_dir(ep_num) if ep_num is not None else MUSIC_DIR
    import sa3_music
    if not sa3_music.available():
        log("  [music] SA3 not ready - falling back to binaural generator bed")
        return None

    bed_dir = audio_dir / "sa3"
    bed_dir.mkdir(parents=True, exist_ok=True)
    # how many full tracks + a final partial? Tracks play out FULLY, so we
    # generate ceil(video_len / 380) tracks and let the crossfade chain trim.
    n_tracks = max(1, int(math.ceil(video_len / SA3_TRACK_SECONDS)))
    total_need = video_len + (n_tracks - 1) * SA3_XFADE
    sections = ["opening", "middle", "deep middle", "closing"]
    pbar = _pbar(total=n_tracks, desc="music (SA3)", unit="track")
    seg_paths = []
    for k in range(n_tracks):
        out = bed_dir / f"track{k:02d}.wav"
        if not (out.exists() and out.stat().st_size > 1000):
            section = sections[min(k, len(sections) - 1)]
            prompt = _sa3_track_prompt(fw, k, section)
            log(f"  [SA3] track {k + 1}/{n_tracks}: {prompt[:90]}...")
            # Max length (380s ceiling); 5s crossfade chain handles the joins.
            ok = sa3_music.generate_via_gradio(prompt, SA3_TRACK_SECONDS,
                                               str(out), story_context=fw.get("arc", ""))
            if not ok:
                log("  [SA3] track generation failed - falling back")
                pbar.close()
                return None
        seg_paths.append(out)
        pbar.update(1)
    pbar.close()

    # chain with 5s crossfades (each track plays fully; the chain trims)
    bed = audio_dir / "sa3_bed.wav"
    inputs = []
    for s in seg_paths:
        inputs += ["-i", str(s)]
    m = len(seg_paths)
    fc = []
    for k in range(1, m):
        prev = "[a0]" if k == 1 else f"[a{k-1}]"
        outl = "[afin]" if k == m - 1 else f"[a{k}]"
        fc.append(f"[{k-1}:a][{k}:a]acrossfade=d={SA3_XFADE}{outl}")
    fc.append(f"[afin]atrim=0:{total_need:.2f}[out]")
    r = subprocess.run(
        ["ffmpeg", "-y", "-v", "error"] + inputs +
        ["-filter_complex", ";".join(fc), "-map", "[out]",
         "-c:a", "pcm_s16le", "-ar", "44100", "-ac", "2", str(bed)],
        capture_output=True, text=True, timeout=1800)
    if r.returncode != 0 or not bed.exists():
        log(f"  [music] SA3 crossfade chain failed: {r.stderr[-300:]}")
        return None
    log(f"  [music] SA3 bed complete: {m} tracks x {SA3_TRACK_SECONDS:.0f}s "
        f"({SA3_XFADE}s xfades) -> {bed.name}")
    return bed


def stage_music(idea_path: str, minutes: Optional[int] = None) -> None:
    log("[TASK START] music")
    fw = _load_idea(idea_path)
    slug = fw.get("slug", "untitled")
    ep_num = fw.get("episode_num") or _next_episode_num()
    audio_dir = _ep_audio_dir(ep_num)
    # Honor the target length persisted at idea selection (target_minutes),
    # falling back to the explicit arg, then MINUTES_PER_VIDEO.
    minutes = (minutes or fw.get("target_minutes") or MINUTES_PER_VIDEO)
    minutes = int(minutes)
    mood = fw.get("mood", "meditation")
    title = fw.get("title", slug)
    # frequency detection: framework value, else parse the title for 'N Hz'
    freq = fw.get("frequency_hz") or _title_hz(title)
    beat = fw.get("beat_hz")

    # music mode: resolved UP FRONT (see music question in main) - the
    # choice is carried via CP_MUSIC_MODE so the all-pipeline never stops
    # mid-generation for this question. Values: sa3 | binaural | both | none
    music_mode = os.environ.get("CP_MUSIC_MODE", "both").strip().lower()
    if music_mode not in ("sa3", "binaural", "both", "none"):
        music_mode = "both"
    log(f"[music] mode: {music_mode}")

    # 1) voice track length (music must fit the video AFTER tts)
    voice_wav = audio_dir / "voice.wav"
    log("[music] building voice track (concat + padding)...")
    voice_len = _build_voice_track(slug, voice_wav, fw)
    # The requested duration is authoritative. Voice is trimmed/padded by the
    # mix filter below; never expand a requested short video to manuscript
    # duration when the LLM produced extra sentence chunks.
    video_len = float(minutes * 60)
    log(f"[music] voice {voice_len:.0f}s | video target {video_len:.0f}s "
        f"({video_len / 3600:.2f}h) | freq={freq} Hz beat={beat}")

    layers = []

    # 2) SA3 bed (series music style, 6m20s tracks + 5s crossfades)
    #    runs in 'sa3' and 'both' modes. If SA3 is down/fails, the pipeline
    #    does NOT die - it falls back to the binaural bed / voice-only mix.
    want_sa3 = music_mode in ("sa3", "both")
    if want_sa3:
        # PIXABAY ambient first (DEFAULT, Joe 2026-08-23), then SA3, then
        # binaural/voice fallback. Pixabay bed is cached in audio/music/.
        import pixabay_music
        pix_bed = None
        try:
            music_dir = audio_dir / "music"
            music_dir.mkdir(parents=True, exist_ok=True)
            pix_out = music_dir / "pixabay_bed.wav"
            if pixabay_music.available():
                if pix_out.is_file() and pix_out.stat().st_size > 1000:
                    log(f"[music] Pixabay cached bed reused: {pix_out}")
                    pix_bed = pix_out
                else:
                    mood = (title or slug or "meditation ambient")[:60]
                    if pixabay_music.generate_via_http(mood, video_len, str(pix_out),
                                                       story_context=fw.get("topic", "")):
                        log(f"[music] Pixabay ambient bed -> {pix_out}")
                        pix_bed = pix_out
        except Exception as e:
            log(f"[music] Pixabay failed ({e}) - trying SA3")
        if pix_bed:
            layers.append(pix_bed)
        else:
            sa3_bed = _build_sa3_music_bed(fw, video_len)
            if sa3_bed:
                layers.append(sa3_bed)
            else:
                log("[music] SA3 unavailable/failed - will use binaural/voice fallback")
    else:
        log(f"[music] mode {music_mode} - skipping ambient music bed")

    # 3) exact-frequency binaural bed. Runs in 'binaural' and 'both' modes,
    #    and as a fallback in 'sa3' mode when SA3 failed. NEVER ducked.
    want_binaural = music_mode in ("binaural", "both")
    binaural_path = None
    if want_binaural:
        binaural_path = audio_dir / ("binaural.wav" if freq else "binaural_fallback.wav")
        if freq:
            log(f"[music] generating binaural beat bed for {video_len:.0f}s "
                f"(theme {freq:g} Hz -> pulse bed, very quiet)...")
            if not _binaural_bed(freq, beat, video_len, binaural_path):
                log("  [music] binaural bed failed - skipping")
                binaural_path = None
        else:
            log(f"[music] generating binaural pulse bed for {video_len:.0f}s "
                f"(no freq theme, default pulse)...")
            if not _binaural_bed(432.0, 4.0, video_len, binaural_path):
                log("  [music] binaural bed failed - skipping")
                binaural_path = None

    # 4) graceful fallback: SA3 mode + SA3 failed + no binaural -> pure
    #    binaural pulse bed so the video NEVER dies on music.
    if not layers and not (binaural_path and binaural_path.exists()) \
            and music_mode != "none":
        log("[music] no layers yet - generating pure binaural pulse bed "
            "so the video still gets a music floor")
        bed = audio_dir / "binaural_fallback.wav"
        if _binaural_bed(432.0, 4.0, video_len, bed):
            binaural_path = bed
        else:
            log("[music] binaural fallback also failed - voice-only mix")

    # 5) mix: voice + layers with Crayon Lore ducking rules
    #    music base -10dB, sidechain-compressed under voice to ~-19.5dB
    #    binaural bed (if any) is NOT ducked - same volume as music
    mix = audio_dir / "mix.wav"
    inputs = [["-i", str(voice_wav)]]
    for l in layers:
        inputs.append(["-i", str(l)])
    if binaural_path and binaural_path.exists():
        inputs.append(["-i", str(binaural_path)])
    flat_inputs = [i for pair in inputs for i in pair]
    n_layers = len(layers)
    n_bin = 1 if (binaural_path and binaural_path.exists()) else 0
    fparts = []
    fparts.append("[0:a]aresample=44100,aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo[fv]")
    for i in range(n_layers):
        fparts.append(f"[{i+1}:a]aresample=44100,aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
                      f"volume={SA3_MUSIC_DB}dB[fm{i}]")
    # sidechain duck: music keyed off voice (only when there are music layers)
    if n_layers:
        fparts.append("".join(f"[fm{i}]" for i in range(n_layers)) +
                      f"amix=inputs={n_layers}:duration=longest:normalize=0[fmix]")
        fparts.append(f"[fmix][fv]sidechaincompress=threshold={SA3_DUCK_THRESHOLD}:"
                      f"ratio={SA3_DUCK_RATIO}:attack={SA3_DUCK_ATTACK}:"
                      f"release={SA3_DUCK_RELEASE}:makeup=1[fd]")
    # binaural bed: same volume as music, NOT ducked
    if n_bin:
        fparts.append(f"[{n_layers+1}:a]aresample=44100,aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
                      f"volume={SA3_MUSIC_DB}dB[fb]")
    # final: voice + ducked music + non-ducked binaural
    if n_bin and n_layers:
        fparts.append(f"[fv][fd][fb]amix=inputs=3:duration=first:normalize=0,"
                      f"alimiter=limit=0.95,"
                      f"apad=pad_dur={max(video_len,0)}:whole_dur={video_len:.2f},"
                      f"atrim=0:{video_len:.2f},"
                      f"afade=t=in:st=0:d=6,afade=t=out:st={max(video_len-12,0):.2f}:d=12[aout]")
    elif n_bin:
        # binaural only (no music layers): voice + non-ducked binaural
        fparts.append(f"[fv][fb]amix=inputs=2:duration=first:normalize=0,"
                      f"alimiter=limit=0.95,"
                      f"apad=pad_dur={max(video_len,0)}:whole_dur={video_len:.2f},"
                      f"atrim=0:{video_len:.2f},"
                      f"afade=t=in:st=0:d=6,afade=t=out:st={max(video_len-12,0):.2f}:d=12[aout]")
    elif n_layers:
        fparts.append(f"[fv][fd]amix=inputs=2:duration=first:normalize=0,"
                      f"alimiter=limit=0.95,"
                      f"apad=pad_dur={max(video_len,0)}:whole_dur={video_len:.2f},"
                      f"atrim=0:{video_len:.2f},"
                      f"afade=t=in:st=0:d=6,afade=t=out:st={max(video_len-12,0):.2f}:d=12[aout]")
    else:
        # voice only (no music, no binaural)
        fparts.append(f"[fv]alimiter=limit=0.95,"
                      f"apad=pad_dur={max(video_len,0)}:whole_dur={video_len:.2f},"
                      f"atrim=0:{video_len:.2f},"
                      f"afade=t=in:st=0:d=6,afade=t=out:st={max(video_len-12,0):.2f}:d=12[aout]")
    fscript = audio_dir / "mix_filter.txt"
    fscript.write_text(";".join(fparts), encoding="utf-8")
    r = subprocess.run(
        ["ffmpeg", "-y", "-v", "error"] + flat_inputs +
        ["-filter_complex_script", str(fscript), "-map", "[aout]",
         "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(mix)],
        capture_output=True, text=True, timeout=3600)
    if r.returncode != 0 or not mix.exists():
        log(f"[FAIL] mix: {r.stderr[-500:]}")
        sys.exit(1)
    log(f"[music] COMPLETE -> {mix} ({_get_audio_duration(mix):.0f}s) "
        f"[ducking ON: music {SA3_MUSIC_DB}dB base, sidechain under voice"
        + (", binaural NON-ducked]" if n_bin else "]"))
    fw["_rendered_mix"] = str(mix)
    fw["_video_len"] = video_len
    # persist so visuals/render/upload use the SAME measured length
    try:
        fw_path = _ep_fw_path(ep_num)
        if fw_path.exists():
            fw_path.write_text(json.dumps(fw, indent=2), encoding="utf-8")
    except Exception as e:
        log(f"  [music] could not persist video_len: {e}")

# ----------------------------------------------------------------------
# Stage 5a: image ideas + generation (15 per video, matches the title)
# ----------------------------------------------------------------------

def _image_idea_system_prompt(series_cfg: dict) -> str:
    """Image-idea writer prompt for the video's series."""
    visual_style = series_cfg.get("visual_style", "")
    if series_cfg["voice"] == "robot":
        return (
            "You create the 15 still images for a BRAIN HACK / subconscious-"
            "programming video on CONSCIOUSNESS PROTOCOL (Terminal Prompt "
            "Meditation style). The visuals are dark-mode terminal / HUD / "
            "quantum-tech imagery that match the video title and theme.\n\n"
            "RULES for every prompt:\n"
            "1. No people, no faces, no readable text, no watermarks, no logos.\n"
            "2. Dark-mode terminal UI aesthetic: deep black background, "
            "glowing green/cyan data overlays, holographic HUD elements, "
            "quantum code matrices, circuit patterns, waveform readouts.\n"
            "3. Everything rendered in shades of green on black (classic "
            "terminal phosphor look), occasionally cyan accents.\n"
            "4. Clean, precise, high-tech, hypnotic. Nothing bright, "
            "flashing, or high-contrast enough to wake a sleeper.\n"
            "5. Each prompt is a full text-to-image prompt ending with: "
            "'cinematic, soft glow, tranquil, 16:9'.\n"
            "6. The 15 prompts must be visually varied (different data "
            "visualisations, different terminal layouts, different chart "
            "types) but tonally consistent - one interface across the video.\n"
            "Respond ONLY as a JSON array of exactly 15 strings, no markdown."
        )
    return (
        "You create the 15 still images for a long sleep meditation video on "
        "CONSCIOUSNESS PROTOCOL (styled after Jason Stephenson). The visuals are "
        "slow, calm, twilight imagery that match the video title and theme.\n\n"
        "RULES for every prompt:\n"
        "1. No people, no faces, no text, no watermarks, no logos.\n"
        "2. Soft twilight / blue-hour / night palette. Nothing bright, neon, "
        "flashing, or high-contrast.\n"
        f"3. {visual_style}\n"
        "4. If the video has a frequency theme, subtly echo it in the imagery "
        "(e.g. 432 Hz = warm amber-and-deep-blue harmony).\n"
        "5. Each prompt is a full text-to-image prompt ending with: 'cinematic, "
        "soft focus, tranquil, 16:9'.\n"
        "6. The 15 prompts must be visually varied (different scenes, different "
        "compositions) but tonally consistent - one world across the video.\n"
        "Respond ONLY as a JSON array of exactly 15 strings, no markdown."
    )

def stage_images(idea_path: str) -> None:
    """LLM writes 15 image prompts matching the title, then generates them.

    Brain-hack series: SKIPPED entirely - the Remotion terminal renderer
    draws its own visuals (no plates needed). Only sleep-meditation and
    affirmations use plates.
    """
    fw = _load_idea(idea_path)
    slug = fw.get("slug", "untitled")
    series_cfg = _series_for(fw)
    if series_cfg["voice"] == "robot":
        log(f"[images] series {series_cfg['label']} uses the terminal "
            f"renderer - skipping plate generation")
        return
    ep_num = fw.get("episode_num") or _next_episode_num()
    ep_dir = _episode_dir(ep_num)
    ideas_path = ep_dir / "image_ideas.json"
    plate_dir = _ep_images_dir(ep_num)

    # 1) LLM image ideas (15)
    prompts = []
    if ideas_path.exists():
        prompts = json.loads(ideas_path.read_text(encoding="utf-8"))
    if len(prompts) < 15:
        log(f"[images] LLM writing 15 image ideas for '{fw.get('title')}'...")
        raw = _llm_chat(
            [{"role": "system", "content": _image_idea_system_prompt(_series_for(fw))},
             {"role": "user", "content":
              f"Video title: {fw.get('title')}\n"
              f"Theme: {fw.get('hook', '')}\n"
              f"Visual keywords: {json.dumps(fw.get('imagery', []))}\n"
              + (f"Frequency theme: {fw.get('frequency_hz')} Hz "
                 f"({fw.get('frequency_note', '')})" if fw.get("frequency_hz") else "")}],
            max_tokens=2500, temp=0.8)
        m = re.search(r"\[.*\]", raw, re.DOTALL)
        if m:
            try:
                prompts = json.loads(m.group(0))
            except Exception:
                prompts = []
        prompts = [p for p in prompts if isinstance(p, str) and p.strip()]
        if len(prompts) < 15:
            # pad with themed fallbacks
            base = fw.get("imagery") or []
            while len(prompts) < 15:
                prompts.append(
                    (base[len(prompts) % len(base)] if base else
                     "quiet twilight landscape") +
                    ", twilight, calm, no people, no text, cinematic, soft focus, 16:9")
        ideas_path.write_text(json.dumps(prompts[:15], indent=2), encoding="utf-8")

    # Apply the operator's approved visual-plate edits before generation.
    review_rows=[]
    review_file=os.environ.get("SYSTEM_BREAKERS_SHOT_REVIEW_FILE","").strip()
    if review_file and Path(review_file).is_file():
        try:
            review_rows=json.loads(Path(review_file).read_text(encoding="utf-8")).get("shots",[])
        except Exception: review_rows=[]
    for i,row in enumerate(review_rows[:len(prompts)]):
        if isinstance(row,dict) and str(row.get("prompt","")).strip():
            prompts[i]=str(row["prompt"]).strip()

    # 2) generate the 15 images (resume-safe - skips existing plates)
    n_target = min(len(prompts), 15)
    log(f"[images] generating {n_target} images (RunPod)...")
    done = 0
    pbar = _pbar(total=n_target, desc="images (runpod)", unit="img")
    for i in range(n_target):
        out = plate_dir / f"plate{i:02d}.png"
        if out.exists() and out.stat().st_size > 5000:
            done += 1
            pbar.update(1)
            continue
        if not _runpod_image(prompts[i], 1000 + i, out):
            log(f"  [images] runpod unavailable/failed - gradient fallback "
                f"plate{i:02d}")
            _gradient_plate(out, _PALETTES[i % len(_PALETTES)], 1000 + i)
        done += 1
        pbar.update(1)
    pbar.close()
    log(f"[images] COMPLETE {done}/{n_target} plates -> {plate_dir}")

# ----------------------------------------------------------------------
# Stage 5: visuals (15 plates, slow crossfade)
# ----------------------------------------------------------------------

_PALETTES = [
    ((18, 22, 48), (52, 64, 96)),
    ((10, 14, 30), (40, 58, 78)),
    ((24, 26, 40), (70, 74, 98)),
    ((12, 18, 26), (48, 64, 74)),
]

def _find_image_url(v) -> Optional[str]:
    """Dig a URL string out of RunPod's response whatever shape it takes."""
    if isinstance(v, str):
        return v if v.startswith("http") else None
    if isinstance(v, dict):
        for k in ("image_url", "url", "image", "video", "output", "result",
                  "assets", "data"):
            if k in v:
                u = _find_image_url(v[k])
                if u:
                    return u
        for vv in v.values():
            u = _find_image_url(vv)
            if u:
                return u
    if isinstance(v, (list, tuple)):
        for vv in v:
            u = _find_image_url(vv)
            if u:
                return u
    return None


def _runpod_image(prompt: str, seed: int, out_path: Path) -> bool:
    if not RUNPOD_API_KEY:
        return False
    import urllib.request as ur
    payload = {
        "input": {
            "prompt": prompt,
            "negative_prompt": "text, watermark, people, faces, hands, bright flash, neon, high contrast",
            "width": 1280, "height": 720,
            "num_inference_steps": 6, "seed": seed,
        }
    }
    req = ur.Request(RUNPOD_ENDPOINT,
                     data=json.dumps(payload).encode(),
                     headers={"Authorization": f"Bearer {RUNPOD_API_KEY}",
                              "Content-Type": "application/json"})
    try:
        with ur.urlopen(req, timeout=90) as r:
            res = json.loads(r.read())
        img_url = _find_image_url(res)
        if not img_url:
            log(f"  [images] no url in runpod response: {str(res)[:160]}")
            return False
        ur.urlretrieve(img_url, str(out_path))
        return out_path.exists() and out_path.stat().st_size > 5000
    except Exception as e:
        log(f"  [images] runpod failed: {e}")
        return False

def _gradient_plate(out_path: Path, palette: tuple, seed: int) -> bool:
    """Local fallback visual: soft animated gradient still (no network)."""
    from PIL import Image, ImageDraw
    import math
    w, h = 2560, 1440
    img = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(img)
    rnd = random.Random(seed)
    c1, c2 = palette[:2]
    for y in range(h):
        t = y / h
        r = int(c1[0] + (c2[0] - c1[0]) * t)
        g = int(c1[1] + (c2[1] - c1[1]) * t)
        b = int(c1[2] + (c2[2] - c1[2]) * t)
        d.line([(0, y), (w, y)], fill=(r, g, b))
    # soft vignette
    overlay = Image.new("L", (w, h), 0)
    od = ImageDraw.Draw(overlay)
    for i in range(60):
        x = rnd.randint(0, w); y = rnd.randint(0, h)
        rad = rnd.randint(120, 700)
        od.ellipse([x - rad, y - rad, x + rad, y + rad], fill=14)
    img = Image.composite(img, Image.new("RGB", (w, h), (0, 0, 0)), overlay)
    # faint starfield
    sd = ImageDraw.Draw(img)
    for i in range(220):
        x = rnd.randint(0, w); y = rnd.randint(0, h)
        b = rnd.randint(60, 160)
        sd.point((x, y), fill=(b, b, min(200, b + 30)))
    img.save(out_path, "PNG")
    return out_path.exists()

def stage_visuals(idea_path: str) -> None:
    """Build the plate crossfade master (sleep/affirmations only).

    Brain-hack series: SKIPPED - the Remotion terminal renderer draws the
    full video visuals in ONE pass (no segments, no crossfade master).
    """
    log("[TASK START] visuals")
    fw = _load_idea(idea_path)
    slug = fw.get("slug", "untitled")
    series_cfg = _series_for(fw)
    if series_cfg["voice"] == "robot":
        log(f"[visuals] series {series_cfg['label']} uses the terminal "
            f"renderer - skipping plate visuals")
        log("[TASK DONE] visuals")
        return
    ep_num = fw.get("episode_num") or _next_episode_num()
    video_dir = _ep_video_dir(ep_num)
    video_len = fw.get("_video_len") or (MINUTES_PER_VIDEO * 60)

    plate_dir = _ep_images_dir(ep_num)
    plates = sorted(plate_dir.glob("plate*.png")) if plate_dir.exists() else []
    if len(plates) < 2:
        log(f"[FAIL] need plates first - run images stage "
            f"({len(plates)} found)")
        sys.exit(1)
    plates = plates[:15]
    n = len(plates)
    XFADE = 8.0  # slow crossfade between plates
    # per-plate duration so the xfade chain lands exactly on video_len
    per = (video_len + (n - 1) * XFADE) / n
    log(f"[visuals] {n} plates x {per:.0f}s, {XFADE}s crossfades, "
        f"target {video_len / 3600:.2f}h")

    clips = []
    pbar = _pbar(total=n, desc="visuals (segments)", unit="seg")
    for i, p in enumerate(plates):
        out = video_dir / f"seg{i:02d}.mp4"
        if not out.exists() or not _mp4_ok(out):
            if not _render_slow_zoom(p, per, out, fades=False):
                log(f"  [visuals] segment {i} failed")
                pbar.update(1)
                continue
        clips.append(out)
        pbar.update(1)
    pbar.close()
    if len(clips) < 2:
        log("[FAIL] not enough segments rendered")
        sys.exit(1)

    # crossfade chain (8s fade between every plate)
    inputs = []
    for c in clips:
        inputs += ["-i", str(c)]
    chain, prev_label = [], "[0:v]"
    offset = per - XFADE
    for k in range(1, len(clips)):
        out_label = f"[vx{k}]" if k < len(clips) - 1 else "[vout]"
        chain.append(
            f"{prev_label}[{k}:v]xfade=transition=fade:duration={XFADE}:"
            f"offset={offset:.2f}{out_label}")
        prev_label = out_label
        offset += (per - XFADE)

    visual = video_dir / "visual.mp4"
    cmd = ["ffmpeg", "-y", "-v", "error"] + inputs + [
        "-filter_complex", ";".join(chain),
        "-map", "[vout]", "-c:v", "hevc_nvenc", "-preset", "p7",
        "-rc", "vbr", "-cq", "24", "-b:v", "0", "-pix_fmt", "yuv420p",
        "-progress", "pipe:1", "-nostats", str(visual)]
    est_secs = video_len + XFADE
    pbar = _pbar(total=est_secs, desc="visuals (xfade)", unit="s")
    r = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, bufsize=1)
    for line in iter(r.stdout.readline, ""):
        m = re.search(r"out_time_ms=(\d+)", line)
        if m:
            pbar.n = int(m.group(1)) / 1_000_000
            pbar.refresh()
    r.stdout.close()
    r.wait(timeout=3600)
    rc = r.returncode
    err = r.stderr.read()[-400:] if r.stderr else ""
    pbar.close()
    if rc != 0 or not visual.exists():
        log(f"[FAIL] visual xfade chain: {err}")
        sys.exit(1)
    log(f"[visuals] COMPLETE -> {visual} "
        f"({_get_audio_duration(visual) / 60:.0f} min)")

# ----------------------------------------------------------------------
# Stage 6: render (mux visual + mix, exact length)
# ----------------------------------------------------------------------

def _render_slow_zoom(image: Path, duration: float, out_path: Path,
                      fades: bool = True) -> bool:
    """One plate -> slow 2% zoom, 30fps clip. fades=False leaves transitions
    to the xfade chain."""
    n_frames = max(int(duration * 30), 30)
    zoom = f"z='if(eq(on,1),1,min(1+0.02*(on-1)/{max(n_frames - 1, 1)},1.02))'"
    chain = (
        f"[0:v]scale=7680:4320:flags=lanczos:force_original_aspect_ratio=increase,"
        f"crop=7680:4320,"
        f"zoompan={zoom}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
        f"d={n_frames}:s=2560x1440:fps=30,"
        f"format=yuv420p[vout]"
    )
    if fades:
        chain = chain.replace(
            "format=yuv420p[vout]",
            f"fade=t=in:st=0:d=3,fade=t=out:st={max(duration - 3, 0):.2f}:d=3,"
            f"format=yuv420p[vout]")
    cmd = ["ffmpeg", "-y", "-loop", "1", "-i", str(image),
           "-filter_complex", chain, "-map", "[vout]",
           "-c:v", "hevc_nvenc", "-preset", "p7", "-rc", "vbr", "-cq", "26",
           "-b:v", "0", "-pix_fmt", "yuv420p", "-t", f"{duration:.2f}",
           str(out_path)]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
    if r.returncode != 0:
        # CPU fallback
        for i, c in enumerate(cmd):
            if c == "hevc_nvenc":
                cmd[i] = "libx265"; cmd[i + 1] = "medium"
                cmd[i + 3] = "crf"; cmd[i + 4] = "26"
                cmd[i + 5] = "b:v"; cmd[i + 6] = "0"
                break
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
    return r.returncode == 0 and out_path.exists() and out_path.stat().st_size > 5000

def _render_terminal_video(fw: dict, mix: Path, theme: str | None = None) -> Optional[Path]:
    """Brain-hack render path: Remotion TerminalPromptVideo composition.

    The script types out in a green terminal window in sync with the AI
    voice (faster-whisper word timings), surrounded by LLM-designed
    green-on-black chart panels. Rendered HEVC h.265 NVENC via Remotion
    in a SINGLE pass for the whole video (no images/plates/visuals).
    """
    slug = fw.get("slug", "untitled")
    ep_num = fw.get("episode_num")
    video_dir = _ep_video_dir(ep_num) if ep_num is not None else RENDERED_VIDEO
    cp_dir = PROJECT_DIR
    # Shared remotion-renderer lives at System Breakers root (this pipeline is
    # System Breakers/Consciousness Protocol/). Resolve up from this file.
    rr_dir = None
    _rr_override=os.environ.get("REMOTION_DIR", "").strip()
    if _rr_override and (Path(_rr_override)/"package.json").is_file():
        rr_dir=Path(_rr_override)
    if rr_dir is None:
        for _p in [cp_dir, *cp_dir.parents]:
            _cand = _p / "remotion-renderer"
            if _cand.is_dir() and (_cand / "package.json").is_file():
                rr_dir = _cand
                break
    if rr_dir is None:
        log("[render] remotion-renderer missing - falling back to plates")
        return None

    try:
        sys.path.insert(0, str(cp_dir))
        import cp_terminal_manifest as ctm
    except Exception as e:
        log(f"[render] cp_terminal_manifest import failed: {e}")
        return None

    # 1) build the terminal manifest (asks for terminal color theme here)
    manifest_path = video_dir / "terminal_manifest.json"
    # Whisper must analyse the voice-only track, never the music mix. Music
    # transients and binaural tones create extra/incorrect words, which shifts
    # every later terminal line. The rendered video still uses `mix` below.
    sync_voice = mix.parent / "voice.wav"
    if not sync_voice.is_file():
        sync_voice = mix
    try:
        ctm.build_terminal_manifest(fw, str(sync_voice), str(manifest_path),
                                    width=2560, height=1440, fps=24,
                                    theme=theme)
        # TerminalPromptVideo must receive the authoritative duration explicitly.
        # Without this, the shared Remotion adapter can infer duration only from
        # the first visible terminal lines and render a few seconds.
        _native_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        _native_manifest["audioDuration"] = round(float(_get_audio_duration(mix) or 0.0), 3)
        _native_manifest["durationInSeconds"] = _native_manifest["audioDuration"]
        manifest_path.write_text(json.dumps(_native_manifest, indent=2), encoding="utf-8")
    except SystemExit:
        log("[render] terminal manifest build failed - falling back to plates")
        return None

    # 2) stage assets into public/ (voice mix) — transcoded to AAC/m4a so a
    #    long mix (2.5h WAV ~1.7GB) doesn't blow up Remotion's public-dir copy
    #    or stall its audio-metadata load (28s timeout). Remotion reads m4a.
    public_dir = rr_dir / "public"
    public_dir.mkdir(parents=True, exist_ok=True)
    voice_rel = f"audio/{slug}_voice.m4a"
    voice_dst = public_dir / voice_rel
    voice_dst.parent.mkdir(parents=True, exist_ok=True)
    try:
        _tr = subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-i", str(mix),
             "-vn", "-c:a", "aac", "-b:a", "128k",
             "-movflags", "+faststart", str(voice_dst)],
            capture_output=True, text=True, timeout=1800)
        if _tr.returncode != 0 or not voice_dst.exists() or voice_dst.stat().st_size < 1000:
            log(f"[render] AAC transcode failed - copying raw WAV "
                f"({_tr.stderr[-200:]})")
            shutil.copy2(mix, voice_dst)
    except Exception as _te:
        log(f"[render] AAC transcode error - copying raw WAV ({str(_te)[:120]})")
        shutil.copy2(mix, voice_dst)
    log(f"[render] voice asset: {voice_dst.name} "
        f"({voice_dst.stat().st_size // 1024 // 1024}MB)")

    final = video_dir / f"ep{int(ep_num):03d}.mp4" if ep_num is not None else video_dir / f"{slug}.mp4"
    npx = os.environ.get("NPX_BIN", "C:/nvm4w/nodejs/npx.cmd")
    # 3) route through the shared per-pipeline adapter while preserving the native terminal composition
    try:
        import remotion_wire
        _native_manifest=json.loads(manifest_path.read_text(encoding="utf-8"))
        _rw_ok,_rw_out=remotion_wire.render_video([],[],str(mix),str(final),width=2560,height=1440,fps=24,parallax=True,episode_dir=video_dir,pipeline="consciousness-protocol",fallback=None,composition="TerminalPromptVideo",manifest_override=_native_manifest)
        if _rw_ok:
            return _rw_out
    except Exception as _rw_err:
        log(f"[render] shared adapter failed, native terminal render continues: {_rw_err}")

    # 4) native direct Remotion fallback for terminal composition
    cmd = [
        npx, "remotion", "render", "TerminalPromptVideo", str(final),
        "--props", str(manifest_path),
        "--concurrency", "1",
        "--timeout", "120000",
        "--gl", "angle",
    ]
    log(f"[render] Remotion TerminalPromptVideo (h265 NVENC): {slug}")
    # Stream output line-by-line and keep only actual progress/errors.
    est_frames = None
    try:
        total_secs = float(_get_audio_duration(mix) or 0.0)
        if total_secs > 0:
            est_frames = int(total_secs * 24)  # 24fps
    except Exception:
        est_frames = None
    pbar = _pbar(total=est_frames, desc="render (remotion)", unit="frame")
    try:
        proc = subprocess.Popen(cmd, cwd=str(rr_dir), stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True, bufsize=1)
        for line in iter(proc.stdout.readline, ""):
            line = line.rstrip()
            if line:
                # progress: "Rendering frame 1234/5678"
                m = re.search(r"(\d+)/(\d+)", line)
                if m:
                    cur, tot = int(m.group(1)), int(m.group(2))
                    if tot > 0:
                        pbar.total = tot
                        pbar.n = cur
                        pbar.refresh()
                if line.startswith(("Error", "FAIL", "WARN")):
                    _tqdm.write(line) if _HAS_TQDM else print(line)
        proc.stdout.close()
        proc.wait(timeout=7200)
        rc = proc.returncode
        out, err = "", ""
    except Exception as e:
        log(f"[render] Remotion process error: {e}")
        rc, out, err = -1, str(e), ""
    finally:
        pbar.close()
    if rc != 0 or not final.exists() or final.stat().st_size < 5000:
        log(f"[render] Remotion FAILED (rc={rc}): {err[:300]}")
        return None
    log(f"[render] Remotion COMPLETE -> {final} "
        f"({_get_audio_duration(final) / 60:.0f} min)")
    log("[TASK DONE] visuals")
    return final


def stage_render(idea_path: str, theme: str | None = None) -> None:
    log("[TASK START] render")
    fw = _load_idea(idea_path)
    slug = fw.get("slug", "untitled")
    ep_num = fw.get("episode_num") or _next_episode_num()
    video_dir = _ep_video_dir(ep_num)
    audio_dir = _ep_audio_dir(ep_num)
    mix = Path(fw.get("_rendered_mix") or (audio_dir / "mix.wav"))
    if not mix.exists():
        log("[FAIL] no mix found - run music first")
        sys.exit(1)

    series_cfg = _series_for(fw)
    final = None

    # Brain-hack series: Remotion terminal renderer (h265 NVENC) - ONE pass
    # for the whole video, no plates/visuals involved.
    if series_cfg["voice"] == "robot":
        log(f"[render] series {series_cfg['label']} -> Remotion terminal renderer")
        final = _render_terminal_video(fw, mix, theme=theme)
        if final is None:
            log("[render] Remotion unavailable - falling back to plates")

    # Standard path (sleep/affirmations): ffmpeg plate crossfade + mux
    if final is None:
        visual = video_dir / "visual.mp4"
        if not visual.exists() or not _mp4_ok(visual):
            log("[FAIL] no valid visual master - run visuals first")
            sys.exit(1)
        final = video_dir / f"ep{int(ep_num):03d}.mp4"
        total_dur = _get_audio_duration(visual)
        pbar = _pbar(total=total_dur, desc="render (mux)", unit="s")
        r = subprocess.Popen(
            ["ffmpeg", "-y", "-v", "error", "-i", str(visual), "-i", str(mix),
             "-map", "0:v", "-map", "1:a", "-c:v", "copy",
             "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
             "-shortest", "-progress", "pipe:1", "-nostats", str(final)],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        for line in iter(r.stdout.readline, ""):
            line = line.strip()
            m = re.search(r"out_time_ms=(\d+)", line)
            if m:
                pbar.n = int(m.group(1)) / 1_000_000
                pbar.refresh()
        r.stdout.close()
        r.wait(timeout=900)
        rc = r.returncode
        err = r.stderr.read()[-300:] if r.stderr else ""
        pbar.close()
        if rc != 0 or not final.exists():
            log(f"[FAIL] mux: {err}")
            sys.exit(1)
        log(f"[render] COMPLETE -> {final} "
            f"({_get_audio_duration(final) / 60:.0f} min)")

    # notify outbox (inside the episode folder)
    (video_dir / "video_complete.json").write_text(json.dumps({
        "type": "video_complete",
        "title": fw.get("title", slug),
        "slug": slug,
        "episode_num": int(ep_num),
        "series": fw.get("series", DEFAULT_SERIES),
        "duration_min": round(_get_audio_duration(final) / 60),
        "file": str(final),
        "frequency_hz": fw.get("frequency_hz"),
        "timestamp": datetime.now().isoformat(timespec="seconds"),
    }, indent=2), encoding="utf-8")
    log(f"[notify] complete marker written for ep{int(ep_num):03d}")

# ----------------------------------------------------------------------
# Stage 7: YouTube upload (Consciousness Protocol channel)
# ----------------------------------------------------------------------

def _yn(prompt: str, default: bool = False) -> bool:
    """Simple yes/no prompt. Returns the default on empty/unknown input."""
    while True:
        try:
            resp = input(prompt).strip().lower()
        except EOFError:
            # stdin closed (unattended/piped run finished) - take the default
            return default
        if not resp:
            return default
        if resp in ("y", "yes"):
            return True
        if resp in ("n", "no"):
            return False
        print("  [WARN] enter y or n")


# ----------------------------------------------------------------------
# Resume: detect built-but-not-uploaded videos, ask what to rebuild
# ----------------------------------------------------------------------

def _fw_path_for(slug: str) -> Path:
    """Framework path for a slug: find the episode whose framework has this slug."""
    # 1) by episode_num pointer in ideas/<slug>.json (new layout)
    idea_ptr = IDEAS_DIR / f"{slug}.json"
    if idea_ptr.exists():
        try:
            ptr = json.loads(idea_ptr.read_text(encoding="utf-8"))
            if ptr.get("framework") and Path(ptr["framework"]).exists():
                return Path(ptr["framework"])
        except Exception:
            pass
    # 2) scan episodes/epN/framework.json for a matching slug
    if EPISODES_DIR.is_dir():
        for ep in sorted(EPISODES_DIR.glob("ep*")):
            p = ep / "framework.json"
            if p.exists():
                try:
                    fw = json.loads(p.read_text(encoding="utf-8"))
                    if fw.get("slug") == slug:
                        return p
                except Exception:
                    pass
    # 3) legacy ideas/<slug>/framework.json
    return IDEAS_DIR / slug / "framework.json"


def _fw_for(slug: str) -> Optional[dict]:
    p = _fw_path_for(slug)
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def _scan_unfinished() -> list:
    """Find episodes that have a rendered video but were never uploaded.

    Returns framework dicts ordered by created_at (oldest first). An episode
    is 'resumable' when it has ANY work in progress and hasn't been fully
    uploaded yet:
      - episodes/epN/framework.json exists
      - NOT fully done: no upload.json AND no video_id/_uploaded flag
      - has work: any of paragraphs/tts/audio/images/video artifacts exist
        (a fresh framework with zero downstream work is NOT resumable - it
        should be built fresh)
    """
    found = []
    if not EPISODES_DIR.is_dir():
        return found
    for ep in sorted(EPISODES_DIR.glob("ep*")):
        fw_path = ep / "framework.json"
        if not fw_path.exists():
            continue
        try:
            fw = json.loads(fw_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if (ep / "video" / "upload.json").exists():
            continue
        if fw.get("video_id") or fw.get("_uploaded"):
            continue
        # has ANY work been done beyond the framework?
        has_work = any([
            (ep / "paragraph_ideas.json").exists(),
            list((ep / "paragraphs").glob("p*.txt")) if (ep / "paragraphs").is_dir() else False,
            list((ep / "tts").glob("p*.wav")) if (ep / "tts").is_dir() else False,
            (ep / "audio" / "mix.wav").exists(),
            list((ep / "images").glob("plate*.png")) if (ep / "images").is_dir() else False,
            list((ep / "video").glob("*.mp4")) if (ep / "video").is_dir() else False,
        ])
        if not has_work:
            continue
        slug = fw.get("slug", ep.name)
        fw["slug"] = slug
        fw["episode_num"] = int(fw.get("episode_num") or ep.name[2:])
        found.append(fw)
    found.sort(key=lambda f: f.get("created_at", ""))
    return found


def _stage_ready(fw: dict) -> list:
    """Which pipeline stages still have work to do for this idea."""
    ep_num = fw.get("episode_num")
    ep_dir = _episode_dir(ep_num) if ep_num is not None else None
    ready = []
    if ep_dir is None:
        return ["framework"]
    if not (ep_dir / "paragraph_ideas.json").exists():
        ready.append("paragraph-ideas")
    paras_dir = ep_dir / "paragraphs"
    if not paras_dir.exists() or not list(paras_dir.glob("p*.txt")):
        ready.append("manuscript")
    if not list((ep_dir / "tts").glob("p*.wav")) if (ep_dir / "tts").is_dir() else True:
        ready.append("tts")
    if not (ep_dir / "audio" / "mix.wav").exists():
        ready.append("music")
    # brain-hack: no plates/visuals needed (terminal render is the video)
    series_cfg = _series_for(fw)
    if series_cfg["voice"] != "robot":
        if not list((ep_dir / "images").glob("plate*.png")) if (ep_dir / "images").is_dir() else True:
            ready.append("images")
        if not (ep_dir / "video" / "visual.mp4").exists():
            ready.append("visuals")
    if not (ep_dir / "video" / f"ep{int(ep_num):03d}.mp4").exists():
        ready.append("render")
    return ready


def _clean_uploaded(fw: dict) -> None:
    """Clear the uploaded markers so a resume can re-upload a video."""
    for k in ("video_id", "_uploaded"):
        fw.pop(k, None)
    p = _fw_path_for(fw.get("slug", ""))
    try:
        p.write_text(json.dumps(fw, indent=2), encoding="utf-8")
    except Exception as e:
        log(f"  [resume] could not persist upload reset: {e}")


def _resume_idea(fw: dict, minutes: Optional[int] = None,
                 theme: str | None = None) -> None:
    """Resume a partially-completed idea from saved state.

    Mirrors Split Node's resume: detect what's done, ask which elements to
    rebuild (script, TTS, music, thumbnail, images, video), then re-run the
    stages that need it. Never re-uploads a video that already has a video_id.
    """
    slug = fw.get("slug", "")
    ep_num = int(fw.get("episode_num") or _next_episode_num())
    ep_dir = _episode_dir(ep_num)
    fw_path = ep_dir / "framework.json"
    video_dir = _ep_video_dir(ep_num)
    audio_dir = _ep_audio_dir(ep_num)
    tts_dir = _ep_tts_dir(ep_num)
    images_dir = _ep_images_dir(ep_num)
    thumb_dir = _ep_thumb_dir(ep_num)
    title = fw.get("title", slug)
    minutes = (minutes or fw.get("target_minutes") or MINUTES_PER_VIDEO)
    minutes = int(minutes)
    print()
    print("=" * 60)
    print(f"  RESUME - Consciousness Protocol: {title}")
    print(f"  Series: {_series_for(fw)['label']} | ep{ep_num:03d} | Slug: {slug}")
    print(f"  Video: {video_dir / f'ep{ep_num:03d}.mp4'}")
    print("=" * 60)
    print()

    # ---- Regeneration choices ---------------------------------------------
    # Web/headless runs pass explicit JSON.  They must not return here: the
    # old early-return made a resumed CP workflow report success without
    # running the remaining stages.
    _resume_opts={}
    if os.environ.get("CP_SKIP_RESUME_MENU"):
        try: _resume_opts=json.loads(os.environ.get("CP_RESUME_REGEN_OPTIONS","{}")) or {}
        except Exception: _resume_opts={}
        regen_script=bool(_resume_opts.get("script") or _resume_opts.get("framework") or _resume_opts.get("manuscript"))
        regen_tts=bool(_resume_opts.get("tts"))
        regen_music=bool(_resume_opts.get("music"))
        regen_thumb=bool(_resume_opts.get("thumbnail") or _resume_opts.get("thumb"))
        regen_images=bool(_resume_opts.get("images") or _resume_opts.get("plates"))
        regen_video=bool(_resume_opts.get("video") or _resume_opts.get("render") or _resume_opts.get("visuals"))
        print("  [RESUME] CP_SKIP_RESUME_MENU=1 - applying explicit regeneration options")
    else:
        print("  [RESUME] What would you like to rebuild? (enter for No):")
        regen_script = _yn("    Rebuild the narration SCRIPT (manuscript/beats)? [y/N]: ")
        regen_tts = _yn("    Regenerate ALL TTS clips (re-speak every line)? [y/N]: ")
        regen_music = _yn("    Regenerate the MUSIC (mix + beds)? [y/N]: ")
        regen_thumb = _yn("    Regenerate the THUMBNAIL? [y/N]: ")
        regen_images = _yn("    Regenerate ALL images (plates)? [y/N]: ")
        regen_video = _yn("    Regenerate the VIDEO (visuals + render)? [y/N]: ")
    print()

    if regen_script:
        # New script means every downstream element must be re-done: beats,
        # manuscript, TTS, music (voice track is built from clips), images
        # (prompts derive from the title), visuals + render (embed audio).
        for f in ("paragraph_ideas.json", "manuscript.md", ".manuscript_state.json"):
            (ep_dir / f).unlink(missing_ok=True)
        shutil.rmtree(ep_dir / "paragraphs", ignore_errors=True)
        shutil.rmtree(tts_dir, ignore_errors=True)
        for f in ("voice.wav", "mix.wav", "sa3_bed.wav", "binaural.wav",
                  "freqbed.wav", "mix_filter.txt"):
            (audio_dir / f).unlink(missing_ok=True)
        shutil.rmtree(audio_dir / "sa3", ignore_errors=True)
        shutil.rmtree(images_dir, ignore_errors=True)
        for p in list(video_dir.glob("*.mp4")) + list(video_dir.glob("*.json")):
            p.unlink(missing_ok=True)
        (thumb_dir / "thumbnail.png").unlink(missing_ok=True)
        fw.pop("_video_len", None)
        fw.pop("_rendered_mix", None)
        # The framework itself (arc/segments) is kept - beats + manuscript +
        # everything downstream regenerate from it. Title/hook/imagery stay:
        # stage_images derives its prompts from them.
        print("  [RESUME] Script rebuilt -> beats + manuscript + all "
              "downstream regenerated (framework kept)")
        _persist_fw(fw)
        regen_tts = regen_music = regen_images = regen_video = True

    if regen_tts:
        shutil.rmtree(tts_dir, ignore_errors=True)
        print("  [RESUME] TTS clips cleared -> re-speak every line")
    if regen_music:
        for f in ("voice.wav", "mix.wav", "sa3_bed.wav", "binaural.wav",
                  "freqbed.wav", "mix_filter.txt"):
            (audio_dir / f).unlink(missing_ok=True)
        shutil.rmtree(audio_dir / "sa3", ignore_errors=True)
        fw.pop("_video_len", None)
        fw.pop("_rendered_mix", None)
        print("  [RESUME] Music + voice track cleared -> regenerate")
    if regen_thumb:
        (thumb_dir / "thumbnail.png").unlink(missing_ok=True)
        print("  [RESUME] Thumbnail cleared -> regenerate")
    if regen_images:
        shutil.rmtree(images_dir, ignore_errors=True)
        print("  [RESUME] Plates cleared -> regenerate images")
    if regen_video:
        for p in video_dir.glob("*.mp4"):
            p.unlink(missing_ok=True)
        print("  [RESUME] Visual segments + render cleared -> re-render")

    if regen_tts or regen_music or regen_images or regen_video:
        print("  [RESUME] Applying regeneration options...\n")

    # ---- Re-run the stages that still need work --------------------------
    # All stage_* functions _load_idea() their argument - pass the framework
    # JSON path (episodes/epN/framework.json).
    if regen_script:
        stage_paragraph_ideas(str(fw_path), minutes)
        stage_manuscript(str(fw_path), minutes)
    else:
        for st in _stage_ready(fw):
            log(f"[resume] stage '{st}' not complete - running it")
            if st == "paragraph-ideas":
                stage_paragraph_ideas(str(fw_path), minutes)
            elif st == "manuscript":
                stage_manuscript(str(fw_path), minutes)
            elif st == "tts":
                stage_tts(str(fw_path))
            elif st == "music":
                stage_music(str(fw_path), minutes)
            elif st == "images":
                stage_images(str(fw_path))
            elif st == "visuals":
                stage_visuals(str(fw_path))
            elif st == "render":
                stage_render(str(fw_path), theme)

    if regen_tts:
        stage_tts(str(fw_path))
    if regen_music:
        stage_music(str(fw_path), minutes)
    if regen_images:
        stage_images(str(fw_path))
    if regen_video:
        stage_visuals(str(fw_path))
        stage_render(str(fw_path), theme)
    if regen_thumb:
        _generate_thumbnail(fw, str(thumb_dir / "thumbnail.png"))

    print(f"  [RESUME] Done - {title} is ready to upload "
          f"({video_dir / f'ep{ep_num:03d}.mp4'})\n")


def _persist_fw(fw: dict) -> None:
    p = _fw_path_for(fw.get("slug", ""))
    try:
        p.write_text(json.dumps(fw, indent=2), encoding="utf-8")
    except Exception as e:
        log(f"  [resume] could not persist framework: {e}")


def _get_youtube_creds():
    if not _HAS_UPLOAD:
        log("[WARN] google-auth/requests missing - upload unavailable")
        return None
    # Use the same inline re-auth helper as the working System Breakers
    # uploader. It handles both credential formats and dead refresh tokens.
    try:
        import youtube_reauth
        creds = youtube_reauth.ensure_youtube_creds(
            YOUTUBE_CREDENTIALS,
            project_dir=PROJECT_DIR,
            label="Consciousness Protocol",
            secrets_dir=PROJECT_DIR,
        )
        if creds:
            return creds
    except Exception as e:
        log(f"  [WARN] Inline YouTube auth unavailable: {e}")
    if not YOUTUBE_CREDENTIALS.is_file():
        log("[WARN] YouTube credentials missing - authorize via youtube_reauth")
        return None
    try:
        data = json.loads(YOUTUBE_CREDENTIALS.read_text())
        expiry_raw = data.get("token_expiry") or data.get("expiry")
        expiry = None
        if expiry_raw:
            try:
                if isinstance(expiry_raw, str):
                    expiry_raw = expiry_raw.replace("Z", "+00:00")
                expiry = datetime.fromisoformat(expiry_raw)
                if expiry.tzinfo is not None:
                    expiry = expiry.astimezone(timezone.utc).replace(tzinfo=None)
            except Exception:
                expiry = None
        creds = GoogleCreds(
            token=data.get("access_token", data.get("token", "")),
            refresh_token=data.get("refresh_token"),
            client_id=data.get("client_id"),
            client_secret=data.get("client_secret"),
            token_uri=data.get("token_uri", "https://oauth2.googleapis.com/token"),
            scopes=data.get("scopes", ["https://www.googleapis.com/auth/youtube.upload"]),
            expiry=expiry,
        )
        if not creds.valid:
            creds.refresh(AuthRefresh())
            data["access_token"] = creds.token
            data["token"] = creds.token
            data["token_expiry"] = creds.expiry.isoformat() if creds.expiry else None
            data["expiry"] = data["token_expiry"]
            YOUTUBE_CREDENTIALS.write_text(json.dumps(data, indent=2))
            log("  [OK] YouTube token refreshed")
        return creds
    except Exception as e:
        log(f"  [WARN] Credential load failed: {e}")
        return None

DISCORD_INVITE = "https://discord.gg/RTjfPRHddB"


def _upload_metadata(fw: dict) -> tuple:
    """Title / description / tags for the video, from the framework + series."""
    series_cfg = _series_for(fw)
    title = fw.get("title", fw.get("slug", "Consciousness Protocol"))
    freq = fw.get("frequency_hz")
    if freq and re.search(r"\d+(?:\.\d+)?\s*hz", title, re.IGNORECASE) is None:
        # the title MUST carry the frequency when one is used
        title = f"{title}, {freq:g} Hz"
    freq_line = (f"Frequency theme: {freq:g} Hz isochronic tones throughout. "
                 if freq else "")
    video_len = fw.get("_video_len") or MINUTES_PER_VIDEO * 60
    # chapters: segments spread across the spoken portion (~90% of video)
    segments = fw.get("segments", [])
    chap_lines = ["Chapters:"]
    if segments:
        spoken = video_len * 0.9
        for k, s in enumerate(segments):
            t = k * spoken / len(segments)
            name = (s.get("name") or "Chapter").replace("-", " ").title()
            chap_lines.append(
                f"{int(t // 3600):02d}:{int(t % 3600 // 60):02d} {name}")
    else:
        chap_lines.append("00:00 Arrival")
    chapters = "\n".join(chap_lines)
    len_line = series_cfg.get("desc_extra", "").format(len=video_len / 3600)
    desc = (
        f"{fw.get('hook', title)}\n\n"
        f"{chapters}\n\n"
        f"{freq_line}"
        f"{len_line}\n\n"
        f"{CHANNEL_DESCRIPTION}\n\n"
        f"Join the Crayon Diet Discord for early episodes and community discussion:\n"
        f"{DISCORD_INVITE}\n\n"
        f"#ConsciousnessProtocol #SleepMeditation #GuidedSleep #ASMRWhisper "
        f"#DeepSleep #Hypnosis #Meditation #Relaxation "
        f"{'#' + f'{freq:g}'.replace('.', '') + 'Hz ' if freq else ''}"
        f"#SubconsciousProgramming #Affirmations #InsomniaRelief\n\n"
        f"AI-generated content: this video's narration, voice, music and "
        f"visuals were produced with AI tools.\n\n"
        f"DO NOT DRIVE OR OPERATE MACHINERY WHILST LISTENING TO SLEEP "
        f"MEDITATION MUSIC, BINAURAL BEATS OR GUIDED SLEEP RELAXATIONS.\n"
        f"This work is not intended to substitute for professional medical "
        f"or counselling advice."
    )
    return title, desc

TAG_SYSTEM_PROMPT = (
    "You write YouTube tags for a whispered sleep meditation video on "
    "CONSCIOUSNESS PROTOCOL. Generate EXACTLY 12 topic tags for THIS video "
    "based on its title and theme.\n"
    "RULES: short phrases 1-4 words, lowercase, topic-specific (what people "
    "would search for this exact video), no duplicates, NO generic channel "
    "tags like 'sleep meditation' (those are persistent). If the video has "
    "a frequency, include the exact '432 hz' style tag.\n"
    "Respond ONLY as a JSON array of exactly 12 strings, no markdown."
)


def _topic_tags(fw: dict) -> list:
    """LLM generates the 12 topic tags for this video (fallback: keywords)."""
    freq = fw.get("frequency_hz")
    extra = f"Frequency: {freq:g} Hz." if freq else ""
    raw = _llm_chat(
        [{"role": "system", "content": TAG_SYSTEM_PROMPT},
         {"role": "user", "content":
          f"Title: {fw.get('title')}\nTheme: {fw.get('hook', '')}\n"
          f"Affirmations: {json.dumps(fw.get('affirmations', []))}\n{extra}"}],
        max_tokens=400, temp=0.5)
    m = re.search(r"\[.*\]", raw, re.DOTALL)
    tags = []
    if m:
        try:
            tags = json.loads(m.group(0))
        except Exception:
            tags = [ln.strip().strip('"').strip(",") for ln in
                    raw.strip().splitlines()
                    if ln.strip().startswith(("-", '"'))]
    tags = [t for t in tags if isinstance(t, str) and t.strip()][:12]
    if freq and not any(f"{freq:g} hz" in t.lower() for t in tags):
        tags.append(f"{freq:g} hz")
    return tags


def _merge_tags(persistent: list, topic: list) -> list:
    """Persistent + topic tags, deduped case-insensitively, <=480 chars."""
    seen, out = set(), []
    for t in list(persistent) + list(topic):
        if not isinstance(t, str):
            continue
        # YouTube rejects malformed keyword entries (newlines/control bytes,
        # oversized individual phrases, and punctuation-only values).
        t = re.sub(r"[\\x00-\\x1f\\x7f]", " ", t).strip()
        t = re.sub(r"\\s+", " ", t)
        t = re.sub(r"[^\\w\\s#&+.'-]", "", t, flags=re.UNICODE)
        if not t or len(t) > 60 or not re.search(r"[\\w]", t, re.UNICODE):
            continue
        k = t.lower()
        if k and k not in seen:
            seen.add(k)
            out.append(t.strip())
    while len(",".join(out)) > 480 and len(out) > 24:
        out.pop()
    return out


def _verify_youtube_channel(creds) -> bool:
    """Fail closed if the OAuth file points at the wrong YouTube channel."""
    try:
        r = _requests.get(
            "https://www.googleapis.com/youtube/v3/channels",
            params={"part": "snippet", "mine": "true"},
            headers={"Authorization": f"Bearer {creds.token}"},
            timeout=30,
        )
        r.raise_for_status()
        items = r.json().get("items", [])
        title = items[0].get("snippet", {}).get("title", "") if items else ""
        if title != "Consciousness Protocol":
            log(f"  [upload] refusing upload: OAuth channel is {title!r}, expected 'Consciousness Protocol'")
            return False
        return True
    except Exception as e:
        log(f"  [upload] channel verification failed: {e}")
        return False


def _upload_video(video_path: str, title: str, description: str,
                  tags: list, privacy: str = YOUTUBE_PRIVACY) -> Optional[str]:
    description = full_length_description_for_pipeline(
        description, "consciousness-protocol", tags=tags, context=title
    )
    creds = _get_youtube_creds()
    if not creds or not _verify_youtube_channel(creds):
        return None
    file_size = os.path.getsize(video_path)
    body = {
        "snippet": {
            "title": title,
            "description": description,
            "tags": tags,
            "categoryId": YOUTUBE_CATEGORY,
        },
        "status": {
            "privacyStatus": privacy,
            "embeddable": True,
            "selfDeclaredMadeForKids": False,
        },
    }
    try:
        upload_url = None
        for init_attempt in range(2):
            creds = _get_youtube_creds()
            if not creds:
                return None
            r = _requests.post(
                "https://www.googleapis.com/upload/youtube/v3/videos"
                "?uploadType=resumable&part=snippet,status",
                headers={
                    "Authorization": f"Bearer {creds.token}",
                    "Content-Type": "application/json",
                    "X-Upload-Content-Length": str(file_size),
                    "X-Upload-Content-Type": "video/mp4",
                }, json=body, timeout=30)
            if r.status_code == 200:
                upload_url = r.headers.get("Location")
                break
            if r.status_code in (401, 403) and init_attempt == 0:
                log(f"  [upload] init HTTP {r.status_code} - refreshing/re-authorizing and retrying")
                continue
            if r.status_code in (401, 403):
                log("  [upload] init failed after credential retry")
            else:
                log(f"  [upload] init failed (HTTP {r.status_code}): {r.text[:300]}")
            return None
        if not upload_url:
            return None
        # YouTube accepts multiples of 256 KiB. Larger chunks avoid thousands
        # of slow PUTs on long CP videos while retaining resumable retries.
        chunk_size = 8 * 1024 * 1024
        bytes_sent = 0
        pbar = _pbar(total=file_size, desc="upload (youtube)", unit="B",
                     ) if _HAS_TQDM else None
        with open(video_path, "rb") as f:
            while bytes_sent < file_size:
                f.seek(bytes_sent)
                chunk = f.read(chunk_size)
                if not chunk:
                    break
                start, end = bytes_sent, bytes_sent + len(chunk) - 1
                for attempt in range(3):
                    try:
                        r = _requests.put(upload_url, headers={
                            "Content-Length": str(len(chunk)),
                            "Content-Range": f"bytes {start}-{end}/{file_size}",
                        }, data=chunk, timeout=120)
                        if r.status_code not in (308, 200, 201):
                            if attempt < 2:
                                time.sleep(2)
                                continue
                            raise RuntimeError(
                                f"YouTube chunk HTTP {r.status_code}: {r.text[:300]}"
                            )
                        if r.status_code in (200, 201):
                            # Final response contains the created video.
                            bytes_sent = file_size
                            break
                        # 308 is normal resumable progress. Honour YouTube's
                        # acknowledged Range instead of assuming the whole
                        # chunk landed, which caused the previous 99% failure.
                        acknowledged = r.headers.get("Range", "")
                        m_range = re.search(r"-(\d+)$", acknowledged)
                        if m_range:
                            bytes_sent = max(bytes_sent, int(m_range.group(1)) + 1)
                        break
                    except Exception:
                        if attempt < 2:
                            time.sleep(2)
                            continue
                        raise
                if r.status_code == 308 and not r.headers.get("Range"):
                    bytes_sent += len(chunk)
                if pbar is not None:
                    pbar.update(len(chunk))
                elif bytes_sent % (8 * 1024 * 1024) == 0:
                    log(f"  [upload] {bytes_sent * 100 // file_size}% "
                        f"({bytes_sent // 1024 // 1024}MB)")
        if pbar is not None:
            pbar.close()
        if r.status_code in (200, 201):
            vid = r.json().get("id")
            if vid:
                log(f"  [OK] Uploaded: https://youtu.be/{vid}")
                return vid
        return None
    except Exception as e:
        log(f"  [upload] error: {e}")
        return None

def _set_youtube_thumbnail(video_id: str, thumb_path: str) -> bool:
    creds = _get_youtube_creds()
    if not creds:
        return False
    import youtube_thumbnail
    ok = youtube_thumbnail.upload(video_id, thumb_path, creds.token)
    log("  [thumb] custom thumbnail attached" if ok else "  [thumb] custom thumbnail failed")
    return ok


def _thumbnail_llm(messages, max_tokens: int = 200, temperature: float = 0.8) -> str:
    """Adapter: yt_thumbnail_rules' llm_call(messages, max_tokens=, temperature=)
    shape onto this pipeline's own _llm_chat(messages, max_tokens=, temp=)."""
    return _llm_chat(messages, max_tokens=max_tokens, temp=temperature)


def _thumbnail_subject(fw: dict, robot: bool) -> str:
    """ONE line: the single most striking visual moment of this episode.

    Derived in code from the framework (hard rule 2: one idea, never the whole
    video) so the image model is never asked to invent the episode.
    """
    beat = re.sub(r"\s+", " ",
                  str(fw.get("hook") or fw.get("arc") or fw.get("title") or "")).strip().rstrip(".")
    if len(beat) > 110:
        beat = beat[:110].rsplit(" ", 1)[0] + "..."
    if robot:
        core = ("a single colossal human brain hanging in a dark server void, built from "
                "glowing phosphor wireframe, thick cables of light pouring into it and "
                "flaring white where they connect")
    else:
        core = ("one small figure floating weightless above a mirror-calm night ocean, a "
                "soft column of silver light opening in the star-filled sky directly "
                "above them")
    if beat:
        return f"{core} - the single moment this episode turns on: {beat}."
    return f"{core}."


def _generate_thumbnail(fw: dict, out_path: str) -> bool:
    """Generate the 16:9 thumbnail through yt_thumbnail_rules.make().

    ONE Codex Image Gen call renders the art AND its typography (Joe
    2026-12-05), using the CP series look (sleep/affirmation = calm dreamy;
    brain-hack = terminal/quantum, with the optional terminal-theme colour
    match). PIL text, ffmpeg drawtext, post-hoc overlays and fallback
    providers are banned for thumbnails - failure is a hard gate.
    """
    series_cfg = _series_for(fw)
    raw_title = str(fw.get("title") or fw.get("slug") or "Consciousness Protocol")
    try:
        title = _upload_metadata(fw)[0]      # exactly the title YouTube will show
    except Exception:
        title = raw_title
    hook = str(fw.get("hook") or fw.get("arc") or raw_title)
    robot = series_cfg["voice"] == "robot"
    terminal_theme = (fw.get("terminal_theme") or os.environ.get("CP_TERMINAL_THEME") or "").strip()

    if robot:
        style = (
            "dark terminal UI aesthetic, glowing phosphor text matrix, "
            "holographic data overlays, quantum code injection visual, "
            "sci-fi brain with neural circuits, dark background, cinematic, "
            "high contrast"
        )
    else:
        style = (
            "calm dreamy sleep meditation aesthetic, soft ethereal light, "
            "gentle mist, serene night sky with stars, peaceful ocean or "
            "forest at dusk, soothing tones, cinematic, high contrast, "
            "clickable YouTube composition"
        )
    if terminal_theme:
        style += f" Match the thumbnail colors to the selected terminal theme '{terminal_theme}'."
    subject = _thumbnail_subject(fw, robot)
    log(f"[thumb] yt_thumbnail_rules: {hook[:60]}...")
    try:
        info = R.make(
            show="Consciousness Protocol",
            title=title,
            hook=hook,
            subject=subject,
            out_path=out_path,
            wordmark="CONSCIOUSNESS PROTOCOL",
            aspect="16:9",
            extra_style=style,
            llm_call=_thumbnail_llm,
            timeout=900,
        )
    except Exception as exc:
        log(f"  [FAIL] thumbnail: {type(exc).__name__}: {str(exc)[:400]}")
        return False
    size_kb = (os.path.getsize(out_path) // 1024) if os.path.isfile(out_path) else 0
    log(f"  [OK] thumbnail -> {out_path} ({size_kb}KB, "
        f"on-image text: {info.get('phrase') or 'none'})")
    return True


def stage_upload(idea_path: str) -> None:
    log("[TASK START] upload")
    if os.environ.get("WEB_UPLOAD_TO_YOUTUBE", "1").strip().lower() not in ("1", "true", "yes", "y"):
        log("[upload] disabled by webapp policy - keeping video local")
        log("[TASK DONE] upload")
        return
    fw = _load_idea(idea_path)
    slug = fw.get("slug", "untitled")
    ep_num = fw.get("episode_num") or _next_episode_num()
    video_dir = _ep_video_dir(ep_num)
    thumb_dir = _ep_thumb_dir(ep_num)
    video = video_dir / f"ep{int(ep_num):03d}.mp4"
    existing_upload = video_dir / "upload.json"
    if existing_upload.exists():
        log(f"[upload] already completed: {existing_upload}")
        return
    if not video.exists():
        log(f"[FAIL] no rendered video for {slug} - run render first")
        sys.exit(1)
    title, desc = _upload_metadata(fw)
    topic_tags = _topic_tags(fw)
    series_cfg = _series_for(fw)
    persistent = series_cfg.get("tags", PERSISTENT_TAGS)
    tags = _merge_tags(persistent, topic_tags)
    log(f"[upload] {video.name} ({video.stat().st_size // 1024 // 1024}MB) - "
        f"series {series_cfg['label']}: {len(persistent)} persistent + "
        f"{len(topic_tags)} topic = {len(tags)} total, {len(','.join(tags))} chars")

    # generate thumbnail before upload; reuse a valid existing fallback asset
    thumb = thumb_dir / "thumbnail.png"
    upload_thumb = thumb
    existing_jpg = thumb_dir / "thumbnail.jpg"
    if existing_jpg.exists() and 1000 < existing_jpg.stat().st_size <= 2_000_000:
        upload_thumb = existing_jpg
        log(f"  [thumb] reusing existing JPEG ({existing_jpg.stat().st_size // 1024}KB)")
    else:
        _generate_thumbnail(fw, str(thumb))

    vid = _upload_video(str(video), title, desc, tags)
    if not vid:
        log("[upload] FAILED")
        sys.exit(1)
    # YouTube thumbnails must be <=2 MB. Convert generated PNG when needed.
    if upload_thumb == thumb and thumb.exists() and thumb.stat().st_size > 1000:
        try:
            from PIL import Image
            upload_thumb = thumb_dir / "thumbnail.jpg"
            Image.open(thumb).convert("RGB").save(
                upload_thumb, "JPEG", quality=88, optimize=True)
        except Exception as _thumb_convert_error:
            log(f"  [thumb] JPEG conversion unavailable: {_thumb_convert_error}")
            upload_thumb = thumb
    # set the thumbnail on the uploaded video (hard gate)
    if upload_thumb.exists() and upload_thumb.stat().st_size <= 2_000_000:
        if not _set_youtube_thumbnail(vid, str(upload_thumb)):
            log("[upload] FAILED: custom thumbnail attachment")
            sys.exit(1)
    else:
        log("[upload] FAILED: no valid thumbnail under YouTube 2 MB limit")
        sys.exit(1)
    # Generate timecoded SRT from the actual TTS text (NOT audio transcription)
    # and upload as YouTube native captions - bypasses YouTube's STT auto-caps.
    from srt_builder import generate_srt_from_paragraphs, upload_srt_to_youtube
    srt_path = video_dir / "captions.srt"
    para_dir = _episode_dir(ep_num) / "paragraphs"
    tts_dir = _ep_tts_dir(ep_num)
    if para_dir.exists() and tts_dir.exists():
        generate_srt_from_paragraphs(str(para_dir), str(tts_dir), str(srt_path))
        if srt_path.exists():
            creds = _get_youtube_creds()
            upload_srt_to_youtube(str(srt_path), vid, creds)
    else:
        log("  [captions] no paragraphs/tts found - skipping SRT")
    # Discord announcement fan-out to every configured channel/server.
    try:
        # Load the CP-local Discord module explicitly. The webapp can have the
        # shared System Breakers module first on sys.path, which would route
        # announcements to Split Node channels.
        import importlib.util as _ilu
        _discord_path = PROJECT_DIR / "discord_bot.py"
        _spec = _ilu.spec_from_file_location("cp_discord_bot", _discord_path)
        _cp_discord = _ilu.module_from_spec(_spec)
        _spec.loader.exec_module(_cp_discord)
        announcement_desc = desc.replace(DISCORD_INVITE, "").replace(DISCORD_INVITE.rstrip("/"), "")
        announcement=f"**{title}**\n{announcement_desc[:500]}\n\nWatch now: https://youtu.be/{vid}"
        results=_cp_discord.send_to_all(announcement)
        ok=sum(1 for _,r in results if not r.get("error"))
        log(f"[discord] Announcement sent to {ok}/{len(results)} configured channels")
    except Exception as exc:
        log(f"[discord] Announcement skipped: {type(exc).__name__}: {exc}")
    (video_dir / "upload.json").write_text(json.dumps({
        "type": "video_uploaded",
        "title": title,
        "slug": slug,
        "episode_num": int(ep_num),
        "series": fw.get("series", DEFAULT_SERIES),
        "url": f"https://youtu.be/{vid}",
        "video_id": vid,
        "timestamp": datetime.now().isoformat(timespec="seconds"),
    }, indent=2), encoding="utf-8")
    log(f"[notify] upload marker written for ep{int(ep_num):03d}")
    # bump the internal episode counter ONLY on a successful upload
    _save_episode_num(int(ep_num))
    log("[TASK DONE] upload")

# ----------------------------------------------------------------------
# entry
# ----------------------------------------------------------------------

def main() -> None:
    ap = argparse.ArgumentParser(description="Consciousness Protocol pipeline")
    ap.add_argument("stage", choices=["framework", "paragraph-ideas", "manuscript",
                                      "tts", "images", "music", "visuals",
                                      "render", "upload", "all"])
    ap.add_argument("--idea", default=None, help="idea JSON (name or path; omit for resume-only mode)")
    ap.add_argument("--minutes", type=int, default=None,
                    help="target video length in minutes")
    ap.add_argument("--theme", default=None,
                    help="terminal color theme name (skip interactive picker)")
    ap.add_argument("--music-mode", default=None,
                    choices=["sa3", "binaural", "both", "none"],
                    help="music mode (skip the up-front question)")
    ap.add_argument("--episode", type=int, default=None,
                    help="episode number (skip the up-front question)")
    args = ap.parse_args()

    # LLM model selection (Split Node hardened style): pick the loaded
    # LM Studio model UP FRONT so no stage blocks mid-run. LLM_MODEL env
    # skips the prompt (headless/cron).
    if args.stage in ("all", "framework", "paragraph-ideas", "manuscript"):
        _select_llm()

    # ALL questions up front: the pipeline must never stop mid-generation.
    # Music mode is one interactive choice - resolve it now so stages run
    # uninterrupted once generation starts.
    if args.stage in ("all", "music"):
        if args.music_mode:
            os.environ["CP_MUSIC_MODE"] = args.music_mode
        elif not os.environ.get("CP_MUSIC_MODE"):
            print()
            print("  MUSIC MODE")
            print("  1 - SA3 music bed only (generated, topic-suited)")
            print("  2 - Binaural beats only (frequency pulse, no music)")
            print("  3 - BOTH (SA3 music + binaural beats layered)")
            print("  4 - None (voice only)")
            choice = input("  Pick 1-4 [3]: ").strip() or "3"
            os.environ["CP_MUSIC_MODE"] = {"1": "sa3", "2": "binaural",
                                           "3": "both", "4": "none"}.get(
                                               choice, "both")
            print()

    idea = args.idea

    # Terminal color theme question (brain-hack series only): ask UPFRONT so
    # the render stage never stops mid-generation for this. The series is
    # chosen BEFORE ideas are generated (Generate Ideas menu), so every idea
    # JSON carries it. Peek the series from the named idea, or from the latest
    # unfinished project when resuming; if brain-hack, ask for the theme here
    # and pass it via args.theme so the render stage (stage_render ->
    # _render_terminal_video -> build_terminal_manifest) never prompts mid-run.
    if args.stage in ("all", "render") and not args.theme:
        _series_peek = None
        try:
            _peek_fw = _load_idea(idea) if idea else None
            if _peek_fw:
                _series_peek = _series_for(_peek_fw)["voice"]
        except SystemExit:
            _series_peek = None
        if _series_peek is None:
            # resume path: peek the latest unfinished project's series
            try:
                _unf = _scan_unfinished()
                if _unf:
                    _series_peek = _series_for(_unf[-1])["voice"]
            except Exception:
                _series_peek = None
        if _series_peek == "robot":
            # Brain-hack: ask theme now so render stage gets it via args.theme
            print()
            print("  TERMINAL COLOR THEME (brain-hack series)")
            from terminal_theme_selector import pick_terminal_theme
            args.theme = pick_terminal_theme()
            os.environ["CP_TERMINAL_THEME"] = args.theme
            print()

    # Detect unfinished projects early so the episode question below can
    # skip when a resume is likely (resume keeps the project's own number).
    _unfinished = (_scan_unfinished() if args.stage in ("all", "upload")
                   and (os.environ.get("WEB_RUN") != "1" or os.environ.get("WEB_RESUME") == "1")
                   else [])
    if os.environ.get("WEB_RUN") == "1" and os.environ.get("WEB_RESUME") == "1":
        _resume_path=Path(os.environ.get("RESUME_STATE_FILE", ""))
        if _resume_path.is_file() and _resume_path.name == "framework.json":
            try:
                _forced=json.loads(_resume_path.read_text(encoding="utf-8"))
                if isinstance(_forced,dict): _unfinished=[_forced]
            except Exception: pass
    _resume_target = _unfinished[-1] if _unfinished else None

    # Episode number: ask upfront for a fresh build so the number is locked
    # in and passed through every stage (no mid-run surprises). Skips on
    # resume (the resumed project keeps its existing episode number) and when
    # --episode is passed on the CLI.
    if args.stage in ("all", "framework") and idea and not _resume_target:
        if not args.episode:
            suggested = _next_episode_num()
            ep_raw = input(f"  Episode number [{suggested}]: ").strip()
            if ep_raw.isdigit():
                args.episode = int(ep_raw)
            elif ep_raw == "":
                args.episode = suggested
            else:
                print(f"  [WARN] not a number - using next ({suggested})")
                args.episode = suggested
            # Pre-write the counter so all stages agree on the number
            _save_episode_num(args.episode)
            print(f"  -> episode #{args.episode:03d}\n")
    if args.episode:
        os.environ["CP_EPISODE_NUM"] = str(args.episode)

    # Resume scan (Split Node style): BEFORE any build work - if this idea
    # already has a rendered video that was never uploaded, offer to resume
    # it + ask which elements to rebuild instead of regenerating everything.
    if args.stage in ("all",):
        if _resume_target:
            latest = _resume_target
            print(f"\n  [RESUME] Latest unfinished project: "
                  f"{latest.get('title', latest.get('slug'))} "
                  f"({_series_for(latest)['label']})")
            if _yn("  Resume last project? [Y/n]: ", default=True):
                _resume_idea(latest, args.minutes, args.theme)
                # Resume is terminal: the idea was already built; the user
                # asked to rebuild specific elements and that's the whole run.
                # Run upload separately when the rebuild is done.
                log("[done]")
                return
            else:
                print("  [RESUME] Skipping - continuing fresh build\n")
        elif args.stage == "upload":
            log(f"[upload] no built-but-unuploaded videos found - "
                f"nothing to upload for {idea}")
        elif not idea:
            # Resume mode but no unfinished project found
            log("[resume] no unfinished projects found - nothing to resume")
            return

    # Fresh build: only regenerate the framework if this idea doesn't have
    # one yet (a resumed idea keeps its existing framework/slug/series).
    if args.stage in ("framework", "all"):
        _existing = None
        try:
            _existing = _load_idea(idea)
        except SystemExit:
            _existing = None
        if _existing is not None and _existing.get("framework") and \
                Path(_existing["framework"]).exists():
            log(f"[framework] reusing existing framework for "
                f"'{_existing.get('title', _existing['slug'])}'")
            # Downstream stages load the framework JSON by path - point the
            # bare idea name at ideas/<slug>/framework.json.
            idea = str(_fw_path_for(_existing["slug"]))
        else:
            idea = stage_framework(idea, args.episode)

    if args.stage == "all":
        minutes = args.minutes or MINUTES_PER_VIDEO
        # idea is the framework path after stage_framework above
        try:
            _fw = _load_idea(idea)
        except SystemExit:
            _fw = None
        # CLI duration is authoritative; framework generation may omit or
        # hallucinate its own target. Persist the selected duration before any
        # downstream stage (especially music) reads it.
        if _fw is not None and args.minutes:
            _fw["target_minutes"] = int(args.minutes)
            _fw_path = Path(idea)
            _fw_path.write_text(json.dumps(_fw, indent=2, ensure_ascii=False), encoding="utf-8")
        paras = _paragraph_target(minutes, _fw)
        log("=" * 58)
        log(f"  FULL BUILD PLAN - {minutes} min video")
        log(f"  paragraphs : {paras} (1 prompt each, ~15-25s = "
            f"~{paras * 20 / 3600:.1f}h llm)")
        log(f"  tts       : {paras} whisper clips, ~1x realtime "
            f"({paras * SECONDS_PER_PARAGRAPH / 60 / 60:.1f}h audio)")
        log(f"  images    : 15 (parallel with tts)")
        log(f"  music     : title-based (Hz = binaural generator, else SA3)")
        log(f"  output    : ~{minutes / 60:.2f}h video -> youtube + discord")
        log("=" * 58)
    if args.stage in ("paragraph-ideas", "all"):
        stage_paragraph_ideas(idea, args.minutes)
    if args.stage in ("manuscript", "all"):
        stage_manuscript(idea, args.minutes)
    if args.stage in ("tts", "images", "all"):
        # tts + images run in parallel: images generate while TTS drains
        import threading
        tts_thread = threading.Thread(target=stage_tts, args=(idea,),
                                      daemon=True)
        tts_thread.start()
        if args.stage in ("images", "all"):
            stage_images(idea)
        tts_thread.join()
    if args.stage in ("music", "all"):
        stage_music(idea, args.minutes)
    if args.stage in ("visuals", "all"):
        stage_visuals(idea)
    if args.stage in ("render", "all"):
        stage_render(idea, args.theme)
    if args.stage in ("upload", "all"):
        stage_upload(idea)
    log("[done]")

if __name__ == "__main__":
    main()
