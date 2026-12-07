#!/usr/bin/env python
"""
Breeze TTS shim — PocketTTS-compatible HTTP API on port 8769.

Accepts the exact same contract every pipeline already uses:
    POST /tts   multipart  text=<str>  voice_wav=@file.wav   -> WAV bytes
    POST /tts   multipart  text=<str>  voice=<name>          -> WAV bytes
    GET  /health

Translates to a resident Breeze-TTS-2.cpp server (default :8080):
    POST /v1/audio/speech  multipart  text, ref_audio, ref_text, cfg_scale
    -> raw PCM s16le at X-Sample-Rate

Why a shim: Breeze voice cloning requires the EXACT transcript of the reference
clip, which PocketTTS never needed. This service transcribes each reference once
(faster-whisper, cached by audio sha256), normalises it to 24 kHz mono PCM16,
and reuses it forever. Callers stay untouched.

Default cfg_scale = 2.0 (Joe's preference).
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import itertools
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# ---------------------------------------------------------------- emotion
# Optional LM-Studio emotion tagging applied to incoming text. Because the shim
# only ever returns AUDIO, tags never leak into pipeline captions/SRT (those are
# built by each pipeline from its own untagged narration text).
EMOTION_ENABLED = os.environ.get("BREEZE_SHIM_EMOTION", "1") not in ("0", "false", "False", "")
# "known" (default) tags voices with a resolved register — i.e. the narration
# pipelines. "all" tags every request. "off" disables the feature entirely.
EMOTION_MODE = os.environ.get("BREEZE_SHIM_EMOTION_MODE", "known").strip().lower()
if os.environ.get("BREEZE_SHIM_EMOTION", "1") in ("all", "always"):
    EMOTION_MODE = "all"
EMOTION_MIN_CHARS = int(os.environ.get("BREEZE_SHIM_EMOTION_MIN_CHARS", "140"))

try:
    import breeze_emotion as _be
except Exception:  # pragma: no cover
    _be = None
    EMOTION_ENABLED = False

# Register is inferred from the voice reference, so every existing caller gets the
# right style with no code change. An explicit `emotion_style` form field always wins.
STYLE_BY_VOICE = {
    # Deleted Reddit Stories / Split Node — first-person true-story narration
    "split_node_joe_williams": "story",
    "split_node_story": "story",
    "split_node": "documentary",
    "split_node_intro": "documentary",
    # Crayon Lore — mythic storybook
    "crayon_narrator": "lore",
    "rat_king": "lore", "rat_oracle": "lore", "rat_pope": "lore",
    "malachi_gravetax": "lore", "salvatore": "lore", "seraphina": "lore",
    "king_reginald": "lore", "nonna_rosa": "lore",
    "vittorio_bellacorte": "lore", "tonio": "lore",
    "tay_zonday": "lore",
    # Crayon Diet — bickering debate show
    "duck_pope": "debate", "duck_pope_deep": "debate", "big_tony": "debate",
    "broccolini_biceps": "debate", "bro_tech": "debate",
    "skibidi_sarah": "debate", "sarah": "debate",
    "rat_king_theo_von": "debate", "investor": "debate",
    # Consciousness Protocol — sleep-meditation narration (whisper clones) and
    # the calmer brain-hack explainer voices (robots).
    "whispera": "meditation", "whisperb": "meditation", "whisperc": "meditation",
    "robota": "meditation", "robotb": "meditation", "robotc": "meditation",
}


def _style_for(voice_name: str, explicit: str = "") -> str:
    """Resolve the emotion register for a voice.

    Returns "" when nothing matches — the caller then decides whether unlabelled
    voices should still be tagged (chat/bot voices are not narration).
    """
    if explicit and explicit.strip():
        return explicit.strip()
    leaf = os.path.splitext(os.path.basename(voice_name or ""))[0].lower()
    if leaf in STYLE_BY_VOICE:
        return STYLE_BY_VOICE[leaf]
    # Prefix match covers variants like duck_pope_deep_young / big_tony_young.
    for key, style in STYLE_BY_VOICE.items():
        if leaf.startswith(key) or key.startswith(leaf):
            return style
    return ""

# ---------------------------------------------------------------- config
# One or more breeze-server instances, comma separated. Generation in Breeze is 15 sequential
# single-token depth graphs per frame, i.e. latency/dispatch bound rather than bandwidth bound
# (shrinking the depth weights 4x buys only ~15% throughput), so the GPU idles between kernels and
# two instances on one card overlap well. Each request is handed to an idle instance.
BREEZE_SERVERS = [
    s.strip().rstrip("/")
    for s in os.environ.get(
        "BREEZE_SERVERS", os.environ.get("BREEZE_SERVER", "http://127.0.0.1:8768")
    ).split(",")
    if s.strip()
]
# Used when a caller names an emotion register we have no guidance for.
CFG_SCALE = float(os.environ.get("BREEZE_CFG_SCALE", "2.0"))
# Guidance is a second (unconditioned) backbone pass, so cfg > 1 costs ~23% throughput. It is worth
# it for narrated story delivery and pointless for chat replies, which no caller ever steered:
#   * story  = Deleted Reddit Stories / Split Node narration (the register that wants emphasis)
#   * chat   = unlabelled voices: Discord bots, Fanvue replies, casual chat
# Any other register (lore, debate, meditation, documentary) keeps BREEZE_CFG_SCALE.
CFG_BY_STYLE = {
    "story": float(os.environ.get("BREEZE_CFG_STORY", "3.0")),
    "chat": float(os.environ.get("BREEZE_CFG_CHAT", "1.0")),
    # GEKZ Radio news read: tag guidance as strong as story narration, because
    # the excited register only bites at cfg 2-3.
    "excited": float(os.environ.get("BREEZE_CFG_STORY", "3.0")),
}


def _emotion_lane() -> tuple[bool, str, str]:
    """(requires_llm, lane, model) for the emotion engine that is ACTUALLY active.

    Only the lm/auto/hybrid engines need a language model. The default keyword
    engine is fully deterministic and calls nothing, so it must never be
    reported as depending on a model - and the stack must never refuse to start
    over a model it is not going to use.
    """
    engine = ((_be.engine() if _be else "") or "").strip().lower()
    if engine in ("", "off", "none", "keywords", "keyword", "kw", "rules"):
        return False, "none", ""
    prov = (os.environ.get("LLM_LOCAL_PROVIDER")
            or os.environ.get("LLM_PROVIDER") or "bonsai").strip().lower()
    if prov == "codex":          # codex is narrative-only; aux calls still use Bonsai
        prov = "bonsai"
    if prov in ("bonsai", "local-bonsai", "bonsai-27b"):
        # Bonsai is opt-in; every other local name means the Gemma cpp server.
        return True, "bonsai", (os.environ.get("LLM_MODEL") or "bonsai-27b-q1_0").strip()
    return True, "gemma-cpp", (os.environ.get("BREEZE_EMOTION_MODEL") or "").strip()
SHIM_PORT = int(os.environ.get("BREEZE_SHIM_PORT", "8769"))
# Hard ceiling on generated frames, 12.5 frames per second of audio.
# 1000 frames = 80 s, clear of the longest narration paragraph measured (59.04 s / 737 frames).
# Keep it tight: the KV canvas is allocated at this size for the whole request and doubled when
# cfg runs a second branch, so every frame of headroom is GPU memory held for nothing.
MAX_NEW_TOKENS = int(os.environ.get("BREEZE_MAX_NEW_TOKENS", "1000"))
REQUEST_TIMEOUT = int(os.environ.get("BREEZE_TIMEOUT", "3600"))

CACHE_DIR = os.environ.get(
    "BREEZE_CACHE",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "breeze_cache"),
)
os.makedirs(CACHE_DIR, exist_ok=True)
REF_DIR = os.path.join(CACHE_DIR, "refs")
os.makedirs(REF_DIR, exist_ok=True)
INDEX_PATH = os.path.join(CACHE_DIR, "index.json")

# Voice reference search paths (first hit wins) for named-voice lookups.
VOICE_SEARCH_DIRS = [
    os.path.expanduser("~/.hermes/voice-refs"),
    r"F:/aaaaaVIBECODING/System Breakers/voice_refs",
    r"F:/aaaaaVIBECODING/System Breakers/Crayon Lore/voice_refs",
    r"F:/aaaaaVIBECODING/System Breakers/Crayon Diet/voice_refs",
    r"F:/aaaaaVIBECODING/System Breakers/Consciousness Protocol/voice_refs",
    r"F:/aaaaaVIBECODING/System Breakers/Deleted Reddit Stories/voice_refs",
    r"F:/aaaaaVIBECODING/System Breakers/Shorts/voice_refs",
]

FFMPEG = os.environ.get("BREEZE_FFMPEG", "ffmpeg")

# ---------------------------------------------------------------- state
_index_lock = threading.Lock()
_voice_lock = threading.Lock()   # serialises registering a reference on a backend
_whisper = None
_whisper_lock = threading.Lock()

# one lock per breeze-server: a request must never be in flight on an instance twice, and the
# instance only needs to be told about a reference voice once.
_backend_locks = [threading.Lock() for _ in BREEZE_SERVERS]
_backend_rr = itertools.count()
_health_cache: dict[str, tuple[float, bool]] = {}
_health_lock = threading.Lock()


def _backend_alive(base: str, ttl: float = 10.0) -> bool:
    """Cached liveness probe, so a dead instance is skipped instead of hanging a request."""
    now = time.time()
    with _health_lock:
        hit = _health_cache.get(base)
    if hit and now - hit[0] < ttl:
        return hit[1]
    ok = False
    try:
        with urllib.request.urlopen(base + "/health", timeout=3) as resp:
            ok = resp.status == 200
    except Exception:
        ok = False
    with _health_lock:
        _health_cache[base] = (now, ok)
    return ok


def _mark_dead(base: str) -> None:
    with _health_lock:
        _health_cache[base] = (0.0, False)


@contextlib.contextmanager
def _pick_backend():
    """Hand out an idle breeze-server, or wait for the next one to free up."""
    n = len(BREEZE_SERVERS)
    start = next(_backend_rr) % n
    order = [(start + i) % n for i in range(n)]
    alive = [idx for idx in order if _backend_alive(BREEZE_SERVERS[idx])]
    if alive:
        order = alive
    for idx in order:
        if _backend_locks[idx].acquire(blocking=False):
            try:
                yield BREEZE_SERVERS[idx]
            finally:
                _backend_locks[idx].release()
            return
    idx = order[0]
    _backend_locks[idx].acquire()
    try:
        yield BREEZE_SERVERS[idx]
    finally:
        _backend_locks[idx].release()


def _load_index() -> dict:
    try:
        with open(INDEX_PATH, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return {}


def _save_index(idx: dict) -> None:
    tmp = INDEX_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(idx, fh, indent=1)
    os.replace(tmp, INDEX_PATH)


INDEX = _load_index()


# ---------------------------------------------------------------- colour
# VT sequences need ENABLE_VIRTUAL_TERMINAL_PROCESSING on the console. Turn it
# on for our own handle rather than depending on colorama or a registry tweak,
# and fall back to plain text when that is impossible (piped output, NO_COLOR,
# an old console) so a redirected log never fills with escape garbage.

_TTY = False


def _enable_vt() -> bool:
    global _TTY
    if os.environ.get("NO_COLOR") or os.environ.get("BREEZE_COLOR", "1") == "0":
        return False
    try:
        if not sys.stdout.isatty():
            return False
    except Exception:
        return False
    try:
        import ctypes
        k = ctypes.windll.kernel32
        handle = k.GetStdHandle(-11)
        mode = ctypes.c_ulong()
        if not k.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        _TTY = bool(k.SetConsoleMode(handle, mode.value | 0x0004))
        return _TTY
    except Exception:
        return False


COLOUR = _enable_vt()

RESET = "\033[0m" if COLOUR else ""
BOLD = "\033[1m" if COLOUR else ""
DIM = "\033[2m" if COLOUR else ""
CYAN = "\033[96m" if COLOUR else ""
GREEN = "\033[92m" if COLOUR else ""
YELLOW = "\033[93m" if COLOUR else ""
RED = "\033[91m" if COLOUR else ""
MAGENTA = "\033[95m" if COLOUR else ""
GREY = "\033[90m" if COLOUR else ""
WHITE = "\033[97m" if COLOUR else ""


def _encodable(ch: str) -> bool:
    try:
        ch.encode(sys.stdout.encoding or "utf-8")
        return True
    except Exception:
        return False


# Block characters when the console can render them (cp437/utf-8 both can),
# plain ASCII otherwise. Joe's consoles have historically garbled Unicode, so
# this is checked rather than assumed.
BAR_FULL = "\u2588" if _encodable("\u2588") else "="
BAR_EMPTY = "\u2591" if _encodable("\u2591") else " "


def log(msg: str) -> None:
    """One colour-coded log line.

    Colour is chosen from the message itself so every existing call site gets
    it without being rewritten: calls cyan, the emotion round-trip violet/green,
    completions green, failures red, warnings yellow.
    """
    if not COLOUR:
        print(f"[breeze-shim] {msg}", flush=True)
        return
    low = msg.lower()
    if low.startswith("[call]"):
        body = f"{CYAN}{BOLD}{msg}{RESET}"
    elif low.startswith("[emotion] ->"):
        body = f"{MAGENTA}{msg}{RESET}"
    elif low.startswith("[emotion] <-"):
        body = f"{GREEN}{msg}{RESET}" if "tags=" in low else f"{GREY}{msg}{RESET}"
    elif low.startswith("[emotion]"):
        body = f"{GREY}{msg}{RESET}"
    elif low.startswith("[done]"):
        body = f"{GREEN}{BOLD}{msg}{RESET}"
    elif low.startswith("[fail]") or "error" in low:
        body = f"{RED}{BOLD}{msg}{RESET}"
    elif low.startswith("[warn]") or "warn" in low:
        body = f"{YELLOW}{msg}{RESET}"
    else:
        body = f"{WHITE}{msg}{RESET}"
    print(f"{GREY}[breeze-shim]{RESET} {body}", flush=True)


# ---------------------------------------------------------------- progress
# The console wants to be a live view of what the shim is doing: when a call
# arrives, when the emotion pass talks to the LLM and what came back, and how
# far through an audio generation it is. The backend returns the WAV in a
# single response, so there are no bytes to count - the bar is therefore an
# ESTIMATE derived from the text length against the measured read rate, and it
# is labelled as such rather than pretending to be measured progress.

_WORDS_PER_SEC = 3.08        # measured on this clone: 50 words -> 16.24 s
_GEN_RTF = 0.5               # measured: 430 s of generation for a 231 s clip
_BAR_WIDTH = 34


def _est_clip_seconds(text: str) -> float:
    words = max(1, len([w for w in text.split() if w.strip()]))
    return max(1.0, words / _WORDS_PER_SEC)


def _bar(pct: float, done: bool = False) -> str:
    """A two-tone bar: filled region bright, remaining region dim."""
    pct = max(0.0, min(1.0, pct))
    filled = int(_BAR_WIDTH * pct)
    core = BAR_FULL * filled + BAR_EMPTY * (_BAR_WIDTH - filled)
    if not COLOUR:
        return "[" + core + "]"
    tint = GREEN if done else CYAN
    return f"{GREY}[{RESET}{tint}{core}{RESET}{GREY}]{RESET}"


def _progress_ticker(stop: "threading.Event", est_clip: float, started: float) -> None:
    """Rewrite one console line while a generation is in flight."""
    est_gen = max(1.0, est_clip / _GEN_RTF)
    while not stop.wait(0.5):
        elapsed = time.time() - started
        pct = min(0.95, elapsed / est_gen)      # never claim 100% before it is done
        eta = max(0.0, est_gen - elapsed)
        print(
            f"\r{GREY}[breeze-shim]{RESET} {DIM}generating{RESET} {_bar(pct)} "
            f"{CYAN}{pct * 100:3.0f}%{RESET} {WHITE}~{est_clip:.1f}s{RESET} audio "
            f"{GREY}elapsed {elapsed:5.1f}s  eta {eta:5.1f}s{RESET}   ",
            end="", flush=True,
        )


def _clear_progress() -> None:
    print("\r" + " " * 110 + "\r", end="", flush=True)


def _finish_progress(clip_s: float, gen_s: float) -> None:
    """Close the progress line out at 100%.

    The bar is an estimate built from the text length, so a fast render can beat
    it and leave the line stranded part-way (a 29% bar against finished work
    reads as a failure). Whatever the estimate said, the last thing printed for
    a completed render is a full green bar.
    """
    print(
        f"\r{GREY}[breeze-shim]{RESET} {DIM}generating{RESET} {_bar(1.0, done=True)} "
        f"{GREEN}{BOLD}100%{RESET} {GREEN}{clip_s:.1f}s audio  finished in {gen_s:.1f}s{RESET}   ",
        flush=True,
    )
    print()


# ---------------------------------------------------------------- audio
def _normalise_ref(data: bytes, tag: str) -> str:
    """Write reference audio as 24 kHz mono PCM16 WAV. Returns path."""
    out = os.path.join(REF_DIR, f"{tag}.wav")
    if os.path.isfile(out) and os.path.getsize(out) > 1000:
        return out
    with tempfile.NamedTemporaryFile(suffix=".bin", delete=False) as fh:
        fh.write(data)
        src = fh.name
    try:
        proc = subprocess.run(
            [FFMPEG, "-y", "-v", "error", "-i", src,
             "-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", out],
            capture_output=True,
        )
        if proc.returncode != 0 or not os.path.isfile(out):
            raise RuntimeError(
                f"ffmpeg failed on reference audio: {proc.stderr.decode(errors='replace')[:300]}"
            )
    finally:
        try:
            os.unlink(src)
        except OSError:
            pass
    return out


def _get_whisper():
    global _whisper
    with _whisper_lock:
        if _whisper is None:
            from faster_whisper import WhisperModel
            log("loading faster-whisper (cpu/int8) for reference transcripts")
            _whisper = WhisperModel("base.en", device="cpu", compute_type="int8")
        return _whisper


def _transcribe(path: str) -> str:
    model = _get_whisper()
    segments, _ = model.transcribe(path, language="en", vad_filter=False)
    return " ".join(s.text.strip() for s in segments).strip()


def _ref_text_for(audio: bytes, tag: str, provided: str | None) -> str:
    if provided and provided.strip():
        return provided.strip()
    with _index_lock:
        entry = INDEX.get(tag, {})
        if entry.get("ref_text"):
            return entry["ref_text"]
    path = _normalise_ref(audio, tag)
    text = _transcribe(path)
    with _index_lock:
        INDEX.setdefault(tag, {})["ref_text"] = text
        INDEX[tag]["ref_wav"] = path
        _save_index(INDEX)
    log(f"transcribed reference {tag}: {text[:90]!r}")
    return text


def _find_voice_file(name: str) -> str | None:
    for base in VOICE_SEARCH_DIRS:
        for cand in (f"{name}.wav", f"{name}"):
            p = os.path.join(base, cand)
            if os.path.isfile(p) and os.path.getsize(p) > 1000:
                return p
    return None


def _cfg_for_style(style: str) -> float:
    """Guidance for an emotion register. Unlabelled voices are chat: never steered."""
    if not style:
        return CFG_BY_STYLE.get("chat", CFG_SCALE)
    return CFG_BY_STYLE.get(style, CFG_SCALE)


def _forget_voice(base: str, tag: str) -> None:
    """Drop a remembered voice id (the backend restarted, or changed model)."""
    with _index_lock:
        entry = INDEX.get(tag)
        if entry and f"voice_id:{base}" in entry:
            entry.pop(f"voice_id:{base}", None)
            _save_index(INDEX)


def _voice_id_for(base: str, ref_path: str, ref_text: str, tag: str) -> str | None:
    """Register this reference on `base` once, then clone by id.

    /v1/audio/speech only consults the server's voice cache when it is given a voice_id. With
    ref_audio attached it re-encodes the reference on EVERY request, which upstream measures at
    ~650 ms and which here is paid once per clip in a 100+ clip episode. Cached voices live in the
    server process, so each instance is registered once and the id is remembered per instance.
    """
    key = f"voice_id:{base}"
    with _index_lock:
        vid = INDEX.get(tag, {}).get(key)
    if vid:
        return vid
    with _voice_lock:
        with _index_lock:
            vid = INDEX.get(tag, {}).get(key)
        if vid:
            return vid
        try:
            with open(ref_path, "rb") as fh:
                data = fh.read()
            body, ctype = _encode_multipart(
                {"ref_text": ref_text},
                {"ref_audio": (os.path.basename(ref_path), data)},
            )
            req = urllib.request.Request(
                base + "/v1/voices", data=body,
                headers={"Content-Type": ctype}, method="POST",
            )
            deadline = time.time() + 300
            while True:
                try:
                    with urllib.request.urlopen(req, timeout=300) as resp:
                        info = json.loads(resp.read().decode("utf-8", "replace"))
                    break
                except urllib.error.HTTPError as exc:
                    if exc.code == 409 and time.time() < deadline:
                        time.sleep(1.0)  # that instance is generating; wait its turn
                        continue
                    raise
            vid = (info or {}).get("id")
        except Exception as exc:  # noqa: BLE001 - a missing cache must never block synthesis
            log(f"voice registration on {base} failed ({exc}); sending the reference per request")
            return None
        if not vid:
            return None
        with _index_lock:
            INDEX.setdefault(tag, {})[key] = vid
            _save_index(INDEX)
        log(f"registered voice {vid} on {base} for {tag} (reference encode now skipped)")
        return vid


def _pcm_to_wav(pcm: bytes, rate: int) -> bytes:
    """Wrap raw s16le PCM in a RIFF/WAVE container."""
    import struct

    n = len(pcm)
    hdr = b"RIFF" + struct.pack("<I", 36 + n) + b"WAVEfmt "
    hdr += struct.pack("<IHHIIHH", 16, 1, 1, rate, rate * 2, 2, 16)
    hdr += b"data" + struct.pack("<I", n)
    return hdr + pcm


# ---------------------------------------------------------------- multipart
def _parse_multipart(body: bytes, ctype: str):
    """Return (fields, files) where files maps name -> (filename, bytes)."""
    m = re.search(r"boundary=([^;]+)", ctype or "")
    if not m:
        raise ValueError("no multipart boundary")
    boundary = m.group(1).strip().strip('"').encode()
    fields: dict[str, str] = {}
    files: dict[str, tuple[str, bytes]] = {}
    for part in body.split(b"--" + boundary):
        if not part.strip() or part.strip() == b"--":
            continue
        if b"\r\n\r\n" not in part:
            continue
        raw_head, payload = part.split(b"\r\n\r\n", 1)
        payload = payload.rstrip(b"\r\n")
        head = raw_head.decode("utf-8", "replace")
        name_m = re.search(r'name="([^"]*)"', head)
        if not name_m:
            continue
        name = name_m.group(1)
        fn_m = re.search(r'filename="([^"]*)"', head)
        if fn_m is not None:
            files[name] = (fn_m.group(1) or name, payload)
        else:
            fields[name] = payload.decode("utf-8", "replace").strip()
    return fields, files


def _encode_multipart(fields: dict, files: dict) -> tuple[bytes, str]:
    boundary = "----breeze" + hashlib.md5(str(time.time()).encode()).hexdigest()
    out = bytearray()
    for k, v in fields.items():
        out += f"--{boundary}\r\n".encode()
        out += f'Content-Disposition: form-data; name="{k}"\r\n\r\n'.encode()
        out += str(v).encode() + b"\r\n"
    for k, (fname, data) in files.items():
        out += f"--{boundary}\r\n".encode()
        out += (
            f'Content-Disposition: form-data; name="{k}"; filename="{fname}"\r\n'
            "Content-Type: application/octet-stream\r\n\r\n"
        ).encode()
        out += data + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={boundary}"


# ---------------------------------------------------------------- generate
class _VoiceMissing(RuntimeError):
    """The backend does not hold the cached voice id any more (restart / model swap)."""


def breeze_generate(text: str, ref_wav_path: str, ref_text: str,
                    cfg_scale: float = None, seed: int = 42,
                    base: str = None, voice_id: str = None,
                    instruction: str | None = None) -> bytes:
    """Call one Breeze server, return WAV bytes. Handles 409-busy by waiting."""
    cfg = CFG_SCALE if cfg_scale is None else cfg_scale
    base = (base or BREEZE_SERVERS[0]).rstrip("/")
    fields = {
        "text": text,
        "cfg_scale": cfg,
        "seed": seed,
    }
    if instruction and instruction.strip():
        fields["instruction"] = instruction.strip()
    files = {}
    if voice_id:
        # the instance already holds the encoded reference: no upload, no reference encode
        fields["voice_id"] = voice_id
    else:
        with open(ref_wav_path, "rb") as fh:
            ref_bytes = fh.read()
        fields["ref_text"] = ref_text
        files["ref_audio"] = (os.path.basename(ref_wav_path), ref_bytes)
    if MAX_NEW_TOKENS:
        fields["max_new_tokens"] = MAX_NEW_TOKENS
    # An optional instruction enables documented voice-direction mode (clone + direction).
    # Leaving it unset preserves the existing clone-only behavior.
    body, ctype = _encode_multipart(fields, files)
    url = base + "/v1/audio/speech"

    deadline = time.time() + REQUEST_TIMEOUT
    last_err = None
    conn_failures = 0
    while time.time() < deadline:
        req = urllib.request.Request(
            url, data=body, headers={"Content-Type": ctype}, method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT) as resp:
                rate = int(resp.headers.get("X-Sample-Rate", "24000") or 24000)
                pcm = resp.read()
            if not pcm:
                raise RuntimeError("empty audio from Breeze server")
            return _pcm_to_wav(pcm, rate)
        except urllib.error.HTTPError as exc:
            last_err = exc
            if exc.code == 409:  # busy
                time.sleep(0.25)
                continue
            detail = exc.read().decode("utf-8", "replace")[:300]
            if exc.code == 404 and voice_id:
                raise _VoiceMissing(detail) from exc
            raise RuntimeError(f"breeze server HTTP {exc.code}: {detail}") from exc
        except Exception as exc:  # noqa: BLE001
            last_err = exc
            conn_failures += 1
            if conn_failures >= 3:
                # a stopped instance must fail the request instead of hanging it for an hour
                _mark_dead(base)
                raise RuntimeError(f"breeze server {base} unreachable: {exc}") from exc
            time.sleep(0.5)
            continue
    raise RuntimeError(f"breeze generation failed: {last_err}")


# ---------------------------------------------------------------- server
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # quieter
        log(fmt % args)

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        if self.path.rstrip("/") in ("/health", "/healthz"):
            states = {}
            for base in BREEZE_SERVERS:
                try:
                    with urllib.request.urlopen(base + "/health", timeout=5) as resp:
                        states[base] = resp.status == 200
                except Exception:
                    states[base] = False
            up = sum(1 for v in states.values() if v)
            ok = up > 0  # usable while at least one instance answers
            payload = json.dumps({
                "status": "ok" if ok else "degraded",
                "engine": "breeze-tts-2-q8_0",
                "backend": BREEZE_SERVERS[0],
                "backend_ok": ok,
                "backends": BREEZE_SERVERS,
                "backends_ok": states,
                "instances": len(BREEZE_SERVERS),
                "instances_up": up,
                "cfg_scale": CFG_SCALE,
                "cfg_scale_story": CFG_BY_STYLE.get("story"),
                "cfg_scale_chat": CFG_BY_STYLE.get("chat"),
                "max_new_tokens": MAX_NEW_TOKENS,
                "emotion_tags": bool(EMOTION_ENABLED),
                "emotion_engine": _be.engine() if _be else None,
                "emotion_mode": EMOTION_MODE,
                # `emotion_model` used to report the BREEZE_EMOTION_MODEL env var
                # unconditionally, which was an LM Studio leftover and made the
                # keyword engine look like it was driving a model. Report what
                # the ACTIVE engine actually needs instead.
                "emotion_requires_llm": _emotion_lane()[0],
                "emotion_llm_lane": _emotion_lane()[1],
                "emotion_model": _emotion_lane()[2],
                "emotion_min_chars": EMOTION_MIN_CHARS,
                "service": "breeze-shim",
            }).encode()
            return self._send(200 if ok else 503, payload, "application/json")
        if self.path.rstrip("/") == "/voices":
            names = []
            for base in VOICE_SEARCH_DIRS:
                if os.path.isdir(base):
                    for f in os.listdir(base):
                        if f.lower().endswith(".wav"):
                            names.append(os.path.splitext(f)[0])
            return self._send(200, json.dumps(sorted(set(names))).encode(),
                              "application/json")
        return self._send(404, b"not found", "text/plain")

    def do_POST(self):  # noqa: N802
        if self.path.rstrip("/") not in ("/tts", "/generate", "/v1/audio/speech"):
            return self._send(404, b"not found", "text/plain")
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        try:
            fields, files = _parse_multipart(body, self.headers.get("Content-Type", ""))
        except Exception as exc:  # noqa: BLE001
            return self._send(400, str(exc).encode(), "text/plain")

        text = (fields.get("text") or "").strip()
        if not text:
            return self._send(400, b"text is required", "text/plain")

        # Resolve reference voice -> (audio bytes or path, provided transcript)
        ref_audio_bytes = None
        ref_path = None
        voice_label = ""
        provided_text = fields.get("ref_text") or None
        instruction = (fields.get("instruction") or "").strip() or None

        for key in ("voice_wav", "ref_audio", "audio", "voice_sample"):
            if key in files:
                ref_audio_bytes = files[key][1]
                voice_label = files[key][0] or key
                break

        if ref_audio_bytes is None:
            name = (fields.get("voice") or fields.get("voice_url")
                    or fields.get("speaker") or "").strip()
            if name:
                ref_path = _find_voice_file(name)
                if not ref_path:
                    return self._send(404, f"voice {name!r} not found".encode(),
                                      "text/plain")
                voice_label = name
        if ref_audio_bytes is None and ref_path is None:
            return self._send(
                400,
                b"no reference voice: pass voice_wav file or voice=<name>",
                "text/plain",
            )

        # Paragraph-level emotion tagging. Audio only — the caller's own text
        # (used for captions/SRT) is never modified. Callers opt out with
        # emotion=0; the register is inferred from the voice reference unless
        # emotion_style is passed explicitly.
        skip_emotion = str(fields.get("emotion", "")).strip().lower() in (
            "0", "false", "no", "off"
        )
        style = _style_for(voice_label,
                           fields.get("emotion_style") or fields.get("style") or "")
        # Keep the caller's declared register: the tagging block below promotes unlabelled voices
        # to "story" when EMOTION_MODE=all, and that must not change the guidance they get.
        declared_style = style
        # Unlabelled voices (Discord bots, chat replies) are not narration, so
        # they are only tagged when the caller asks or EMOTION_MODE=all. This
        # keeps an LM round-trip and spoken "(sigh)" out of casual chat.
        want = bool(style) or EMOTION_MODE == "all"
        if EMOTION_ENABLED and not skip_emotion and want and len(text) >= EMOTION_MIN_CHARS:
            style = style or "story"
            needs_llm, lane, lane_model = _emotion_lane()
            t_emo = time.time()
            if needs_llm:
                log(f"[emotion] -> LLM {lane}" + (f" ({lane_model})" if lane_model else "")
                    + f" | style={style} | {len(text)} chars")
            else:
                log(f"[emotion] keyword tagger (no LLM call) | style={style}")
            try:
                tagged = _be.tag_paragraph(text, style=style)
                if tagged and tagged != text:
                    text = tagged
                    log(f"[emotion] <- {time.time() - t_emo:.2f}s | tags={_be.tags_in(tagged)}")
                else:
                    log(f"[emotion] <- {time.time() - t_emo:.2f}s | no delivery cues, left untagged")
            except Exception as exc:  # noqa: BLE001 — never block synthesis
                log(f"[emotion] skipped after {time.time() - t_emo:.2f}s: {exc}")

        tag = hashlib.sha256(
            ref_audio_bytes if ref_audio_bytes is not None
            else open(ref_path, "rb").read()
        ).hexdigest()[:24]

        try:
            if ref_path is None:
                ref_path = _normalise_ref(ref_audio_bytes, tag)
            else:
                with open(ref_path, "rb") as fh:
                    tag = hashlib.sha256(fh.read()).hexdigest()[:24]
                ref_path = _normalise_ref(open(ref_path, "rb").read(), tag)
            ref_text = _ref_text_for(
                open(ref_path, "rb").read(), tag, provided_text
            )
            # Guidance follows the declared register: story narration wants cfg 3, chat voices
            # (Discord/Fanvue/GEKZ bots) want none at all, everything else the shim default.
            cfg = float(fields.get("cfg_scale") or _cfg_for_style(declared_style))
            seed = int(fields.get("seed") or 42)
            est_clip = _est_clip_seconds(text)
            log(f"[call] {len(text)} chars | voice={voice_label or os.path.basename(ref_path)}"
                f" | style={declared_style or '-'} | cfg={cfg} | ~{est_clip:.1f}s expected")
            t0 = time.time()
            stop_tick = threading.Event()
            ticker = threading.Thread(target=_progress_ticker,
                                      args=(stop_tick, est_clip, t0), daemon=True)
            ticker.start()
            try:
                with _pick_backend() as base:
                    vid = _voice_id_for(base, ref_path, ref_text, tag)
                    try:
                        wav = breeze_generate(text, ref_path, ref_text, cfg, seed,
                                              base=base, voice_id=vid,
                                              instruction=instruction)
                    except _VoiceMissing:
                        # that instance no longer holds the voice (restart / model swap)
                        _forget_voice(base, tag)
                        vid = _voice_id_for(base, ref_path, ref_text, tag)
                        wav = breeze_generate(text, ref_path, ref_text, cfg, seed,
                                              base=base, voice_id=None,
                                              instruction=instruction)
            finally:
                stop_tick.set()
                ticker.join(timeout=2)
                _clear_progress()
            gen_s = time.time() - t0
            clip_s = max(0, len(wav) - 44) / 2.0 / 24000.0
            rate = f"{clip_s / gen_s:.2f}x" if gen_s > 0 else "n/a"
            _finish_progress(clip_s, gen_s)
            log(f"[done] clip {clip_s:.1f}s | gen {gen_s:.1f}s | {rate} | "
                f"{len(wav) // 1024} KB | {base}")
        except Exception as exc:  # noqa: BLE001
            log(f"ERROR: {exc}")
            return self._send(500, f"error: {exc}".encode(), "text/plain")

        return self._send(200, wav, "audio/wav")


def main() -> int:
    # Warm the ref index so /health is meaningful.
    log(f"listening on 127.0.0.1:{SHIM_PORT} -> {', '.join(BREEZE_SERVERS)} "
        f"(cfg_scale={CFG_SCALE}, story={CFG_BY_STYLE.get('story')}, "
        f"chat={CFG_BY_STYLE.get('chat')}, max_new={MAX_NEW_TOKENS}, cache={CACHE_DIR})")
    _needs, _lane, _lane_model = _emotion_lane()
    if _needs:
        log(f"emotion: engine={_be.engine() if _be else 'off'} -> needs the {_lane} LLM"
            + (f" ({_lane_model})" if _lane_model else ""))
    else:
        log(f"emotion: engine={_be.engine() if _be else 'off'} -> no LLM required")
    if not os.path.isfile(os.path.join(CACHE_DIR, "index.json")):
        log("no reference index yet — first request per voice will transcribe it")
    srv = ThreadingHTTPServer(("127.0.0.1", SHIM_PORT), Handler)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
