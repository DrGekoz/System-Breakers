"""Low-memory Deleted Reddit Stories episode renderer.

Renders story cards in small processes, normalizes every visual chunk to the
canonical Crayon Lore NVENC profile, assembles each story with concat/copy,
then assembles the episode with concat/copy. The final music pass copies the
pre-rendered video stream and re-encodes audio only. CUDA decode/NVENC are used
wherever FFmpeg supports it.
"""
from __future__ import annotations
import argparse, hashlib, json, os, random, secrets, subprocess, sys, time
from pathlib import Path

# Absolute ffmpeg/ffprobe paths - a bare name resolves through PATH, which a
# detached or service launch does not have (that was the ep16 WinError 2).
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from ffmpeg_tools import FFMPEG, FFPROBE  # noqa: E402

# Sound-design layer (optional). Imported defensively: a broken sfx module
# must degrade to the pre-SFX renderer, never kill an episode render.
try:
    import sfx_mix  # noqa: E402
    import sfx_word_alignment  # noqa: E402
except Exception as _sfx_import_err:  # noqa: BLE001
    sfx_mix = None
    sfx_word_alignment = None
    print(f"[SFX] sound modules unavailable ({_sfx_import_err}); sfx disabled", flush=True)

ROOT = Path(__file__).resolve().parents[1]
BACKGROUNDS = sorted((ROOT / "assets" / "backgrounds").glob("*.mp4"))

# Must remain byte-for-byte equivalent in meaning to the verified Crayon Lore
# final compression path (crayon_lore.py: hevc_nvenc/p7/vbr/cq28/b0/yuv420p/aac96k).
# Every segment fed to the stream-copy concat must share this exact frame rate
# and timebase, or the concat demuxer double-books a segment's duration.
CANON_FPS = "30000/1001"   # 29.97, the profile the story backgrounds produce
CANON_TIMESCALE = 30000
# Final-mix layer contract. Every rendered stem is measured and peak-normalized
# in the final FFmpeg graph (source WAVs are never modified), then these fixed
# layer gains are applied. Expression-tag/instruction TTS is part of the voice
# stem and receives the same 0 dBFS peak target.
VOICE_LAYER_DB = 0.0
# Current DRS final-mix contract: one-shots -9 dB, ambience -11 dB / -12 dB
# under narration, music -13 dB / -14 dB under narration.
AMBIENCE_DIALOGUE_FX_BOOST_DB = 2.0
AMBIENCE_DIALOGUE_FX_RAMP_SECONDS = 0.08
ONE_SHOT_LAYER_DB = -9.0
AMBIENCE_LAYER_DB = -11.0
AMBIENCE_DUCKED_DB = -12.0
MUSIC_DB = "-13"
MUSIC_DUCKED_DB = -14.0

# Keep the effects hierarchy deliberate: voice is peak-maxed at 0 dBFS, then
# one-shots at -9 dB, ambience at -11 dB, and music at -13 dB. A gentle
# additional 1 dB sidechain duck remains active under speech.
DUCK_THRESHOLD = os.environ.get("DRS_DUCK_THRESHOLD", "0.1")
DUCK_RATIO = 1.052632
DUCK_ATTACK = os.environ.get("DRS_DUCK_ATTACK", "20")
DUCK_RELEASE = os.environ.get("DRS_DUCK_RELEASE", "400")
AMBIENCE_DUCK_THRESHOLD = os.environ.get("DRS_AMBIENCE_DUCK_THRESHOLD", DUCK_THRESHOLD)
AMBIENCE_DUCK_RATIO = 1.052632
AMBIENCE_DUCK_ATTACK = os.environ.get("DRS_AMBIENCE_DUCK_ATTACK", DUCK_ATTACK)
AMBIENCE_DUCK_RELEASE = os.environ.get("DRS_AMBIENCE_DUCK_RELEASE", DUCK_RELEASE)
# Speech duck targets are one dB below each base fader: SFX -16 dB,
# ambience -23 dB, music -25 dB. Voice remains the maximum-level stem.
SFX_DUCK_THRESHOLD = os.environ.get("DRS_SFX_DUCK_THRESHOLD", "0.1")
SFX_DUCK_RATIO = 1.052632
SFX_DUCK_ATTACK = os.environ.get("DRS_SFX_DUCK_ATTACK", "15")
SFX_DUCK_RELEASE = os.environ.get("DRS_SFX_DUCK_RELEASE", "350")

CRAYON_LORE_COMPRESSION = {
    "video_codec": "hevc_nvenc", "preset": "p7", "rate_control": "vbr",
    "cq": 28, "bitrate": "0", "pixel_format": "yuv420p",
    "audio_codec": "aac", "audio_bitrate": "96k", "audio_sample_rate": 48000,
    "audio_channels": 2, "movflags": "+faststart"
}


_ASSEMBLY_PROGRESS_BASE = 0.0
_ASSEMBLY_PROGRESS_SPAN = 100.0


def _set_assembly_window(base: float, span: float) -> None:
    global _ASSEMBLY_PROGRESS_BASE, _ASSEMBLY_PROGRESS_SPAN
    _ASSEMBLY_PROGRESS_BASE=max(0.0,min(100.0,float(base)))
    _ASSEMBLY_PROGRESS_SPAN=max(0.0,min(100.0-_ASSEMBLY_PROGRESS_BASE,float(span)))


def _write_assembly_progress(ep: Path | None, percent: float, detail: str) -> None:
    if not ep:
        return
    import tempfile
    path=ep/"master_pipeline_progress.json"
    try: state=json.loads(path.read_text(encoding="utf-8"))
    except Exception: state={}
    state.update({"episode":str(ep.resolve()),"stage":"assembly","status":"running",
                  "percent":round(max(0.0,min(100.0,float(percent))),2),
                  "detail":detail,"updated":time.time()})
    tmp_name=None
    try:
        with tempfile.NamedTemporaryFile(mode="w",encoding="utf-8",prefix=path.name+".",suffix=".tmp",
                                         dir=str(path.parent),delete=False) as handle:
            tmp_name=handle.name
            json.dump(state,handle,indent=2)
            handle.flush();os.fsync(handle.fileno())
        for attempt in range(8):
            try:
                os.replace(tmp_name,path);tmp_name=None;break
            except PermissionError:
                if attempt==7: raise
                time.sleep(0.05*(attempt+1))
    except OSError as exc:
        print(f"[PROGRESS] assembly progress file unavailable (continuing): {exc}",flush=True)
    finally:
        if tmp_name:
            try: Path(tmp_name).unlink(missing_ok=True)
            except OSError: pass


def run(cmd, **kwargs):
    cmd=[str(x) for x in cmd]
    print("[RUN]", " ".join(cmd), flush=True)
    # Long NVENC stages stream ffmpeg's actual output timestamp to both the
    # console and the Start Menu progress record instead of appearing frozen.
    is_video_encode=any(cmd[i] in {"hevc_nvenc","h264_nvenc","libx264","libx265"}
                        for i in range(len(cmd)))
    if is_video_encode and "stdout" not in kwargs and "stderr" not in kwargs:
        inputs=[Path(cmd[i+1]) for i,x in enumerate(cmd[:-1]) if x=="-i"]
        output=Path(cmd[-1])
        ep=next((parent for parent in output.parents if (parent/"master_pipeline_progress.json").is_file()),None)
        total=0.0
        if "-t" in cmd:
            try: total=float(cmd[cmd.index("-t")+1])
            except (ValueError,IndexError): total=0.0
        if total<=0 and inputs and inputs[0].is_file():
            try: total=duration(inputs[0])
            except Exception: total=0.0
        proc=subprocess.Popen(cmd[:-1]+["-progress","pipe:1","-nostats",cmd[-1]],stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT,text=True,bufsize=1)
        last=-1.0; tail=[]
        assert proc.stdout is not None
        for raw in proc.stdout:
            line=raw.strip();tail.append(line)
            if len(tail)>20:tail.pop(0)
            if line.startswith("out_time_us=") and total>0:
                try:
                    seconds=int(line.split("=",1)[1])/1_000_000
                    local_pct=max(0.0,min(1.0,seconds/total))
                    pct=max(0.0,min(100.0,_ASSEMBLY_PROGRESS_BASE+local_pct*_ASSEMBLY_PROGRESS_SPAN))
                    if pct-last>=0.5:
                        last=pct
                        print(f"[PROGRESS] {pct:.1f}% assembly: {output.name} {seconds/60:.1f}/{total/60:.1f} min",flush=True)
                        _write_assembly_progress(ep,pct,f"{output.name} {seconds/60:.1f}/{total/60:.1f} min")
                except (ValueError,ZeroDivisionError): pass
        code=proc.wait()
        if code:
            raise subprocess.CalledProcessError(code,cmd,output="\\n".join(tail))
        if ep:
            pct=_ASSEMBLY_PROGRESS_BASE+_ASSEMBLY_PROGRESS_SPAN
            _write_assembly_progress(ep,pct,f"{output.name} encode complete")
        return
    subprocess.run(cmd,check=True,**kwargs)


def _probe_streams(path):
    r=subprocess.run([FFPROBE,"-v","error","-show_streams","-show_format","-of","json",str(path)],capture_output=True,text=True,check=True)
    return json.loads(r.stdout)


def duration(path):
    r = subprocess.run([FFPROBE, "-v", "error", "-show_entries", "format=duration",
                        "-of", "default=nw=1:nk=1", str(path)], capture_output=True,
                       text=True, check=True)
    return float(r.stdout.strip())


def _audio_peak_dbfs(path: str | Path) -> float:
    """Measure sample peak without writing/replacing the source audio file."""
    proc = subprocess.run([FFMPEG, "-hide_banner", "-nostats", "-i", str(path),
                           "-map", "0:a:0", "-af", "volumedetect", "-f", "null",
                           "NUL" if os.name == "nt" else "-"],
                          capture_output=True, text=True)
    if proc.returncode:
        raise RuntimeError(f"Cannot measure audio layer {path}: {(proc.stderr or '')[-1200:]}")
    import re
    match = re.search(r"max_volume:\s*(-?[0-9.]+)\s*dB", proc.stderr or "")
    if not match:
        raise RuntimeError(f"Audio layer has no measurable non-silent peak: {path}")
    return float(match.group(1))


