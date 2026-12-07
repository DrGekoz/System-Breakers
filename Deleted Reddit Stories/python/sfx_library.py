"""Strict source-only sound library for Deleted Reddit Stories.

One-shot SFX may come only from
``cache/sfx_library/torrent-grab-retry/Ghosthack x Boom Library - Sound FX & Foley Bundle``.
Ambience loops may come only from ``cache/sfx_library/loops/ambient_loop_review``.
No generated cache audio, other loop folder, or external ambience file is eligible.

Source audio is never modified. Final-mix mastering sets one-shot SFX to -9 dB
(-10 dB under narration), ambience to -11 dB (-12 dB under narration),
and music to -13 dB (-14 dB under narration). See render_episode_chunked.py.

A missing or unapproved sound is omitted and recorded; this module never
substitutes generated or out-of-list audio.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))
from ffmpeg_tools import FFMPEG, FFPROBE  # noqa: E402

ROOT = HERE.parent
CACHE_DIR = ROOT / "cache" / "sfx_library"
INDEX_FILE = CACHE_DIR / "index.json"
WAV_DIR = CACHE_DIR / "wav"
LOOPS_DIR = CACHE_DIR / "loops"
AMBIENCE_REVIEW_DIR = LOOPS_DIR / "ambient_loop_review"
SFX_SOURCE_ROOT = CACHE_DIR / "torrent-grab-retry" / "Ghosthack x Boom Library - Sound FX & Foley Bundle"
# Joe-approved canonical rain bed from the Split Node web UI; preserve the
# original asset and only process derived loop/filter copies.
SPLIT_NODE_WEBSITE_RAIN = ROOT / "web" / "assets" / "sfx" / "rain-ambience.wav"
# Pre-clean backups of generated one-shots (leading silence trimmed at birth).
RAW_DIR = CACHE_DIR / "raw"
# Derived periodic renders: one hit every N seconds across a beat (a dripping
# tap is "water drop" every 2.5 s). Derived, never indexed - like __loop.wav.
REPEATS_DIR = CACHE_DIR / "repeats"

AUDIOCRAFT_DIR = Path(os.environ.get(
    "DRS_AUDIOCRAFT_DIR", r"F:/aaaaaVIBECODING/audiocraft"))
# Prefer the C: SSD venv: the F: one works, but torch imports off the 7200rpm
# HDD take 7+ minutes cold (measured 2026-10-08) versus ~30s from the SSD.
_FAST_VENV = Path(r"C:/Users/josep/audiocraft-venv/Scripts/python.exe")
_SLOW_VENV = AUDIOCRAFT_DIR / ".venv" / "Scripts" / "python.exe"
VENV_PY = Path(os.environ.get(
    "DRS_AUDIOCRAFT_PY", str(_FAST_VENV if _FAST_VENV.exists() else _SLOW_VENV)))
CLI = Path(os.environ.get("DRS_AUDIOCRAFT_CLI", str(AUDIOCRAFT_DIR / "sfx_gen_cli.py")))
AUDIOCRAFT_CACHE = Path(os.environ.get(
    "DRS_AUDIOCRAFT_CACHE", str(AUDIOCRAFT_DIR / "cache")))

MODEL = os.environ.get("DRS_SFX_MODEL", "facebook/audiogen-medium")


def _write_silence_bed(path: Path, seconds: float, sample_rate: int = 16000) -> None:
    """Write an explicit silent WAV: the correct artefact for a 'silence' cue."""
    path.parent.mkdir(parents=True, exist_ok=True)
    _run_ffmpeg(
        [FFMPEG, "-y", "-v", "error", "-f", "lavfi", "-i",
         f"anullsrc=channel_layout=mono:sample_rate={sample_rate}",
         "-t", f"{max(0.2, float(seconds)):.3f}", "-c:a", "pcm_s16le", str(path)],
        "write silence bed")


# A cue whose PROMPT asks for an absence of sound cannot be rendered as audio -
# AudioGen returns digital silence for it on every seed. Such a cue resolves to a
# deliberate silence bed instead of failing the sound stage.
_SILENCE_PROMPT_RE = re.compile(
    r"\b(silen\w*|hush\w*|muted|mute|quiet\w*|stillness|no sound|dead air|"
    r"nothing but silence)\b", re.I)


def _run_ffmpeg(cmd: list, label: str) -> None:
    """Run ffmpeg and RAISE with its stderr on failure.

    `subprocess.run(..., check=True, capture_output=True)` hides the reason: the
    EP26 cue failures (2026-10-09) surfaced only as
    `returned non-zero exit status 4294967262`, and the real message
    ("Value -1.000000 for parameter 'I' out of range [-70 - -5]") took a manual
    re-run to find. Never swallow ffmpeg's stderr again.
    """
    proc = subprocess.run([str(c) for c in cmd], capture_output=True, text=True)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout or "")[-600:].strip()
        raise RuntimeError(f"{label} failed (rc={proc.returncode}): {tail}")

# Round requested durations UP to these buckets so "a knock" requested at 2.2s
# and at 3.0s share ONE cached asset.
SFX_BUCKETS = [3.0, 5.0, 8.0, 12.0, 20.0, 30.0]
AMBIENCE_BUCKET = 30.0
# AudioGen-medium fp16 + codec + torch context measured at ~6.6 GB on the
# RTX 3070 (2026-10-08): the card fits it ALONE next to the desktop, never
# next to the 4.1 GB Higgs server.
VRAM_NEED_MIB = int(os.environ.get("DRS_SFX_VRAM_MIB", "6000"))
GEN_TIMEOUT = float(os.environ.get("DRS_SFX_GEN_TIMEOUT", "3600"))

# Higgs Audio v3 listens on :8090 (backend) and :8769 (compat shim). :8768 was the
# retired Breeze backend and must never be probed again.
BREEZE_PORTS = (8090, 8769)
BREEZE_START_BAT = ROOT / "tools" / "drs_breeze_start.bat"


# ------------------------------------------------------------------ prompts
_STRIP_PREFIX = re.compile(
    r"^(?:a|an|the)\s+(?:sound|sfx|audio)\s+of\s+|^(?:sound|sfx)\s+of\s+", re.I)


def normalise_prompt(prompt: str) -> str:
    s = re.sub(r"\s+", " ", str(prompt or "")).strip().lower()
    s = _STRIP_PREFIX.sub("", s)
    s = re.sub(r"[.!?;:]+$", "", s)
    return s[:150]


def _slug(prompt: str, limit: int = 40) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", prompt.lower()).strip("_")
    return (s[:limit] or "sound")


def _bucket(kind: str, seconds: float) -> float:
    if kind == "ambience":
        return AMBIENCE_BUCKET
    want = max(1.5, float(seconds or 6.0))
    for b in SFX_BUCKETS:
        if want <= b + 0.01:
            return b
    return SFX_BUCKETS[-1]


def cache_key(prompt: str, kind: str, seconds: float) -> str:
    norm = normalise_prompt(prompt)
    raw = f"{MODEL}|{kind}|{_bucket(kind, seconds)}|{norm}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:12]


def prompt_entry(index: dict, prompt: str, kind: str,
                 seconds: float) -> tuple[str, dict] | tuple[None, None]:
    """Best existing entry for a prompt: exact key first, then bucket drift.

    The cache key embeds a duration BUCKET (`SFX_BUCKETS`), so an asset made
    when the studio asked for 5 s is keyed differently from a later 6 s request
    for the SAME prompt (6 s buckets to 8 s). Treating that as a miss would
    regenerate an identical sound - the studio rule is that an existing asset is
    ALWAYS reused, never regenerated - so fall back to the same prompt+kind from
    any bucket, closest measured duration first.
    """
    entries = (index.get("entries") or {})
    want = normalise_prompt(prompt)
    if kind == "ambience":
        # Ambient prompts are selected from the reviewed catalog verbatim.
        # Never map rain wording to a generic website loop or fall back to a
        # token-overlap neighbor: either could bypass the user's curation.
        rows = [(key, entry) for key, entry in entries.items()
                if entry.get("kind") == "ambience"
                and not entry.get("disabled")
                and not _user_excluded_ambient(entry)
                and normalise_prompt(entry.get("prompt") or "") == want
                and _approved_source_paths(entry)]
        if not rows:
            return None, None
        seconds_wanted = float(seconds or 0.0)
        rows.sort(key=lambda kv: abs(float(kv[1].get("duration_s") or 0.0) - seconds_wanted))
        return rows[0]
    exact = cache_key(prompt, kind, seconds)
    exact_entry = entries.get(exact) or {}
    if exact_entry.get("source") in {"torrent", "split-node-website", "audiogen-cache-approved"} and exact_entry.get("kind") == kind:
        return exact, exact_entry
    rows = [(key, entry) for key, entry in entries.items()
            if entry.get("kind") == kind and entry.get("source") == "torrent"
            and normalise_prompt(entry.get("prompt") or "") == want]
    if not rows:
        # Joe 2026-10-13: an uncorrected cue prompt ("intimacy sounds
        # muffled") does not exactly match a catalog entry ("intimacy"), so
        # the exact-key lookup misses and the SFX is silently dropped. Fall
        # back to a token-overlap match: reuse any catalog asset whose
        # normalized prompt is a token-subset/superset of the cue's prompt
        # instead of omitting the cue. This keeps every cue sounding
        # something rather than nothing.
        want_tokens = set(want.split())
        scored = []
        for key, entry in entries.items():
            if entry.get("kind") != kind or entry.get("source") != "torrent":
                continue
            eprompt = normalise_prompt(entry.get("prompt") or "")
            if not eprompt:
                continue
            eto = set(eprompt.split())
            if want_tokens and (eto & want_tokens):
                seconds_wanted = float(seconds or 0.0)
                scored.append((key, entry,
                               abs(float(entry.get("duration_s") or 0.0)
                                   - seconds_wanted)))
        if scored:
            scored.sort(key=lambda x: x[2])
            return scored[0][0], scored[0][1]
    if not rows:
        return None, None
    seconds_wanted = float(seconds or 0.0)
    rows.sort(key=lambda kv: abs(float(kv[1].get("duration_s") or 0.0) - seconds_wanted))
    return rows[0]


# ------------------------------------------------------------------ index
def prune_missing(index: dict | None = None) -> dict:
    """Drop index entries whose WAV is gone (deleted by hand or by a purge).

    A missing file can never be reused, so the entry is dead weight that also
    makes the offline catalog claim audio that is not on disk. Lookups already
    treat a missing file as a miss (and regenerate it), so pruning loses nothing.
    """
    index = index if index is not None else load_index()
    entries = index.setdefault("entries", {})
    dead = [key for key, entry in entries.items()
            if not _approved_source_paths(entry)]
    for key in dead:
        entries.pop(key, None)
    if dead:
        index["pruned_missing"] = len(dead)
        save_index(index)
    return {"pruned": len(dead), "remaining": len(entries)}


def save_index(index: dict) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    INDEX_FILE.write_text(json.dumps(index, indent=2), encoding="utf-8")


def load_index() -> dict:
    try:
        data = json.loads(INDEX_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("entries"), dict):
            return data
    except Exception:
        pass
    return {"version": 1, "model": MODEL, "entries": {}}


def save_index(index: dict) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = INDEX_FILE.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(index, indent=2), encoding="utf-8")
    tmp.replace(INDEX_FILE)


def _asset_filename(prompt: str, key: str) -> str:
    """Readable stable cache filename; hash suffix prevents slug collisions."""
    label = _slug(normalise_prompt(prompt), limit=64)
    return f"{label}_{key}.wav"


def available_ambience_catalog() -> list[str]:
    """Prompts backed by an approved source file in torrent-grab-retry."""
    entries = load_index().get("entries", {})
    out = []
    for entry in entries.values():
        if (entry.get("kind") != "ambience" or entry.get("deliberate_silence")
                or entry.get("disabled")
                or float(entry.get("duration_s") or 0) < 2.0):
            continue
        path = _approved_source_path(entry)
        prompt = str(entry.get("prompt") or "").strip()
        if prompt and path and path.is_file() and path.stat().st_size > 5000:
            out.append(prompt)
    return sorted(set(out), key=str.casefold)


def available_sfx_catalog() -> list[str]:
    """Exact one-shot prompts backed by a WAV in the approved retry bundle."""
    entries = load_index().get("entries", {})
    out = []
    for entry in entries.values():
        if entry.get("kind") != "sfx" or entry.get("disabled"):
            continue
        prompt = str(entry.get("prompt") or "").strip()
        if prompt and _approved_source_path(entry):
            out.append(prompt)
    return sorted(set(out), key=str.casefold)


def pick_variant(entry: dict, seed_text: str | None = None) -> str | None:
    """Choose one of an entry's variant files (50/50 when there are two).

    Entries imported with several takes list them in `variants`; every detection
    picks one at random. With `seed_text` (episode + cue) the pick is stable for
    that cue so a re-render keeps the same take, while different cues across an
    episode still vary. Returns None when the entry has no variants.
    """
    variants = [v for v in (entry.get("variants") or [])
                if isinstance(v, str) and v]
    if not variants:
        return None
    if seed_text:
        rng = random.Random(hashlib.sha1(seed_text.encode("utf-8")).hexdigest())
        return rng.choice(variants)
    return random.SystemRandom().choice(variants)


def _approved_source_paths(entry: dict) -> list[Path]:
    """Return only one-shot bundle files or individually reviewed ambience loops."""
    if entry.get("kind") == "ambience":
        review_root = AMBIENCE_REVIEW_DIR.resolve()
        candidates = []
        for rel in [entry.get("path"), *(entry.get("variants") or [])]:
            if not isinstance(rel, str) or not rel:
                continue
            path = (CACHE_DIR / rel).resolve()
            try:
                path.relative_to(review_root)
            except ValueError:
                continue
            if path.is_file() and path.suffix.casefold() == ".wav" and path.stat().st_size > 5000:
                if path not in candidates:
                    candidates.append(path)
        return candidates

    if entry.get("kind") != "sfx" or entry.get("source") != "torrent":
        return []
    root = SFX_SOURCE_ROOT.resolve()
    paths: list[Path] = []
    # Historical cache entries were created by resolving a catalog match to an
    # original bundle file and then resampling/cleaning it into WAV_DIR. Keep
    # those cache WAVs for playback, but require that the catalogued source is
    # a real existing WAV inside the approved bundle. Never accept provenance
    # from the bare source label alone.
    for name in entry.get("source_files") or []:
        if not isinstance(name, str) or not name.strip():
            continue
        path = (root / Path(name)).resolve()
        try:
            path.relative_to(root)
        except ValueError:
            continue
        if path.is_file() and path.suffix.casefold() == ".wav" and path.stat().st_size > 5000:
            paths.append(path)
    if paths:
        cache_root = WAV_DIR.resolve()
        for rel in [entry.get("path"), *(entry.get("variants") or [])]:
            if not isinstance(rel, str) or not rel.strip():
                continue
            candidate = (CACHE_DIR / rel).resolve()
            try:
                candidate.relative_to(cache_root)
            except ValueError:
                continue
            if candidate.is_file() and candidate.suffix.casefold() == ".wav" and candidate.stat().st_size > 5000:
                paths.append(candidate)
    return list(dict.fromkeys(paths))


def is_approved_source_path(path: str | Path) -> bool:
    p = Path(path).resolve()
    try:
        p.relative_to(AMBIENCE_REVIEW_DIR.resolve())
        indexed = next((entry for entry in (load_index().get("entries") or {}).values()
                        if entry.get("kind") == "ambience"
                        and any(candidate == p for candidate in _approved_source_paths(entry))), None)
        return bool(indexed and not _user_excluded_ambient(indexed))
    except (OSError, ValueError):
        pass
    try:
        p.relative_to(SFX_SOURCE_ROOT.resolve())
        return p.is_file() and p.suffix.casefold() == ".wav" and p.stat().st_size > 5000
    except (OSError, ValueError):
        return False


def _approved_source_path(entry: dict, seed_text: str | None = None) -> Path | None:
    paths = _approved_source_paths(entry)
    if not paths:
        return None
    if seed_text:
        digest = hashlib.sha1(seed_text.encode("utf-8")).digest()
        return paths[int.from_bytes(digest[:4], "big") % len(paths)]
    return random.SystemRandom().choice(paths)


def _check_variant_dirs(entry: dict, expected_dir: str, key: str) -> None:
    """Every variant must live in the kind's own directory (wav/ or loops/)."""
    for variant in entry.get("variants") or []:
        if not isinstance(variant, str) or Path(variant).parts[0] != expected_dir:
            raise RuntimeError(
                f"SFX cache kind/path mismatch: {key} variant={variant!r} "
                f"must live under {expected_dir}/")