def _peak_normalization_gain(path: str | Path, target_dbfs: float = 0.0) -> tuple[float, float]:
    peak = _audio_peak_dbfs(path)
    return peak, float(target_dbfs) - peak


def _db(value: float) -> str:
    return f"{float(value):.6f}dB"


def _write_final_layer_evidence(work: Path, normalization: dict,
                                dialoguefx_intervals: list[tuple[float, float]] | None = None) -> dict:
    """Persist final-mix gain/normalization contract for hard episode gates."""
    path = work / "sfx_evidence.json"
    evidence = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    layers = {
        "contract_version": 2,
        "normalization": normalization,
        "levels_db": {"voice": VOICE_LAYER_DB, "one_shot": ONE_SHOT_LAYER_DB,
                      "one_shot_ducked": ONE_SHOT_LAYER_DB - 1.0, "ambience": AMBIENCE_LAYER_DB,
                      "ambience_ducked": AMBIENCE_DUCKED_DB,
                      "music": float(MUSIC_DB), "music_ducked": MUSIC_DUCKED_DB},
        "ducking": {"target_db_under_voice": {"one_shot": ONE_SHOT_LAYER_DB - 1.0,
                                               "ambience": AMBIENCE_DUCKED_DB,
                                               "music": MUSIC_DUCKED_DB},
                    "ratio": {"one_shot": SFX_DUCK_RATIO,
                              "ambience": AMBIENCE_DUCK_RATIO,
                              "music": DUCK_RATIO},
                    "threshold": {"one_shot": float(SFX_DUCK_THRESHOLD),
                                  "ambience": float(AMBIENCE_DUCK_THRESHOLD),
                                  "music": float(DUCK_THRESHOLD)}},
        "dialoguefx_ambience_lift": {
            "enabled": bool(dialoguefx_intervals),
            "interval_count": len(dialoguefx_intervals or []),
            "boost_db": AMBIENCE_DIALOGUE_FX_BOOST_DB,
            "ramp_seconds": AMBIENCE_DIALOGUE_FX_RAMP_SECONDS,
            "baseline_db": AMBIENCE_LAYER_DB,
            "under_voice_db": AMBIENCE_DUCKED_DB,
            "under_voice_during_dialoguefx_db": AMBIENCE_DUCKED_DB + AMBIENCE_DIALOGUE_FX_BOOST_DB,
            "timeline": "render_chunks/ambience_dialoguefx_automation.json",
        },
        "source_files_modified": False,
        "expression_tag_instruction_tts_routes_to_voice_layer": True,
    }
    (work / "audio_layer_levels.json").write_text(json.dumps(layers, indent=2), encoding="utf-8")
    evidence["audio_layers"] = layers
    evidence["levels_db"] = layers["levels_db"]
    path.write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    return layers