def _user_excluded_ambient(entry: dict | None) -> bool:
    """Permanent user exclusion: never reuse Alarm Down The Hallway as ambience."""
    if not entry:
        return False
    evidence = [entry.get("prompt", ""), entry.get("path", "")]
    evidence.extend(entry.get("variants") or [])
    evidence.extend(entry.get("source_files") or [])
    evidence.extend(t.get("source_file", "") for t in (entry.get("takes") or []))
    return any("alarm down the hallway" in str(value).casefold() for value in evidence)


def find(prompt: str, kind: str = "sfx", seconds: float = 6.0,
         seed_text: str | None = None) -> dict | None:
    """A cache HIT: the entry whose wav exists and validates on disk.

    Pass ``seed_text`` to choose a variant reproducibly across retries; leave it
    unset only for callers that explicitly want a random variant.
    """
    key, entry = prompt_entry(load_index(), prompt, kind, seconds)
    if kind == "ambience" and _user_excluded_ambient(entry):
        return None
    if not entry or entry.get("disabled") or (
            kind == "ambience" and float(entry.get("duration_s") or 0) < 2.0):
        return None
    path = _approved_source_path(entry, seed_text)
    return {**entry, "path": str(path)} if path else None


def _verify_wav(path: Path, expect_seconds: float) -> dict:
    """Fail-closed validation for a generated/derived WAV, never source audio."""
    if is_approved_source_path(path):
        raise RuntimeError(f"refusing to normalize approved source asset in place: {path}")
    if not path.exists() or path.stat().st_size < 5000:
        raise RuntimeError(f"generated wav missing/too small: {path}")
    out = subprocess.run(
        [FFPROBE, "-v", "error", "-show_entries",
         "format=duration:stream=sample_rate,channels,codec_name",
         "-of", "json", str(path)], capture_output=True, text=True, check=True)
    info = json.loads(out.stdout)
    dur = float(info.get("format", {}).get("duration") or 0)
    stream = (info.get("streams") or [{}])[0]
    if dur < min(1.0, expect_seconds * 0.5):
        raise RuntimeError(f"generated wav implausibly short: {dur:.2f}s {path}")
    if dur > expect_seconds * 2.5 + 5:
        raise RuntimeError(f"generated wav far longer than requested: {dur:.2f}s {path}")
    # Non-silence: a generation that produced noise-floor only is a failure.
    v = subprocess.run([FFMPEG, "-hide_banner", "-i", str(path),
                        "-af", "volumedetect", "-f", "null", "NUL"],
                       capture_output=True, text=True)
    m = re.search(r"max_volume:\s*(-?[\d.]+)\s*dB", v.stderr or "")
    peak = float(m.group(1)) if m else None
    if peak is None or peak < -50:
        raise RuntimeError(f"generated wav is silent (peak {peak}): {path}")
    # Peak-normalise every cached SFX to 0 dBFS (Joe, 2026-10-08:
    # "all cached sfx should all be normalized to 0db"). The
    # mix then applies the -8 dB base level and the voice duck,
    # so every cue enters the pipeline at a known 0 dBFS peak
    # and the level math is exact instead of per-clip guesswork.
    if peak < -0.05:  # not already at 0 dBFS within tolerance
        norm = path.with_suffix(".norm.wav")
        # Direct PEAK normalisation from the measurement we already have.
        # The old path ran `loudnorm=I=-1:TP=-1:LRA=1` first, which ffmpeg >= 8
        # rejects outright - "Value -1.000000 for parameter 'I' out of range
        # [-70 - -5]" - and that silently failed 27 of 31 cues on EP26 (2026-10-09)
        # after the WinGet ffmpeg was updated to 8.1.1. loudnorm targets
        # INTEGRATED loudness anyway; this library's contract is a 0 dBFS PEAK
        # (sfx_mix applies the -8 dB base on top), so one measured gain is both
        # simpler and exact.
        _run_ffmpeg(
            [FFMPEG, "-y", "-v", "error", "-i", str(path),
             "-af", f"volume={-peak:.3f}dB", "-c:a", "pcm_s16le", str(norm)],
            "sfx peak-normalise")
        # Confirm the applied gain landed on 0 dBFS and nudge if it did not.
        v2 = subprocess.run([FFMPEG, "-hide_banner", "-i", str(norm),
                             "-af", "volumedetect", "-f", "null", "NUL"],
                            capture_output=True, text=True)
        m2 = re.search(r"max_volume:\s*(-?[\d.]+)\s*dB", v2.stderr or "")
        p2 = float(m2.group(1)) if m2 else -6.0
        if abs(p2) > 0.05:
            _run_ffmpeg(
                [FFMPEG, "-y", "-v", "error", "-i", str(norm),
                 "-af", f"volume={-p2:.3f}dB", "-c:a", "pcm_s16le", str(path)],
                "sfx peak-normalise nudge")
            norm.unlink(missing_ok=True)
        else:
            norm.replace(path)
    return {"duration_s": round(dur, 3), "sample_rate": int(stream.get("sample_rate") or 0),
            "channels": int(stream.get("channels") or 0),
            "codec": stream.get("codec_name"), "peak_dbfs": 0.0}


# ------------------------------------------------------------------ GPU room
def _listening_pids(port: int) -> list[int]:
    try:
        out = subprocess.check_output(["netstat", "-ano"], text=True,
                                      stderr=subprocess.DEVNULL)
    except Exception:
        return []
    pids = []
    needle = f":{port}"
    for line in out.splitlines():
        if "LISTENING" not in line or needle not in line:
            continue
        try:
            pids.append(int(line.split()[-1]))
        except (ValueError, IndexError):
            continue
    return sorted(set(pids))


def _gpu_free_mib() -> int | None:
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.free",
                              "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=30)
        return int(out.stdout.strip().splitlines()[0])
    except Exception:
        return None


def _breeze_health(port: int = 8769, timeout: float = 6.0) -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=timeout) as r:
            return r.status == 200
    except Exception:
        return False


def _free_gpu_room() -> tuple[list[int], callable | None]:
    """Unload only DRS-owned models before an optional SFX GPU generation.

    The episode runtime records exact listener PIDs. This helper never kills
    arbitrary listeners or shared services; the next run_episode stage performs
    the required reload when it switches tools.
    """
    import sys
    runtime_dir = str(Path(__file__).resolve().parent)
    if runtime_dir not in sys.path:
        sys.path.insert(0, runtime_dir)
    import drs_runtime
    drs_runtime.stop_all()
    return [], None