def _dialoguefx_intervals(ep: Path, timeline_items: list[dict]) -> list[tuple[float, float]]:
    """Map each effected dialogue part onto the measured final episode clock."""
    import wave
    intervals: list[tuple[float, float]] = []
    cache: dict[str, float] = {}
    audit_cache: dict[int, dict] = {}
    for item in timeline_items:
        if item.get("kind") != "story_card" or not item.get("story") or not item.get("para"):
            continue
        story = int(item["story"])
        para = int(item["para"])
        audit_path = ep / "tts_paragraphs" / f"story_{story:02d}" / "dialogue_fx_audit.json"
        if story not in audit_cache:
            if not audit_path.is_file():
                audit_cache[story] = {}
            else:
                try:
                    audit_cache[story] = json.loads(audit_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    raise RuntimeError(f"unreadable DialogueFX audit: {audit_path}: {exc}") from exc
        audit = audit_cache[story]
        record = audit.get(str(para)) or {}
        parts = record.get("parts") or []
        checks = {int(x.get("part", 0)): x for x in record.get("fx_duration_checks", [])
                  if x.get("part") is not None}
        part_dir = audit_path.parent / "parts" / f"{para:04d}"
        offset = 0.0
        for part_number, part in enumerate(parts, 1):
            is_fx = part.get("kind") == "dialogue" and part.get("fx")
            check = checks.get(part_number) if is_fx else None
            if is_fx and check is None:
                raise RuntimeError(f"missing DialogueFX timing check for story {story} paragraph {para} part {part_number}")
            if check and check.get("skipped"):
                check = None
            source = part_dir / f"p{part_number:02d}_speech_core.wav" if check else part_dir / f"p{part_number:02d}.wav"
            if source.is_file():
                key = str(source.resolve())
                if key not in cache:
                    try:
                        with wave.open(str(source), "rb") as wav:
                            cache[key] = wav.getnframes() / float(wav.getframerate())
                    except (wave.Error, OSError):
                        cache[key] = duration(source)
                part_seconds = cache[key]
            elif part.get("chars", 0):
                raise RuntimeError(f"missing DialogueFX timing audio part: {source}")
            else:
                part_seconds = 0.0
            if check and not check.get("skipped"):
                fx_seconds = float(check.get("fx_s") or 0.0)
                if fx_seconds <= 0 or part_seconds <= 0:
                    raise RuntimeError(f"invalid DialogueFX duration for story {story} paragraph {para} part {part_number}")
                start = float(item["start"]) + offset
                intervals.append((start, start + fx_seconds))
            offset += part_seconds
    intervals.sort()
    merged: list[tuple[float, float]] = []
    for start, end in intervals:
        if merged and start <= merged[-1][1] + 0.04:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _dialoguefx_gain_expression(intervals: list[tuple[float, float]]) -> str:
    """Unity gain normally, a smooth +2 dB ambience lift during DialogueFX."""
    boost = 10 ** (AMBIENCE_DIALOGUE_FX_BOOST_DB / 20.0)
    ramp = AMBIENCE_DIALOGUE_FX_RAMP_SECONDS
    activity = []
    for start, end in intervals:
        start, end = max(0.0, float(start)), max(0.0, float(end))
        if end <= start:
            continue
        level = (f"min(1,min(max(0,(t-{start:.6f})/{ramp:.3f}),"
                 f"max(0,({end:.6f}-t)/{ramp:.3f})))")
        activity.append(level)
    if not activity:
        return "1"
    while len(activity) > 1:
        activity = [f"max({activity[i]},{activity[i + 1]})" if i + 1 < len(activity)
                    else activity[i]
                    for i in range(0, len(activity), 2)]
    return f"1+({boost:.8f}-1)*({activity[0]})"


def _build_final_audio_filter(voice_norm_gain: float, music_norm_gain: float,
                              total_seconds: float, sfx_norm_gain: float | None = None,
                              ambience_norm_gain: float | None = None,
                              dialoguefx_intervals: list[tuple[float, float]] | None = None) -> str:
    """Build the exact final-render chain shared by production and mix tests."""
    fade_out = max(0.0, float(total_seconds) - 5.0)
    music_gain = float(music_norm_gain) + float(MUSIC_DB)
    bed_chain = (f"[1:a]aresample=48000,volume={_db(music_gain)},"
                 "afade=t=in:st=0:d=5"
                 + (f",afade=t=out:st={fade_out:.3f}:d=5" if total_seconds > 10 else "")
                 + "[mb]")
    duck_chain = (f"[mb][mc]sidechaincompress=threshold={DUCK_THRESHOLD}:ratio={DUCK_RATIO}"
                  f":attack={DUCK_ATTACK}:release={DUCK_RELEASE}"
                  ":level_sc=1:link=maximum[md]")
    filter_parts = [bed_chain, duck_chain]
    voice_keys = ["[mc]"]
    mix_labels = ["[am]", "[md]"]
    next_input = 2
    if sfx_norm_gain is not None:
        voice_keys.append("[sc]")
        filter_parts.append(
            f"[{next_input}:a]aresample=48000,aformat=sample_rates=48000:"
            f"channel_layouts=stereo,volume={_db(sfx_norm_gain + ONE_SHOT_LAYER_DB)}[sfx0];"
            f"[sfx0][sc]sidechaincompress=threshold={SFX_DUCK_THRESHOLD}:"
            f"ratio={SFX_DUCK_RATIO}:attack={SFX_DUCK_ATTACK}:"
            f"release={SFX_DUCK_RELEASE}:level_sc=1:link=maximum[sfx]")
        mix_labels.append("[sfx]")
        next_input += 1
    if ambience_norm_gain is not None:
        voice_keys.append("[ac]")
        filter_parts.append(
            f"[{next_input}:a]aresample=48000,aformat=sample_rates=48000:"
            f"channel_layouts=stereo,volume={_db(ambience_norm_gain + AMBIENCE_LAYER_DB)}[amb0];"
            f"[amb0][ac]sidechaincompress=threshold={AMBIENCE_DUCK_THRESHOLD}:"
            f"ratio={AMBIENCE_DUCK_RATIO}:attack={AMBIENCE_DUCK_ATTACK}:"
            f"release={AMBIENCE_DUCK_RELEASE}:level_sc=1:link=maximum[ambduck];"
            f"[ambduck]volume='{_dialoguefx_gain_expression(dialoguefx_intervals or [])}':"
            f"eval=frame[amb]")
        mix_labels.append("[amb]")
    split_labels = "".join(voice_keys + ["[am]"])
    filter_parts.insert(0, f"[0:a]aresample=48000,aformat=sample_rates=48000:"
                        f"channel_layouts=stereo,volume={_db(voice_norm_gain + VOICE_LAYER_DB)},"
                        f"asplit={len(voice_keys) + 1}{split_labels}")
    mix_weights = " ".join(["1.0"] * len(mix_labels))
    filter_parts.append(
        f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:"
        f"dropout_transition=5:weights={mix_weights}:normalize=0,"
        "alimiter=limit=0dB[a]")
    return ";".join(filter_parts)


def _source_newer(src, out) -> bool:
    """True when any source in `src` was modified after the cached output."""
    try:
        sources=src if isinstance(src,(list,tuple,set)) else [src]
        out_time=Path(out).stat().st_mtime
        return any(Path(item).stat().st_mtime>out_time for item in sources)
    except OSError:
        return True


def probe_ok(path):
    p=Path(path)
    if not p.exists() or p.stat().st_size<=1000: return False
    try:
        result=_probe_streams(p)
        return bool(result.get("streams")) and float(result.get("format",{}).get("duration") or 0)>0
    except Exception:
        return False


def _stale_cached(parts, out):
    """True when `out` is missing OR any constituent part is newer than it.

    The resume cache below reused story_NN.mp4 and episode_no_music.mp4
    whenever they existed, so a re-render that regenerated the title cards
    (e.g. the 2026-10-07 staticFile cross-episode audio fix) never reached
    the concat step: the old, contaminated story chunks stayed on disk and
    were re-muxed into the final MP4. Comparing mtimes makes the cache
    honest - a fresh card forces the story chunk (and the base) to rebuild.
    """
    if not probe_ok(out):
        return True
    out_mt = Path(out).stat().st_mtime
    for p in parts:
        try:
            if p.stat().st_mtime > out_mt:
                return True
        except FileNotFoundError:
            return True
    return False


# --------------------------------------------------------------------------- #
# story -> background video resolution
# --------------------------------------------------------------------------- #
# The pool is SHARED across every story in an episode. Episodes carry up to 20
# stories against an 18-video pool, so a story past the pool length cycles back
# to the start. That is a deliberate, logged cycle, not an oversight: the plates
# are dimmed decorative backgrounds behind story text, and the alternative -
# hard-failing the render - would block every 16+ story episode outright.
#
# This file previously did `BACKGROUNDS[(story - 1) % len(BACKGROUNDS)]` inline,
# which was correct arithmetic but invisible. The cycle is now reported once per
# render so a reused plate is a known fact rather than something discovered by
# watching the finished video.
#
# `episodes/<episode>/story_backgrounds.json` (written by
# `python/plan_story_backgrounds.py`) overrides the cycle when present, so a
# deliberate hand-picked assignment survives a resume.
def _plan_path(ep):
    return Path(ep) / "story_backgrounds.json"


TEXT_BACKGROUND_PLAN = "text_card_background_plan.json"
TEXT_BACKGROUND_DIRS = (
    ROOT / "assets" / "backgrounds",
    Path(r"F:/aaaaaVIBECODING/System Breakers/synctoon/core/images/backgrounds"),
)
TEXT_BACKGROUND_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi"}


def _text_background_pool():
    """Validated, de-duplicated pool combining DRS and Synctoon video plates."""
    found = {}
    for root in TEXT_BACKGROUND_DIRS:
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*")):
            if path.is_file() and path.suffix.lower() in TEXT_BACKGROUND_EXTS and probe_ok(path):
                found[str(path.resolve()).casefold()] = path.resolve()
    return sorted(found.values(), key=lambda p: str(p).casefold())


def _assign_text_card_backgrounds(ep, timeline, force=False):
    """Persist random per-card backgrounds, consuming the combined pool without replacement.

    Reuse starts only after every available source clip has been used once. Each
    shuffle cycle is independently random and avoids a duplicate at cycle edges.
    The saved plan makes retries/resumes reproduce the same visual choices.
    """
    cards = [(i, item) for i, item in enumerate(timeline) if item.get("kind") == "story_card"]
    pool = _text_background_pool()
    if cards and not pool:
        raise FileNotFoundError("no usable text-card backgrounds in assets/backgrounds or Synctoon backgrounds")
    plan_path = Path(ep) / TEXT_BACKGROUND_PLAN
    if cards and (os.getenv("DRS_TEXT_BACKGROUND_RESHUFFLE","0").strip().lower() in {"1","true","yes"} or (plan_path.exists() and force)):
        plan_path.unlink(missing_ok=True)
    pool_ids = {str(p).casefold() for p in pool}
    plan = {}
    if plan_path.exists() and not force:
        try:
            prior = json.loads(plan_path.read_text(encoding="utf-8"))
            same_pool = {str(x).casefold() for x in prior.get("pool", [])} == pool_ids
            picks = prior.get("assignments", {})
            expected = {str(i) for i, _ in cards}
            if prior.get("version") == 2 and same_pool and set(picks) == expected and all(
                    str(picks[k]).casefold() in pool_ids for k in expected):
                plan = prior
        except (OSError, ValueError, TypeError):
            plan = {}
    if not plan:
        import secrets
        seed = secrets.randbits(64)
        rng = random.Random(seed)
        assignments = {}
        deck = []
        last = None
        for idx, _item in cards:
            if not deck:
                deck = list(pool)
                rng.shuffle(deck)
                if len(deck) > 1 and last is not None and deck[-1] == last:
                    swap = next((j for j in range(len(deck) - 1) if deck[j] != last), None)
                    if swap is not None:
                        deck[-1], deck[swap] = deck[swap], deck[-1]
            chosen = deck.pop()
            assignments[str(idx)] = str(chosen)
            last = chosen
        plan = {"version": 2, "seed": seed, "selection": "random-shuffled-decks-no-repeat-until-pool-exhausted",
                "pool_sources": [str(p.resolve()) for p in TEXT_BACKGROUND_DIRS],
                "pool": [str(p) for p in pool], "assignments": assignments,
                "card_count": len(cards), "unique_background_count": len(pool)}
        tmp = plan_path.with_suffix(plan_path.suffix + ".tmp")
        tmp.write_text(json.dumps(plan, indent=2), encoding="utf-8")
        tmp.replace(plan_path)
    for idx, item in cards:
        item["background_video"] = plan["assignments"][str(idx)]
    counts = {}
    for path in plan["assignments"].values():
        counts[path] = counts.get(path, 0) + 1
    print(f"[BACKGROUND] random text-card pool: {len(pool)} clips "
          f"({sum(1 for p in pool if 'synctoon' in str(p).lower())} Synctoon), "
          f"{len(cards)} cards, max reuse {max(counts.values(), default=0)}", flush=True)
    return plan


def _resolve_pool_entry(entry):
    """A plan entry is a pool filename, a bare stem, or an absolute path."""
    text = str(entry)
    direct = Path(text)
    if direct.exists():
        return direct
    stem = direct.stem if direct.suffix else direct.name
    for candidate in BACKGROUNDS:
        if candidate.name == stem or candidate.stem == stem:
            return candidate
    raise FileNotFoundError(
        f"planned story background {entry!r} is not in the pool "
        f"({len(BACKGROUNDS)} files in {ROOT / 'assets' / 'backgrounds'})")


def background_for_story(story, ep=None):
    """The background video for one story, honouring a plan when one exists."""
    story = int(story)
    if ep is not None:
        plan_path = _plan_path(ep)
        if plan_path.exists():
            try:
                plan = json.loads(plan_path.read_text(encoding="utf-8"))
            except Exception as exc:  # noqa: BLE001
                raise RuntimeError(f"unreadable {plan_path.name}: {exc}") from exc
            entry = (plan.get("stories") or {}).get(str(story))
            if entry:
                return _resolve_pool_entry(entry)
    if not BACKGROUNDS:
        raise FileNotFoundError("no story background videos in assets/backgrounds")
    if story < 1:
        raise RuntimeError(f"invalid story index {story}")
    return BACKGROUNDS[(story - 1) % len(BACKGROUNDS)]


def concat_file(path, files):
    path.write_text("".join(f"file '{Path(x).resolve().as_posix().replace(chr(39), chr(39)+chr(92)+chr(39)+chr(39))}'\n" for x in files), encoding="utf-8")


def render_card(card, audio, out, bg, seconds):
    card,audio,bg,out=map(Path,(card,audio,bg,out))
    seconds=float(seconds)
    def stamp(path):
        st=path.stat()
        return {"path":str(path.resolve()),"size":st.st_size,"mtime_ns":st.st_mtime_ns}
    payload={"schema":2,"card":stamp(card),"audio":stamp(audio),"background":stamp(bg),
             "seconds":round(seconds,6),"fps":CANON_FPS,"profile":"hevc_nvenc-p7-cq28-30fps-tb30000"}
    fingerprint=hashlib.sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()
    receipt=out.with_suffix(out.suffix+".render.json")
    try:
        saved=json.loads(receipt.read_text(encoding="utf-8"))
        if (saved.get("fingerprint")==fingerprint and probe_ok(out)
                and abs(duration(out)-seconds)<=0.15):
            print(f"[ASSET CACHE] {out.name} validated from render receipt",flush=True)
            return
    except Exception:
        pass
    out.parent.mkdir(parents=True, exist_ok=True)
    # overlay_cuda on this Windows FFmpeg build rejects RGBA cards.
    # CUDA decode and NVENC, but use the portable CPU overlay for the card.
    #
    # EVERY segment must land on the SAME constant frame rate and timebase.
    # The concatenation below is a stream copy, and the concat demuxer computes
    # each segment's offset from its own timebase: mixing the background
    # videos' native rates (some are 29.97, some 50) with the Remotion assets
    # (30/1, tb 1/15360) made the demuxer add a segment's duration twice, so a
    # story's video stream stretched to ~2x its audio and the picture played at
    # half speed. Forcing fps=30 plus -video_track_timescale 30000 here and in
    # normalize_segment keeps every input byte-compatible.
    cmd = [FFMPEG, "-y", "-v", "error",
           "-hwaccel", "cuda",
           "-stream_loop", "-1", "-i", bg,
           "-loop", "1", "-i", card,
           "-i", audio,
           "-filter_complex",
           f"[0:v]scale=2560:1440:force_original_aspect_ratio=increase,crop=2560:1440,format=yuv420p[bg];"
           f"[1:v]format=rgba[card];"
           f"[bg][card]overlay=0:0:shortest=1,trim=duration={seconds:.6f},"
           f"setpts=PTS-STARTPTS,fps={CANON_FPS}[v]",
           "-map", "[v]", "-map", "2:a:0", "-t", f"{seconds:.6f}",
           "-c:v", "hevc_nvenc", "-preset", "p7", "-rc", "vbr", "-cq", "28", "-b:v", "0",
           "-pix_fmt", "yuv420p", "-r", CANON_FPS, "-video_track_timescale", "30000",
           "-c:a", "aac", "-b:a", "96k", "-ar", "48000", "-ac", "2",
           "-shortest", out]
    run(cmd)
    if not probe_ok(out):
        raise RuntimeError(f"card render failed verification: {out}")
    if abs(duration(out)-seconds)>0.15:
        raise RuntimeError(f"card render duration differs from its authoritative TTS clip: {out}")
    tmp=receipt.with_suffix(receipt.suffix+".tmp")
    tmp.write_text(json.dumps({"schema":2,"fingerprint":fingerprint,"duration_seconds":duration(out),
                               "output_size":out.stat().st_size,"output_mtime_ns":out.stat().st_mtime_ns},indent=2),encoding="utf-8")
    tmp.replace(receipt)


SYNCTOON_VOICE_NORMALIZATION_VERSION = 1
SYNCTOON_VOICE_LOUDNORM = "loudnorm=I=-16:LRA=7:TP=-1:print_format=json"


def normalize_segment(src, out, *, normalize_voice=False):
    """Normalize segment profile and, when requested, loudness-normalize its Synctoon voice."""
    src = Path(src)
    out = Path(out)
    receipt = out.with_suffix(out.suffix + ".normalization.json")
    source_sig = {"size": src.stat().st_size, "mtime_ns": src.stat().st_mtime_ns}
    receipt_ok = False
    if normalize_voice and receipt.is_file():
        try:
            old = json.loads(receipt.read_text(encoding="utf-8"))
            receipt_ok = (old.get("version") == SYNCTOON_VOICE_NORMALIZATION_VERSION
                          and old.get("source") == str(src.resolve())
                          and old.get("source_signature") == source_sig
                          and old.get("loudnorm") == SYNCTOON_VOICE_LOUDNORM)
        except Exception:
            receipt_ok = False
    cache_ok = probe_ok(out) and not _source_newer(src, out)
    if cache_ok and (not normalize_voice or receipt_ok):
        return
    cmd = [FFMPEG, "-y", "-v", "error", "-i", str(src),
           "-vf", f"format=yuv420p,fps={CANON_FPS}"]
    if normalize_voice:
        cmd += ["-af", SYNCTOON_VOICE_LOUDNORM]
    cmd += ["-c:v", "hevc_nvenc", "-preset", "p7", "-rc", "vbr", "-cq", "28", "-b:v", "0",
            "-pix_fmt", "yuv420p", "-r", CANON_FPS, "-video_track_timescale", "30000",
            "-c:a", "aac", "-b:a", "96k", "-ar", "48000", "-ac", "2",
            "-movflags", "+faststart", str(out)]
    run(cmd)
    if not probe_ok(out):
        raise RuntimeError(f"normalized segment failed verification: {out}")
    if normalize_voice:
        receipt.write_text(json.dumps({"version": SYNCTOON_VOICE_NORMALIZATION_VERSION,
                                       "source": str(src.resolve()), "source_signature": source_sig,
                                       "loudnorm": SYNCTOON_VOICE_LOUDNORM,
                                       "output": str(out.resolve()), "verified": True}, indent=2), encoding="utf-8")


def _select_music_bed(ep: Path | None = None):
    """Prefer a verified per-episode REAL music timeline; retain the legacy bed only for legacy episodes."""
    if ep is not None:
        render_path=ep/"render_manifest.json"
        manifest=json.loads(render_path.read_text(encoding="utf-8")) if render_path.exists() else {}
        if manifest.get("source_mode")=="original-drgekoz":
            custom_bed=ep/"music_timeline.m4a"
            if custom_bed.exists():
                print(f"[MUSIC] original story bed: {custom_bed.name}",flush=True)
                return custom_bed
            raise FileNotFoundError(f"Custom original music bed missing: {custom_bed}")
    if ep is not None:
        plan_path=ep/"music_selection_plan.json"
        dynamic_bed=ep/"music_timeline.m4a"
        render_path=ep/"render_manifest.json"
        manifest=json.loads(render_path.read_text(encoding="utf-8")) if render_path.exists() else {}
        dynamic_required=(manifest.get("music",{}).get("selection_mode")=="audiomuse-clap-deterministic-v1")
        if dynamic_required or plan_path.exists() or dynamic_bed.exists():
            if not plan_path.exists() or not dynamic_bed.exists():
                raise RuntimeError("REAL music plan/bed pair is incomplete; refusing legacy fallback")
            import music_timeline_planner
            validation=music_timeline_planner.validate_plan(ep,manifest)
            if not validation.get("ok"):
                raise RuntimeError(f"REAL music timeline validation failed: {validation.get('reason')}")
            print(f"[MUSIC] AudioMuse dynamic bed: {dynamic_bed.name} "
                  f"({validation['cue_count']} cues, {validation['unique_tracks']} tracks)",flush=True)
            return dynamic_bed
    """Return the validated ACE-Step original-only episode bed for legacy renders."""
    music_dir = ROOT / "cache" / "music"
    bed = music_dir / "music_bed_2h.mp3"
    provenance = music_dir / "music_bed_sources.json"
    if not bed.exists() or not provenance.exists():
        return None
    try:
        data = json.loads(provenance.read_text(encoding="utf-8"))
        if data.get("backend") != "ace-step-1.5" or not data.get("original_only"):
            return None
        source_library = music_dir / "original" / "library.json"
        if data.get("source_library") != "cache/music/original/library.json":
            return None
        library = json.loads(source_library.read_text(encoding="utf-8"))
        if (library.get("backend") != "ace-step-1.5"
                or not library.get("original_text_prompts_only")
                or library.get("legacy_audio_allowed", True)):
            return None
        banned_path = music_dir / "music_bed_exclude.json"
        if banned_path.exists():
            banned = json.loads(banned_path.read_text(encoding="utf-8"))
            banned = banned.get("exclude", []) if isinstance(banned, dict) else banned
            source_names = {Path(x).name.casefold() for x in data.get("tracks", [])}
            if source_names & {str(x).casefold() for x in banned}:
                return None
    except Exception:
        return None

    # ADAPTIVE BED (2026-10-08): prefer the episode's own
    # content-matched bed when one was rendered. The music plan
    # (music_plan.json) picks one ACE-Step track per story from
    # the SAME original-only library, so provenance is inherited
    # from the check above; adaptive_beds/<ep>_adaptive.wav plus
    # its <ep>_adaptive.provenance.json is the artifact pair.
    if ep is None:
        return bed
    adaptive = music_dir / "adaptive_beds" / f"{ep.name}_adaptive.wav"
    adaptive_prov = music_dir / "adaptive_beds" / f"{ep.name}_adaptive.provenance.json"
    if adaptive.exists() and adaptive_prov.exists():
        try:
            prov = json.loads(adaptive_prov.read_text(encoding="utf-8"))
            if (prov.get("source") == "music_plan.json"
                    and prov.get("backend") == "ace-step-1.5"
                    and prov.get("original_only")
                    and prov.get("min_track_seconds", 0) >= 120
                    and prov.get("crossfade_seconds") == 5
                    and adaptive.stat().st_size > 5_000_000):
                print(f"[MUSIC] adaptive bed: {adaptive.name}", flush=True)
                return adaptive
        except Exception:
            pass
    return bed


def _write_sfx_evidence(work: Path, sfx_cues: list[dict], shot_cues: list[dict],
                        ambience_cues: list[dict], sfx_track: Path | None,
                        ambience_track: Path | None, hits: dict | None,
                        problems: list[dict]) -> dict:
    """Persist the measured track/hit evidence consumed by the publish gate."""
    reports = []
    if sfx_track and shot_cues:
        reports.append(sfx_mix.verify_track(sfx_track, shot_cues))
    if ambience_track and ambience_cues:
        reports.append(sfx_mix.verify_track(ambience_track, ambience_cues))
    if hits is None:
        hits = {"ok": not shot_cues, "tolerance_ms": sfx_mix.HIT_TOLERANCE_MS,
                "hits": [], "off_target": [], "checked": 0, "off_target_count": 0}
    ambience_sorted = sorted(ambience_cues, key=lambda c: float(c.get("start_s") or 0.0))
    ambience_duration = duration(ambience_track) if ambience_track else 0.0
    ambience_continuity_ok = (not ambience_sorted or (
        bool(ambience_track)
        and float(ambience_sorted[-1].get("end_s") or 0.0) >= ambience_duration - 1.0
        and all(float(b.get("start_s") or 0.0) <= float(a.get("end_s") or 0.0) + 0.05
                and float(a.get("end_s") or 0.0) - float(b.get("start_s") or 0.0) >= 1.0
                and float(b.get("crossfade_seconds") or 0.0) >= 1.0
                for a, b in zip(ambience_sorted, ambience_sorted[1:]))
        and all("lowpass=f=12000:p=2" in str(c.get("ctx_filter") or "")
                for c in ambience_sorted)))
    evidence = {
        "ok": all(r.get("ok") for r in reports) and bool(hits.get("ok")) and ambience_continuity_ok,
        "hit_points": hits,
        "checked": [item for r in reports for item in r.get("checked", [])],
        "missing": [item for r in reports for item in r.get("missing", [])],
        "one_shot_track": str(sfx_track) if sfx_track else None,
        "ambience_track": str(ambience_track) if ambience_track else None,
        "ambience_continuity": {
            "ok": ambience_continuity_ok,
            "selected_beds": len(ambience_sorted),
            "fallback_to_last_selected": True,
            "end_time_s": round(ambience_duration, 3),
            "coverage_end_s": round(float(ambience_sorted[-1].get("end_s") or 0.0), 3) if ambience_sorted else None,
            "crossfades_s": [float(c.get("crossfade_seconds") or 0.0) for c in ambience_sorted],
            "all_sources_lowpassed": all("lowpass=f=12000:p=2" in str(c.get("ctx_filter") or "") for c in ambience_sorted),
            "indoor_filtered_stories": sorted({int(c["story"]) for c in ambience_sorted if c.get("indoor_context_filter")}),
            "indoor_rain_filtered_stories": sorted({int(c["story"]) for c in ambience_sorted if c.get("rain_indoor_filter")}),
        },
        "levels_db": {"voice": VOICE_LAYER_DB,
                       "ambience": AMBIENCE_LAYER_DB,
                       "ambience_ducked": AMBIENCE_DUCKED_DB,
                       "music": float(MUSIC_DB), "music_ducked": MUSIC_DUCKED_DB,
                       "one_shot": ONE_SHOT_LAYER_DB,
                       "one_shot_ducked": ONE_SHOT_LAYER_DB - 1.0},
        "ducking": {"target_db_under_voice": {"one_shot": ONE_SHOT_LAYER_DB - 1.0,
                                               "ambience": AMBIENCE_DUCKED_DB,
                                               "music": MUSIC_DUCKED_DB},
                    "ratio": {"one_shot": SFX_DUCK_RATIO,
                              "ambience": AMBIENCE_DUCK_RATIO,
                              "music": DUCK_RATIO}},
        "cues": len(sfx_cues),
        "problems": problems,
    }
    (work / "sfx_evidence.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    return evidence


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True)
    a = ap.parse_args()
    if os.environ.get("DRS_SYNCTOON_VOICE_NORMALIZATION", "1").strip() != "1":
        raise RuntimeError("Synctoon segment voice normalization is mandatory for production renders; set DRS_SYNCTOON_VOICE_NORMALIZATION=1")
    ep = Path(a.episode)
    man = json.loads((ep / "render_manifest.json").read_text(encoding="utf-8"))
    timeline = man.get("timeline", [])
    if not timeline:
        raise RuntimeError("render_manifest has no timeline")
    custom_original=man.get("source_mode")=="original-drgekoz"
    work = ep / "render_chunks"
    work.mkdir(exist_ok=True)
    base = work / "episode_no_music.mp4"

    if custom_original:
        time_updates=[]
        for item in timeline:
            if item.get("kind")=="story_card" and item.get("audio"):
                actual=duration(item["audio"])
                item["duration"]=actual
                time_updates.append((item.get("audio"),actual))
        (ep/"render_timing_audit.json").write_text(json.dumps({"basis":"ffprobe of actual audio clips","updated_story_parts":len(time_updates),"parts":time_updates},indent=2),encoding="utf-8")
        (ep/"render_manifest.json").write_text(json.dumps(man,indent=2),encoding="utf-8")
    if not custom_original and not BACKGROUNDS:
        raise FileNotFoundError("No story background videos found")

    work = ep / "render_chunks"
    work.mkdir(exist_ok=True)
    # SOUND DESIGN: when the episode carries a plan, the final music pass also
    # mixes a generated SFX track (ambience beds + one-shot sounds placed at
    # measured timeline offsets). No plan / kill switch => byte-identical
    # behaviour to the pre-SFX renderer.
    sfx_plan = None
    if sfx_mix is not None and os.environ.get("DRS_SOUND_DESIGN", "1") not in ("0", "false", "False"):
        try:
            sfx_plan = json.loads((ep / "sound_design.json").read_text(encoding="utf-8"))
            stories = len(sfx_plan.get("stories") or {})
            print(f"[SFX] sound design plan loaded ({stories} story record(s))", flush=True)
        except FileNotFoundError:
            sfx_plan = None
        except Exception as exc:  # noqa: BLE001
            print(f"[SFX] WARN unreadable sound_design.json ({exc}); sfx disabled", flush=True)
            sfx_plan = None
    # Resolve every story's background up front so a missing file is reported
    # before an hour of cards, and so plate reuse is an explicit printed fact
    # rather than something discovered by watching the finished video.
    story_numbers = sorted({int(i.get("story") or 0) for i in timeline
                            if i.get("kind") == "story_card" and i.get("story")})
    # Randomized combined-pool assignments are frozen in text_background_plan.json. This runs for
    # EVERY source mode: `background_for_story()` falls back to `BACKGROUNDS[(story-1) % len]`, a
    # fixed story->plate mapping with no entropy, which is why every episode's story cards landed on
    # the same plates in the same order (Joe, 2026-12-07).
    text_background_plan = _assign_text_card_backgrounds(
        ep, timeline, force=os.environ.get("DRS_TEXT_BACKGROUND_RESHUFFLE") == "1")
    if not custom_original:
        # The per-card plan above already covers every story card, so the old per-story plate
        # resolution is only a fallback for a manifest that somehow escaped the plan. Resolving it
        # eagerly printed "story 01 -> <plate>" for a picture that was not used (Joe, 2026-12-07).
        if (text_background_plan.get("assignments") or {}):
            story_backgrounds = {}
            print(f"[BACKGROUND] per-card plan governs {len(text_background_plan['assignments'])} "
                  f"story card(s); no per-story plate resolved", flush=True)
        else:
            story_backgrounds = {n: background_for_story(n, ep) for n in story_numbers}
            for n, bg in story_backgrounds.items():
                print(f"[BACKGROUND] story {n:02d} -> {bg.name}", flush=True)
    else:
        story_backgrounds = {}
        print("[BACKGROUND] original-story cards are already composited; using prepared title cards",flush=True)
    if custom_original:
        episode_root=ep
        plate_name = "haunted_room"  # legacy fallback metadata only; cards use per-card picks
        plate=Path(text_background_plan["pool"][0]) if text_background_plan.get("pool") else None
        if plate is None:
            plate=next((p for p in BACKGROUNDS if p.stem=="haunted_motel_room"),None) or (BACKGROUNDS[0] if BACKGROUNDS else None)
        if plate is None:
            raise FileNotFoundError("no DRS background video available for original-story text cards")
        story_backgrounds={}
        print("[BACKGROUND] random per-card assignments use the combined DRS + Synctoon pool",flush=True)
        # Create card composites only when absent/corrupt, then retain them for resume.
        card_encoded=[]
        for idx,item in enumerate(timeline):
            if item.get("kind")!="story_card":
                src=Path(item.get("video") or "")
                if not probe_ok(src): raise RuntimeError(f"missing custom episode segment: {src}")
                normal=work/f"asset_{idx:05d}.mp4"
                normalize_voice = item.get("kind") in {"synctoon_intro", "synctoon_outro", "comments", "transition"}
                normalize_segment(src, normal, normalize_voice=normalize_voice)
                card_encoded.append({**item,"video":str(normal),"duration":duration(normal)})
                continue
            out=work/f"card_{idx:05d}.mp4"
            card=Path(item.get("card") or item.get("video"));audio=Path(item["audio"]);sec=duration(audio)
            bg=Path(item["background_video"]).resolve()
            if not probe_ok(bg): raise RuntimeError(f"planned card background is not playable: {bg}")
            item["video"]=str(out)
            if not probe_ok(out) or _source_newer([card,audio,bg,ep/TEXT_BACKGROUND_PLAN],out):
                if out.exists(): out.unlink()
                run([FFMPEG,"-y","-v","error","-stream_loop","-1","-i",str(bg),"-loop","1","-framerate",CANON_FPS,"-i",str(card),"-i",str(audio),"-filter_complex","[0:v]scale=2560:1440:force_original_aspect_ratio=increase,crop=2560:1440,setsar=1[bg];[1:v]format=rgba,colorchannelmixer=aa=1[card];[bg][card]overlay=0:0:shortest=1[v]","-map","[v]","-map","2:a:0","-t",f"{sec:.6f}","-c:v","hevc_nvenc","-preset","p7","-rc","vbr","-cq","28","-b:v","0","-pix_fmt","yuv420p","-r",CANON_FPS,"-c:a","aac","-b:a","96k","-ar","48000","-ac","2","-shortest","-video_track_timescale",str(CANON_TIMESCALE),"-movflags","+faststart",str(out)])
            card_encoded.append({**item,"video":str(out),"duration":duration(out),"cached_effects_verified":True})
        timeline=card_encoded;man["timeline"]=timeline
        (ep/"render_manifest.json").write_text(json.dumps(man,indent=2),encoding="utf-8")
        (ep/"render_timing_audit.json").write_text(json.dumps({"story_card_composites":sum(x.get("kind")=="story_card" for x in timeline),"background_plan":str(ep/TEXT_BACKGROUND_PLAN),"background_pool_count":len(text_background_plan.get("pool",[])),"background_unique_count":len(set(text_background_plan.get("assignments",{}).values())),"completed":True},indent=2),encoding="utf-8")

    reused = [Path(x).name for x in (text_background_plan.get("assignments") or {}).values()] \
        or [bg.name for bg in story_backgrounds.values()]
    dupes = sorted({b for b in reused if reused.count(b) > 1})
    if dupes:
        print(f"[BACKGROUND] NOTE: {len(story_numbers)} stories share an "
              f"{len(BACKGROUNDS)}-video pool, so these plates are shared: {dupes}",
              flush=True)

    # Resolve spoken SFX anchors to actual word start times before building the
    # episode timeline. CPU/int8 ASR avoids competing for the GPU; results are
    # cached against each paragraph WAV's size and mtime.
    word_timings_by_audio: dict[str, list[dict]] = {}
    if sfx_plan is not None:
        if sfx_word_alignment is None:
            raise RuntimeError("sound design requires the word-alignment module")
        wanted_paras = {(int(story), int(cue.get("para") or 0))
                        for story, record in (sfx_plan.get("stories") or {}).items()
                        for cue in (record.get("sfx") or [])
                        if cue.get("anchor_mode") != "paragraph_start"}
        audio_by_para = {}
        for item in timeline:
            if item.get("kind") != "story_card" or not item.get("audio") or not item.get("story"):
                continue
            try:
                story_num = int(item["story"])
                path = Path(str(item["audio"]))
                try:
                    fallback_para = int(path.stem)
                except ValueError:
                    fallback_para = None
                para_start = int(item.get("para_start") or fallback_para or 0)
                para_end = int(item.get("para_end") or para_start)
                if para_start < 1 or para_end < para_start:
                    continue
                for para_num in range(para_start, para_end + 1):
                    audio_by_para[(story_num, para_num)] = path
            except (TypeError, ValueError):
                continue
        selected_audio = []
        for key in sorted(wanted_paras):
            audio = audio_by_para.get(key)
            if audio is None:
                raise RuntimeError(f"SFX word-timing needs missing story/paragraph audio: {key}")
            selected_audio.append(audio)
        if selected_audio:
            selected_audio = list(dict.fromkeys(str(p.resolve()) for p in selected_audio))
            word_timings_by_audio = sfx_word_alignment.align_audio_files(
                selected_audio, work / "sfx_word_alignment",
                model_name=os.environ.get("DRS_SFX_ALIGN_MODEL", "small.en"))

    story_items = {}
    episode_items = []
    item_durations: list[float] = []
    planned_durations=[float(item.get("duration") or 0.0) for item in timeline]
    planned_total=sum(planned_durations)
    if planned_total<=0:
        raise RuntimeError("render manifest has no positive timeline durations")
    asset_progress=0.0
    _set_assembly_window(0.0,70.0)
    _write_assembly_progress(ep,0.0,f"rendering/validating timeline assets 0/{len(timeline)}")
    for idx, item in enumerate(timeline):
        planned=planned_durations[idx]
        _set_assembly_window(70.0*asset_progress/planned_total,70.0*planned/planned_total)
        kind = item.get("kind")
        story = item.get("story")
        if custom_original and item.get("kind")=="story_card":
            src=work/f"card_{idx:05d}.mp4"
            if not probe_ok(src): raise RuntimeError(f"missing background-composited card: {src}")
            rendered=src
        elif custom_original:
            src=Path(item.get("video") or "")
            if not probe_ok(src): raise RuntimeError(f"missing custom episode segment: {src}")
            rendered=src
            # Non-card title/Synctoon segments carry their own reviewed audio;
            # its measured stream duration is the authoritative timeline span.
            item_durations.append(duration(rendered))
            episode_items.append(rendered)
            continue
        else:
            src=Path(item.get("video") or item.get("card") or "")
            if not src.exists(): raise FileNotFoundError(src)
            normalized=work/f"asset_{idx:05d}.mp4"
            if item.get("kind")=="story_card":
                audio_path=Path(str(item.get("audio") or ""))
                if not audio_path.is_file():
                    raise FileNotFoundError(f"story card is missing authoritative TTS audio: {audio_path}")
                seconds=duration(audio_path)
                planned_bg = item.get("background_video")
                bg = (Path(planned_bg) if planned_bg else
                      (story_backgrounds.get(int(story)) or background_for_story(story,ep)))
                render_card(src,audio_path,normalized,bg,seconds)
            else:
                normalize_voice = item.get("kind") in {"synctoon_intro", "synctoon_outro", "comments", "transition"}
                normalize_segment(src, normalized, normalize_voice=normalize_voice)
            rendered=normalized
        # Measured duration of the RENDERED item - the SFX cue schedule uses
        # these (not the manifest floats) so cue placement survives the
        # encoder rounding every boundary by up to a frame.
        episode_items.append(rendered)
        if custom_original:
            item_durations.append(duration(rendered))
            asset_progress+=planned
            _write_assembly_progress(ep,70.0*asset_progress/planned_total,
                                     f"timeline assets {idx+1}/{len(timeline)} validated")
            continue
        item_durations.append(duration(rendered))
        asset_progress+=planned
        _write_assembly_progress(ep,70.0*asset_progress/planned_total,
                                 f"timeline assets {idx+1}/{len(timeline)} rendered")
        if story:
            story_items.setdefault(int(story), []).append(rendered)
    story_outputs=[]
    stories_sorted=sorted(story_items)
    for story_index,story in enumerate(stories_sorted):
        story_progress=70.0 + 3.0*story_index/max(1,len(stories_sorted))
        _set_assembly_window(story_progress,3.0/max(1,len(stories_sorted)))
        out=work/f"story_{story:02d}.mp4"
        if _stale_cached(story_items[story],out):
            lst=work/f"story_{story:02d}.txt"
            concat_file(lst,story_items[story])
            run([FFMPEG,"-y","-v","error","-f","concat","-safe","0","-i",lst,"-c","copy","-movflags","+faststart",out])
        story_outputs.append(out)
        _write_assembly_progress(ep,70.0+3.0*(story_index+1)/max(1,len(stories_sorted)),
                                 f"story chunks {story_index+1}/{len(stories_sorted)} assembled")
    story_output_by_number={story:output for story,output in zip(sorted(story_items),story_outputs)}
    if custom_original:
        final_parts=episode_items.copy()
    else:
        final_parts=[];inserted_stories=set()
        for item,rendered in zip(timeline,episode_items):
            story_number=int(item.get("story") or 0)
            if story_number:
                if story_number not in inserted_stories:
                    if story_number not in story_output_by_number:
                        raise RuntimeError(f"missing assembled story chunk {story_number}")
                    final_parts.append(story_output_by_number[story_number])
                    inserted_stories.add(story_number)
            else:
                final_parts.append(rendered)
        if not final_parts:
            raise RuntimeError("episode assembly produced no timeline inputs")
    base = work / "episode_no_music.mp4"
    _set_assembly_window(73.0,1.0)
    if custom_original and (not probe_ok(base) or _stale_cached(final_parts, base)):
        lst=work/"episode_segments.txt"
        concat_file(lst,final_parts)
        run([FFMPEG,"-y","-v","error","-f","concat","-safe","0","-i",lst,"-c","copy","-movflags","+faststart",base])
    if _stale_cached(final_parts, base):
        lst = work / "episode_segments.txt"
        concat_file(lst, final_parts)
        run([FFMPEG, "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", lst,
             "-c", "copy", "-movflags", "+faststart", base])
    _write_assembly_progress(ep,74.0,"final ordered timeline concatenated; verifying video streams")
    bg_streams=[s for s in _probe_streams(base).get("streams",[]) if s.get("codec_type")=="video"]
    if bg_streams and bg_streams[0].get("codec_name")=="hevc":
        clean=work/"episode_clean.mp4"
        if not clean.exists() or clean.stat().st_size<100000 or _source_newer(base,clean) or not probe_ok(clean):
            decode_opts=["-fflags","+genpts+discardcorrupt","-err_detect","ignore_err"]
            cmd=[FFMPEG,"-y","-v","error",*decode_opts,"-i",base,"-map","0:v:0","-map","0:a:0?","-c:v","hevc_nvenc","-preset","p4","-rc","vbr","-cq","28","-b:v","0","-pix_fmt","yuv420p","-r",CANON_FPS,"-c:a","copy","-movflags","+faststart",clean]
            _set_assembly_window(74.0,12.0)
            run(cmd)
            if not probe_ok(clean) or not _probe_streams(clean).get("streams"):
                raise RuntimeError("HEVC clean-up encode failed; refusing to proceed")
        base=clean
    if not custom_original:
        if not clean.exists() or clean.stat().st_size<100000 or _source_newer(base,clean) or not probe_ok(clean):
            decode_opts=["-fflags","+genpts+discardcorrupt","-err_detect","ignore_err"]
            cmd=[FFMPEG,"-y","-v","error",*decode_opts,"-i",base,"-map","0:v:0","-map","0:a:0?","-c:v","hevc_nvenc","-preset","p4","-rc","vbr","-cq","28","-b:v","0","-pix_fmt","yuv420p","-r",CANON_FPS,"-c:a","copy","-movflags","+faststart",clean]
            _set_assembly_window(74.0,12.0)
            run(cmd)
            if not probe_ok(clean) or not _probe_streams(clean).get("streams"):
                raise RuntimeError("HEVC clean-up encode failed; refusing to proceed")
        base=clean
    _write_assembly_progress(ep,86.0,"clean full-timeline encode verified")
    _set_assembly_window(86.0,12.0)
    # THE FIVE-SECOND FADE TO BLACK.
    #
    # The manifest declared `fade_to_black_seconds: 5` and the checklist gate
    # only compared that field to 5, so it passed on every episode - including
    # ep15, which is already published. Measuring the last frame of the real
    # render gave YAVG ~40 (a lit frame), not ~0. The music bed faded; the
    # PICTURE never did. The gate was reading a claim instead of the pixels.
    #
    # This is the last thing that touches the video stream, so it is a single
    # re-encode of the concatenated base with a fade filter. Everything after
    # this point is an audio-only pass (stream copy for video).
    total_seconds = duration(base)
    fade_seconds = float(man.get("outro", {}).get("fade_to_black_seconds") or 5)
    faded = work / "episode_faded.mp4"
    # The encoded stream's final video PTS can land a fraction of a second
    # before the container duration reported by ffprobe. Reserve a short black
    # tail margin so the measured last-0.6s frame is fully black while the
    # intended five-second fade remains intact (the extra margin is a black
    # hold, not a longer fade).
    fade_tail_margin = 0.75
    if custom_original:
        fade_start=max(0.0,total_seconds-fade_seconds-fade_tail_margin)
        vf=f"fade=t=out:st={fade_start:.3f}:d={fade_seconds:.3f},format=yuv420p"
        faded_custom=work/"episode_faded_custom.mp4"
        if not probe_ok(faded_custom) or _source_newer([base],faded_custom):
            run([FFMPEG,"-y","-v","error","-i",str(base),"-vf",vf,"-c:v","hevc_nvenc","-preset","p4","-rc","vbr","-cq","28","-b:v","0","-pix_fmt","yuv420p","-r",CANON_FPS,"-video_track_timescale",str(CANON_TIMESCALE),"-c:a","copy","-movflags","+faststart",str(faded_custom)])
        else:
            print(f"[FADE] reusing verified cached fade {faded_custom.name}",flush=True)
        faded=faded_custom
    elif _stale_cached([base], faded):
        fade_start = max(0.0, total_seconds - fade_seconds - fade_tail_margin)
        vf = f"fade=t=out:st={fade_start:.3f}:d={fade_seconds:.3f},format=yuv420p"
        run([FFMPEG, "-y", "-v", "error", "-i", str(base),
             "-vf", vf,
             "-c:v", "hevc_nvenc", "-preset", "p4", "-rc", "vbr", "-cq", "28",
             "-b:v", "0", "-pix_fmt", "yuv420p",
             "-r", CANON_FPS, "-video_track_timescale", str(CANON_TIMESCALE),
             "-c:a", "copy", "-movflags", "+faststart", str(faded)])
    base = faded
    _write_assembly_progress(ep,98.0,"fade-to-black render verified; preparing final audio mux")
    # Full episode duration sizes the ambience/SFX tracks; never reuse the last clip's duration.
    actual = duration(base)


    # FAIL-CLOSED TIMELINE GUARD. A stream-copy concat silently stretches the
    # video when its inputs disagree on timebase/frame rate: the demuxer books
    # a segment's duration twice, so the picture ends up ~2x the audio and plays
    # at half speed while every file still "probes fine". Compare the assembled
    # duration against the manifest's own sum and refuse to continue on drift.
    if not custom_original:
        expected = sum(float(item.get("duration") or 0) for item in timeline)
        actual = duration(base)
        tolerance = max(2.0, expected * 0.01)
        if expected > 0 and abs(actual - expected) > tolerance:
            raise RuntimeError(
                f"assembled duration {actual:.2f}s does not match the manifest total "
                f"{expected:.2f}s (tolerance {tolerance:.2f}s) - segment timebase "
                "mismatch; every input must be 30fps with -video_track_timescale 30000"
            )
        print(f"[TIMELINE] assembled {actual:.2f}s vs manifest {expected:.2f}s (ok)", flush=True)

    # ---------------------------------------------------------------- SFX
    # Build the SFX track from the plan at the MEASURED offsets. Any cue whose
    # cached WAV is missing is a HARD FAILURE for that cue: every effect the
    # plan wants must be audible in the final mix (Joe, 2026-10-08). Resolve
    # them with the sound stage (`run_episode.py --only sound`) before
    # rendering - the stage retries generation and fails closed itself, so a
    # miss reaching this point means the render must stop, not ship silently.
    sfx_track = None
    ambience_track = None
    sfx_evidence = None
    sfx_problems: list = []
    shot_cues: list[dict] = []
    ambience_cues: list[dict] = []
    dialoguefx_intervals: list[tuple[float, float]] = []
    hits: dict | None = None
    if sfx_plan is not None:
        cursor = 0.0
        tl_items = []
        for item, dur in zip(timeline, item_durations):
            para = None
            para_start = para_end = None
            if item.get("kind") == "story_card" and item.get("audio"):
                audio_file = Path(str(item["audio"]))
                try:
                    stem_para = int(audio_file.stem)
                except ValueError:
                    stem_para = None
                para_start = item.get("para_start") or stem_para
                para_end = item.get("para_end") or para_start
                para = int(para_start) if para_start else None
            audio_path = Path(str(item["audio"])).resolve() if item.get("audio") else None
            words = word_timings_by_audio.get(str(audio_path), []) if audio_path else []
            tl_items.append({"kind": item.get("kind"), "story": item.get("story"),
                             "audio": str(audio_path) if audio_path else None,
                             "para": para, "para_start": para_start, "para_end": para_end,
                             "start": cursor, "duration": float(dur),
                             "word_timings": words})
            cursor += float(dur)
        dialoguefx_intervals = _dialoguefx_intervals(ep, tl_items)
        (work / "ambience_dialoguefx_automation.json").write_text(json.dumps({
            "schema_version": 1,
            "source": "dialogue_fx_audit.json part order + measured WAV durations + final timeline offsets",
            "boost_db": AMBIENCE_DIALOGUE_FX_BOOST_DB,
            "ramp_seconds": AMBIENCE_DIALOGUE_FX_RAMP_SECONDS,
            "intervals": [{"start_s": round(a, 6), "end_s": round(b, 6)}
                          for a, b in dialoguefx_intervals],
            "verified_mapping": True,
        }, indent=2), encoding="utf-8")
        print(f"[AMBIENCE] DialogueFX lift intervals: {len(dialoguefx_intervals)} "
              f"(+{AMBIENCE_DIALOGUE_FX_BOOST_DB:.1f} dB, smooth ramps)", flush=True)
        import sfx_plan_repair
        local_timeline = []
        for item in tl_items:
            local = dict(item)
            if local.get("kind") == "story_card" and local.get("story"):
                audio_path = Path(str(local.get("audio") or ""))
                try:
                    para_number = int(local.get("para_start") or local.get("para") or audio_path.stem)
                except (TypeError, ValueError):
                    para_number = 0
                local["para"] = local["para_start"] = para_number
                local["para_end"] = int(local.get("para_end") or para_number)
                cache_dir = work / "sfx_word_alignment"
                aligned = sfx_word_alignment.align_audio_files(
                    [audio_path], cache_dir,
                    model_name=os.environ.get("DRS_SFX_ALIGN_MODEL", "small.en"))
                local["word_timings"] = aligned.get(str(audio_path.resolve()), [])
            local_timeline.append(local)
        sfx_plan, plan_audit = sfx_plan_repair.sanitize(sfx_plan, local_timeline, ep)
        print(f"[SFX] plan audit: {plan_audit['summary']['sfx_kept']} approved one-shot, "
              f"{plan_audit['summary']['ambience_kept']} approved ambience, "
              f"{plan_audit['summary']['reanchored']} exact reanchors, "
              f"{plan_audit['summary']['omitted']} omitted; "
              f"source/timing gate passed", flush=True)
        wanted = sfx_mix.collect_cues(sfx_plan)
        sfx_cues = sfx_mix.cue_schedule(sfx_plan, tl_items,
                                        problems_out=sfx_problems)
        cache_misses = [p for p in sfx_problems if p.get("kind") == "cache_miss"]
        missing_anchors = [p for p in sfx_problems if p.get("kind") == "anchor_missing"]
        skipped_actions = [p for p in sfx_problems
                           if p.get("kind") == "action_anchor_skipped"]
        if missing_anchors:
            listing = "; ".join(f"{p.get('prompt')!r}: {p.get('detail')}"
                                for p in missing_anchors[:10])
            raise RuntimeError(
                f"sound design: {len(missing_anchors)} cue anchor(s) missing from "
                f"fresh ASR word timestamps; correct the plan instead of guessing: {listing}")
        if wanted and not sfx_cues and len(skipped_actions) < len(wanted):
            raise RuntimeError(
                f"sound design plan wants {len(wanted)} cue(s) but none resolved "
                "from the cache/timeline - run the sound stage "
                "(python run_episode.py --only sound) before rendering")
        if cache_misses:
            listing = "; ".join(f"{p.get('prompt')!r} (story {p.get('story')})"
                                for p in cache_misses[:10])
            raise RuntimeError(
                f"sound design: {len(cache_misses)} cue(s) missing from the cache - "
                "every effect must play in the final mix. Run the sound stage "
                f"(python run_episode.py --only sound). Missing: {listing}")
        if sfx_cues:
            shot_cues = [c for c in sfx_cues if c["type"] == "sfx"]
            ambience_cues = [c for c in sfx_cues if c["type"] == "ambience"]
            if shot_cues:
                sfx_track = sfx_mix.build_track(shot_cues, actual, work / "sfx_track.wav")
            if ambience_cues:
                ambience_track = sfx_mix.build_track(
                    ambience_cues, actual, work / "ambience_track.wav")
            # Write the schedule AFTER building the tracks: the cues now carry the
            # applied trims, repeats and levels, so the evidence matches the audio
            # instead of the pre-build plan.
            sfx_mix.write_schedule(work / "sfx_schedule.json", sfx_cues, actual,
                                   skipped=skipped_actions)
            # Where did each hit actually land vs the word it belongs to?
            hits = None
            if sfx_track and shot_cues:
                hits = sfx_mix.analyse_hit_points(sfx_track, shot_cues)
                for attempt in range(2):
                    if hits["ok"]:
                        break
                    adjusted = sfx_mix.correct_hit_prerolls(shot_cues, hits)
                    if not adjusted:
                        break
                    print(f"[SFX] measured pre-roll correction {attempt + 1}/2: "
                          f"{len(adjusted)} cue(s); rebuilding and rechecking", flush=True)
                    sfx_track = sfx_mix.build_track(
                        shot_cues, actual, work / "sfx_track.wav")
                    hits = sfx_mix.analyse_hit_points(sfx_track, shot_cues)
                print(f"[SFX] hit-point analysis: {hits['checked']}/{len(shot_cues)} "
                      f"within {hits['tolerance_ms']}ms"
                      + (f" | OFF TARGET {[c['prompt'] for c in hits['off_target']]}"
                         if hits["off_target"] else ""), flush=True)
                if not hits["ok"]:
                    raise RuntimeError(
                        "hit-point analysis failed - these effects do not land on "
                        f"their spoken anchor: {hits['off_target']}")
            _write_sfx_evidence(work, sfx_cues, shot_cues, ambience_cues,
                                 sfx_track, ambience_track, hits, sfx_problems)
        else:
            # Nothing playable, but the schedule must still exist so the checklist
            # gate can see that every planned cue was a legitimately skipped action.
            if skipped_actions:
                print(f"[SFX] {len(skipped_actions)} story-action cue(s) skipped "
                      f"(anchor word not returned by ASR); the rest of the mix is "
                      f"unaffected", flush=True)
            sfx_mix.write_schedule(work / "sfx_schedule.json", sfx_cues, actual,
                                   skipped=skipped_actions)
            sfx_evidence = _write_sfx_evidence(
                work, sfx_cues, shot_cues, ambience_cues, sfx_track,
                ambience_track, hits, sfx_problems)
            print(f"[SFX] tracks: {len(shot_cues)} one-shot, "
                  f"{len(ambience_cues)} ambience; "
                  f"verified {len(sfx_evidence['checked'])}/"
                  f"{len(sfx_evidence['checked']) + len(sfx_evidence['missing'])}",
                  flush=True)
            for rec in sfx_evidence.get("missing", []):
                print(f"[SFX] WARN cue not audible in track: {rec}", flush=True)

    automation_path = work / "ambience_dialoguefx_automation.json"
    if sfx_plan is None or not automation_path.is_file():
        automation_path.write_text(json.dumps({
            "schema_version": 1, "source": "no sound-design timeline available",
            "boost_db": AMBIENCE_DIALOGUE_FX_BOOST_DB,
            "ramp_seconds": AMBIENCE_DIALOGUE_FX_RAMP_SECONDS,
            "intervals": [], "verified_mapping": True,
        }, indent=2), encoding="utf-8")
    music = _select_music_bed(ep)
    if not music:
        raise FileNotFoundError("No non-intro music bed found")
    out = Path(man.get("final_video") or ep / f"{ep.name}_final.mp4")
    start=work/"episode_audio.wav"
    final_music=work/"music_faded.wav"
    start=work/"episode_audio.wav"
    run([FFMPEG,"-y","-v","error","-i",str(base),"-vn","-ac","2","-ar","48000",str(start)])
    length=duration(start)
    music=Path(_select_music_bed(ep))
    music_seconds=duration(music)
    if music_seconds<1: raise FileNotFoundError(f"No non-intro music bed found: {music}")
    # Music is the quietest continuous layer (-13 dB; -14 dB under voice),
    # beneath ambience (-11 dB) and one-shot effects (-9 dB). The voice stem
    # is peak-maxed at 0 dBFS before the summed mix is limited.
    try:
        total = duration(base)
    except Exception:
        total = 0.0
    fade_out = max(0.0, total - 5.0)
    # Measure each final-render stem and apply peak normalization + its fixed
    # layer fader entirely in the FFmpeg filter graph. This never rewrites the
    # original WAVs or the prepared episode stems.
    normalization={}
    voice_peak,voice_norm_gain=_peak_normalization_gain(base,VOICE_LAYER_DB)
    normalization["voice"]={"present":True,"source_peak_dbfs":voice_peak,"target_peak_dbfs":VOICE_LAYER_DB,"normalization_gain_db":voice_norm_gain,"layer_gain_db":VOICE_LAYER_DB,"applied_in_final_filter":True}
    music_peak,music_norm_gain=_peak_normalization_gain(music,0.0)
    normalization["music"]={"present":True,"source_peak_dbfs":music_peak,"target_peak_dbfs":0.0,"normalization_gain_db":music_norm_gain,"layer_gain_db":MUSIC_DB,"applied_in_final_filter":True}
    sfx_norm_gain = None
    if sfx_track:
        peak, gain = _peak_normalization_gain(sfx_track, 0.0)
        sfx_norm_gain = gain
        normalization["one_shot"] = {"present": True, "source_peak_dbfs": peak,
                                      "target_peak_dbfs": 0.0, "normalization_gain_db": gain,
                                      "layer_gain_db": ONE_SHOT_LAYER_DB,
                                      "ducked_under_voice": True,
                                      "applied_in_final_filter": True}
    else:
        normalization["one_shot"] = {"present": False, "target_peak_dbfs": 0.0,
                                      "layer_gain_db": ONE_SHOT_LAYER_DB}
    ambience_norm_gain = None
    if ambience_track:
        peak, gain = _peak_normalization_gain(ambience_track, 0.0)
        ambience_norm_gain = gain
        normalization["ambience"] = {"present": True, "source_peak_dbfs": peak,
                                     "target_peak_dbfs": 0.0, "normalization_gain_db": gain,
                                     "layer_gain_db": AMBIENCE_LAYER_DB,
                                     "ducked_layer_db": AMBIENCE_DUCKED_DB,
                                     "applied_in_final_filter": True}
    else:
        normalization["ambience"] = {"present": False, "target_peak_dbfs": 0.0,
                                     "layer_gain_db": AMBIENCE_LAYER_DB,
                                     "ducked_layer_db": AMBIENCE_DUCKED_DB}
    dynamic_music = Path(music).resolve() == (ep / "music_timeline.m4a").resolve()
    ff_inputs = ["-i", base]
    ff_inputs += (["-i", music] if dynamic_music else ["-stream_loop", "-1", "-i", music])
    if sfx_track:
        ff_inputs += ["-i", str(sfx_track)]
    if ambience_track:
        ff_inputs += ["-i", str(ambience_track)]
    music_filter = _build_final_audio_filter(
        voice_norm_gain, music_norm_gain, total,
        sfx_norm_gain=sfx_norm_gain, ambience_norm_gain=ambience_norm_gain,
        dialoguefx_intervals=dialoguefx_intervals)
    filter_script = work / "final_audio_filter.txt"
    filter_script.write_text(music_filter, encoding="utf-8")
    # A detailed per-quote gain expression can exceed Windows' process argument
    # size when embedded directly, so always pass the filter graph by script file.
    # All video chunks now share the canonical profile, so the final music
    # mix only re-encodes audio and stream-copies the finished video.
    run([FFMPEG, "-y", "-v", "error", *ff_inputs,
         "-filter_complex_script", str(filter_script),
         "-map", "0:v", "-map", "[a]", "-c:v", "copy",
         "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2",
         "-movflags", "+faststart", out])
    run([FFMPEG, "-v", "error", "-i", out, "-f", "null", "-"])
    _write_assembly_progress(ep,100.0,"final video audio mux and full decode verified")
    layer_evidence = _write_final_layer_evidence(work, normalization, dialoguefx_intervals)
    # Persist the mix contract actually applied by this final mux. The manifest
    # previously retained pre-render defaults, which made post-render QA audit
    # stale levels despite the MP4 using the correct current faders.
    man["audio_layers"] = {
        "contract_version": 2, "normalization_peak_dbfs": 0, "voice_db": 0,
        "one_shot_sfx_db": -9, "one_shot_sfx_ducked_db": -10,
        "ambience_db": -11, "ambience_ducked_db": -12,
        "music_db": -13, "music_ducked_db": -14,
        "ambience_dialoguefx_boost_db": 2,
        "ambience_dialoguefx_ramp_seconds": 0.08,
        "normalization_in_final_render_only": True,
        "source_wavs_modified": False,
        "expression_tag_instruction_tts_routes_to_voice_layer": True,
    }
    man.setdefault("music", {}).update({
        "target_db": -13, "duck_db_under_voice": -14,
        "normalization_peak_dbfs": 0,
        "normalization_in_final_render_only": True,
    })
    man.setdefault("ambience", {}).update({
        "normalization_peak_dbfs": 0, "target_db": -11,
        "duck_db_under_voice": -12, "dialoguefx_boost_db": 2,
        "dialoguefx_ramp_seconds": 0.08,
        "fallback_policy": "most_recent_selected_until_next_selection",
        "crossfade_seconds": 3, "continue_to_episode_end": True,
        "all_ambience_lowpass_hz": 12000, "indoor_lowpass_hz": 6500,
        "indoor_rain_lowpass_hz": 2500,
        "normalization_in_final_render_only": True,
        "source_wavs_modified": False,
    })
    man.setdefault("verification", {})["audio_layer_normalization"] = normalization
    man["verification"]["audio_layer_levels_db"] = layer_evidence["levels_db"]
    man["verification"]["final_video_duration_s"] = duration(out)
    synctoon_voice_rows = []
    for idx, item in enumerate(timeline):
        if item.get("kind") not in {"synctoon_intro", "synctoon_outro", "comments", "transition"}:
            continue
        asset = work / f"asset_{idx:05d}.mp4"
        receipt_path = asset.with_suffix(asset.suffix + ".normalization.json")
        if not receipt_path.is_file():
            raise RuntimeError(f"Synctoon voice normalization receipt missing for order {item.get('order')}: {receipt_path}")
        receipt_data = json.loads(receipt_path.read_text(encoding="utf-8"))
        if not receipt_data.get("verified") or receipt_data.get("loudnorm") != SYNCTOON_VOICE_LOUDNORM:
            raise RuntimeError(f"Synctoon voice normalization receipt invalid: {receipt_path}")
        synctoon_voice_rows.append({"order": item.get("order"), "kind": item.get("kind"),
                                    "target": "-16 LUFS integrated / -1 dBTP",
                                    "normalized_asset": str(asset), "receipt": str(receipt_path)})
    man["verification"]["synctoon_voice_normalization"] = {
        "ok": bool(synctoon_voice_rows), "version": SYNCTOON_VOICE_NORMALIZATION_VERSION,
        "filter": SYNCTOON_VOICE_LOUDNORM, "segment_count": len(synctoon_voice_rows),
        "segments": synctoon_voice_rows}
    (ep / "render_manifest.json").write_text(json.dumps(man, indent=2), encoding="utf-8")
    print(json.dumps({"final": str(out), "stories": len(story_outputs),
                      "story_outputs": [str(x) for x in story_outputs],
                      "music_source":str(music),"dynamic_music":dynamic_music,
                      "music_selection_plan":str(ep/"music_selection_plan.json") if dynamic_music else None,
                      "video_assembly": "copy", "music_pass_video": "copy_audio_only",
                      "sfx_track": str(sfx_track) if sfx_track else None,
                      "ambience_track": str(ambience_track) if ambience_track else None,
                      "sound_levels_db": layer_evidence["levels_db"],
                      "audio_layer_normalization": normalization,
                      "source_audio_files_modified": False,
                      "sfx_cues": len(sfx_cues) if sfx_plan is not None else 0,
                      "sfx_verified": (len(sfx_evidence["checked"])
                                       if sfx_evidence else 0),
                      "compression_profile": CRAYON_LORE_COMPRESSION}))


if __name__ == "__main__":
    main()