def _restart_breeze() -> bool:
    """Restore Higgs through the DRS owner-aware runtime, never a raw launcher."""
    import sys
    runtime_dir = str(Path(__file__).resolve().parent)
    if runtime_dir not in sys.path:
        sys.path.insert(0, runtime_dir)
    try:
        import drs_runtime
        drs_runtime.start_breeze()
        return True
    except Exception as exc:
        print(f"[sfx] WARNING: DRS Higgs could not be restored: {exc}", flush=True)
        return False


# ------------------------------------------------------------------ generate
def _generate_missing(jobs: list[dict]) -> dict[str, dict]:
    """Disabled: episodes may only use existing retry-bundle source WAVs."""
    if jobs:
        raise RuntimeError(
            f"SFX generation is disabled; use approved files under {SFX_SOURCE_ROOT}")
    return {}
def ensure(cues: list[dict], tag: str = "") -> list[dict]:
    """Resolve every cue against the cache; generate only the missing ones.

    `cues`: [{"prompt": str, "kind": "sfx"|"ambience", "seconds": float, "id": optional}]
    Returns one resolved record per input cue in order:
        {"prompt", "kind", "key", "path" | None, "cached": bool, "error": str|None}
    """
    index = load_index()
    out: list[dict] = []
    misses: list[dict] = []
    miss_slots: list[int] = []
    for i, cue in enumerate(cues):
        prompt = str(cue.get("prompt") or "").strip()
        kind = "ambience" if cue.get("kind") == "ambience" else "sfx"
        seconds = float(cue.get("seconds") or (AMBIENCE_BUCKET if kind == "ambience" else 6.0))
        key = cache_key(prompt, kind, seconds)
        hit_key, entry = prompt_entry(index, prompt, kind, seconds)
        if entry and entry.get("disabled"):
            out.append({"prompt": prompt, "kind": kind, "key": hit_key or key,
                        "path": None, "cached": False,
                        "error": f"asset excluded by library audit: {prompt}"})
            continue
        # Invalid nearest-token matches are not equivalent approved assets. Re-check
        # the canonical exact key before resolving, then fail closed if no approved
        # source file exists for this planned cue.
        if entry and not _approved_source_paths(entry):
            exact = index.get("entries", {}).get(key)
            if exact and _approved_source_paths(exact):
                hit_key, entry = key, exact
            else:
                entry = None
        approved_path = (_approved_source_path(
            entry, seed_text=f"{tag}|{i}|{prompt}") if entry else None)
        hit = ({**entry, "path": str(approved_path)} if approved_path else None)
        if hit:
            reused = hit_key != key
            if reused:
                print(f"[sfx] reuse {kind} {prompt!r} from bucket entry {hit_key} "
                      f"(requested key {key}) - existing asset never regenerated",
                      flush=True)
            out.append({"prompt": prompt, "kind": kind, "key": hit_key,
                        "path": hit["path"], "cached": True,
                        "bucket_reused": reused,
                        "error": None})
            index["entries"][hit_key].setdefault("used_by", [])
            if tag and tag not in index["entries"][hit_key]["used_by"]:
                index["entries"][hit_key]["used_by"].append(tag)
            continue
        out.append({"prompt": prompt, "kind": kind, "key": key, "path": None,
                    "cached": False,
                    "error": ("no approved source file in "
                              f"{SFX_SOURCE_ROOT}: {prompt}")})
    if misses:
        raise RuntimeError(
            "source-only SFX policy violation: generation is disabled; "
            f"no approved asset exists under {SFX_SOURCE_ROOT}")
        # Unreachable by design: source-only mode never queues generated audio.
        uniq, slots = [], []
        seen = set()
        for cue, slot in zip(misses, miss_slots):
            if cue["id"] in seen:
                continue
            seen.add(cue["id"])
            uniq.append(cue)
            slots.append(slot)
        print(f"[sfx] cache: {len(cues) - len(uniq)} hit / {len(uniq)} missing", flush=True)
        results = _generate_missing(uniq)
        index = load_index()
        for cue, slot in zip(uniq, slots):
            key = cue["id"]
            res = results.get(key) or {}
            path = Path(res.get("path") or (WAV_DIR / f"{key}.wav"))
            err = res.get("error")
            deliberate_silence = False
            if not err and path.exists():
                try:
                    probe = _verify_wav(path, float(cue["duration"]))
                except Exception as exc:  # noqa: BLE001
                    err = str(exc)
                    probe = {}
            else:
                probe = {}
                err = err or "generator produced no output"
            if (err and "silent" in str(err).lower()
                    and not _SILENCE_PROMPT_RE.search(cue["prompt"] or "")):
                # AudioGen occasionally returns digital SILENCE for a given
                # seed. It is most likely for prompts that describe an ABSENCE
                # of sound ("sudden silence in auditorium") - which is arguably
                # the model doing what it was asked, but it cannot be shipped as
                # an audible cue. Retry the cue with a different seed before
                # failing the whole sound stage (EP26, 2026-10-09: one such cue
                # failed the stage after the other 31 cues were fine).
                for attempt in (1, 2):
                    try:
                        path.unlink()
                    except OSError:
                        pass
                    job = dict(cue)
                    job["seed"] = (int(cue["seed"]) + attempt) % (2 ** 31)
                    res2 = _generate_missing([job]).get(key) or {}
                    p2 = Path(res2.get("path") or path)
                    if not p2.exists():
                        continue
                    try:
                        probe = _verify_wav(p2, float(cue["duration"]))
                    except Exception as exc:  # noqa: BLE001
                        err = str(exc)
                        continue
                    err = None
                    res = res2
                    path = p2
                    print(f"[sfx] silence retry {attempt} OK for "
                          f"'{cue['prompt']}'", flush=True)
                    break
            if err and "silent" in str(err).lower() and _SILENCE_PROMPT_RE.search(cue["prompt"] or ""):
                # The prompt is ASKING for an absence of sound ("sudden silence in
                # auditorium"). AudioGen does exactly that - it returns digital
                # silence, deterministically, for every seed (verified EP26
                # 2026-10-09: 3 seeds, all peak ~-58 dB). Retrying is pointless and
                # failing the stage is wrong: the CORRECT artefact for a silence
                # cue is a silent bed of the right length. Write one explicitly and
                # mark it so it is never mistaken for a broken generation.
                try:
                    _write_silence_bed(path, float(cue["duration"]))
                    probe = {"duration_s": float(cue["duration"]), "sample_rate": 16000,
                             "channels": 1, "codec": "pcm_s16le", "peak_dbfs": -120.0}
                    err = None
                    deliberate_silence = True
                    print(f"[sfx] SILENCE CUE '{cue['prompt']}' -> deliberate "
                          f"{cue['duration']}s silence bed (prompt asks for no sound)",
                          flush=True)
                except Exception as exc:  # noqa: BLE001
                    err = f"silence bed write failed: {exc}"
            if err:
                print(f"[sfx] FAILED '{cue['prompt']}': {err}", flush=True)
                out[slot]["error"] = err
                continue
            if cue.get("kind") == "ambience":
                dest_dir = LOOPS_DIR
            else:
                dest_dir = WAV_DIR
            dest = dest_dir / _asset_filename(cue["prompt"], key)
            dest_dir.mkdir(parents=True, exist_ok=True)
            if path.resolve() != dest.resolve():
                if dest.exists():
                    if dest.stat().st_size <= 5000:
                        dest.unlink()
                    else:
                        raise RuntimeError(f"refusing to overwrite existing cache asset: {dest}")
                path.replace(dest)
            path = dest
            rel = path.relative_to(CACHE_DIR).as_posix()
            index["entries"][key] = {
                "key": key, "prompt": cue["prompt"], "norm": normalise_prompt(cue["prompt"]),
                "kind": cue.get("kind") or "sfx", "bucket_s": cue["duration"], "path": rel,
                "sample_rate": probe.get("sample_rate"), "channels": probe.get("channels"),
                "duration_s": probe.get("duration_s"), "peak_dbfs": probe.get("peak_dbfs"),
                "model": MODEL, "seed": cue["seed"],
                "created": time.strftime("%Y-%m-%d %H:%M:%S"),
                "gen_s": res.get("gen_s"), "used_by": [tag] if tag else [],
            }
            if deliberate_silence:
                index["entries"][key]["deliberate_silence"] = True
            elif not err:
                # Clean at birth: trim the head silence every generated clip
                # carries so the asset starts where the sound starts (the file
                # is what every later placement aligns against).
                try:
                    import sfx_mix
                    info = sfx_mix.clean_one_shot(path, RAW_DIR)
                    if info.get("action") == "cleaned":
                        probe = _verify_wav(path, float(cue["duration"]))
                        index["entries"][key]["duration_s"] = probe.get("duration_s")
                        index["entries"][key]["peak_dbfs"] = probe.get("peak_dbfs")
                        index["entries"][key]["head_trim_s"] = info.get("lead_s")
                        print(f"[sfx] cleaned '{cue['prompt']}' "
                              f"(-{info['lead_s']:.2f}s head silence)", flush=True)
                except Exception as exc:  # noqa: BLE001
                    print(f"[sfx] clean skipped for '{cue['prompt']}': {exc}", flush=True)
            out[slot]["path"] = str(path)
            print(f"[sfx] ADDED '{cue['prompt']}' -> {rel} "
                  f"({probe.get('duration_s')}s, gen {res.get('gen_s')}s)", flush=True)
        index["model"] = MODEL
        index["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        save_index(index)
    return out


# ------------------------------------------------------------------ CLI
def _cmd_list(args) -> int:
    index = load_index()
    entries = index.get("entries", {})
    print(f"{len(entries)} cached sound(s) in {CACHE_DIR}")
    for key, e in sorted(entries.items(), key=lambda kv: kv[1].get("created", "")):
        print(f"  {key}  {e.get('kind'):8s} {e.get('duration_s')}s  "
              f"{e.get('prompt')}")
    return 0


def _cmd_audit(args) -> int:
    index = load_index()
    bad = 0
    for key, e in index.get("entries", {}).items():
        if e.get("deliberate_silence"):
            continue  # a silence cue by design - not a broken generation
        path = CACHE_DIR / e.get("path", "")
        try:
            _verify_wav(path, float(e.get("bucket_s") or e.get("duration_s") or 10))
        except Exception as exc:  # noqa: BLE001
            bad += 1
            print(f"BAD {key} {e.get('prompt')}: {exc}")
    print(f"audited {len(index.get('entries', {}))} entries; {bad} bad")
    return 1 if bad else 0


def _cmd_add(args) -> int:
    res = ensure([{"prompt": args.prompt, "kind": args.kind, "seconds": args.seconds}],
                 tag="manual")
    r = res[0]
    print(json.dumps(r, indent=2))
    return 0 if r.get("path") else 1


def _cmd_prune(args) -> int:
    index = load_index()
    keep, dropped = {}, []
    for key, e in index.get("entries", {}).items():
        path = CACHE_DIR / e.get("path", "")
        if path.exists() and path.stat().st_size > 5000:
            keep[key] = e
        else:
            dropped.append(key)
    index["entries"] = keep
    save_index(index)
    print(f"pruned {len(dropped)} missing entr(ies); {len(keep)} remain")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="SFX library cache manager")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    sub.add_parser("audit")
    sub.add_parser("prune")
    add = sub.add_parser("add")
    add.add_argument("prompt")
    add.add_argument("--kind", choices=["sfx", "ambience"], default="sfx")
    add.add_argument("--seconds", type=float, default=6.0)
    args = ap.parse_args()
    if args.cmd == "list":
        return _cmd_list(args)
    if args.cmd == "audit":
        return _cmd_audit(args)
    if args.cmd == "prune":
        return _cmd_prune(args)
    if args.cmd == "add":
        return _cmd_add(args)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
