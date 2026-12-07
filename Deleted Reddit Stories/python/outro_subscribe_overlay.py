"""Final-pass YouTube subscribe lower third over an episode OUTRO.

What it does, in order:

1. Locates the outro video (the Remotion-effects output) and the authoritative
   outro WAV.
2. Transcribes the outro WAV with faster-whisper and finds the exact start time of
   the spoken word "subscribe" IN THE OUTRO TIMELINE.
3. Gets the transparent ProRes 4444 overlay from the render cache
   (`remotion-renderer/cache/subscribe/<key>.mov`). The overlay is channel-specific
   but NOT episode-specific - it is 5 s long with the button flip at a fixed
   internal time - so it is rendered once and reused by every episode and every
   pipeline. Cache hit unless the component source or the props change.
4. Composites it onto the outro as the FINAL pass: the overlay is offset so its
   internal flip lands exactly on the spoken word, and a time window keeps it out
   of the rest of the outro. HEVC NVENC per the channel compression profile,
   audio stream copied. Writes `<outro stem>_subscribe.mp4` beside the original.
5. Verifies: probe, frame count, full decode, a pixel proof that the bar IS there
   at the flip, and a second proof that it is GONE after its window.

The original effects file is never modified - the composited file sits beside it
and `master_episode_pipeline.py` prefers it when building the render manifest.

Usage:
    python outro_subscribe_overlay.py --episode episodes/episode_012
    python outro_subscribe_overlay.py --video <outro.mp4> --audio <outro.wav>
    python outro_subscribe_overlay.py --overlay-only --duration 5 --toggle 6.7   # cache the overlay
    python outro_subscribe_overlay.py --no-cache --overlay-only                  # force a rebuild
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from fractions import Fraction
from pathlib import Path

PY = Path(__file__).resolve().parent
ROOT = PY.parent                                    # Deleted Reddit Stories
SYSTEM_BREAKERS = ROOT.parent
REMOTION = SYSTEM_BREAKERS / "remotion-renderer"
CACHE_DIR_DEFAULT = REMOTION / "cache" / "subscribe"
COMPONENT = REMOTION / "src" / "SubscribeLowerThird.tsx"
sys.path.insert(0, str(PY))

import youtube_channel_meta  # noqa: E402

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE

DEFAULT_CHANNEL = "https://www.youtube.com/@SplitNode"
SUFFIX = "_subscribe"

# The overlay is a fixed 5 s unit: slide in 0.7 s, flip a fixed 2.0 s in, hold,
# then slide down and out with a clean tail before the end.
OVERLAY_SECONDS = 5.0
INTERNAL_TOGGLE = 2.0
OVERLAY_FPS = 30.0
# Bar geometry at the 1080p reference, used by the pixel proof and the composite.
BAR_W, BAR_H, BAR_GAP = 700, 124, 90

# Readback thresholds for the pixel proofs.
BAR_MEAN_GAIN = 20.0
ABSENT_MEAN_GAIN = 8.0


def run(cmd, **kw):
    print("[RUN]", " ".join(map(str, cmd)), flush=True)
    return subprocess.run([str(x) for x in cmd], check=True, **kw)


def probe(path: Path) -> dict:
    out = subprocess.check_output([FFPROBE, "-v", "error", "-show_entries",
        "format=duration,size:stream=index,codec_type,codec_name,pix_fmt,width,height,"
        "r_frame_rate,nb_frames,sample_rate,channels,duration",
        "-of", "json", str(path)], text=True)
    return json.loads(out)


def video_stream(info: dict) -> dict:
    return next(s for s in info["streams"] if s["codec_type"] == "video")


def fps_of(stream: dict) -> float:
    return float(Fraction(stream["r_frame_rate"]))


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def component_sha() -> str:
    """Hash of the composition source: any edit invalidates the overlay cache."""
    return sha256(COMPONENT) if COMPONENT.exists() else "missing"


def find_outro(ep: Path) -> Path:
    """The outro effects output, newest-first candidate list."""
    cands = [
        ep / "synctoon" / "outro" / "outro_final_remotion_effects.mp4",
        ep / "synctoon" / "outro" / "outro_ffmpeg_audio_pass.mp4",
        ep / "synctoon" / "outro" / "outro.mp4",
    ]
    cands += sorted(ep.glob("synctoon/**/outro*final_remotion_effects.mp4"))
    for c in cands:
        if c.exists():
            return c
    raise FileNotFoundError(f"no outro video found under {ep/'synctoon'}")


def find_outro_audio(ep: Path) -> Path:
    for c in [ep / "outro_authoritative.wav", ep / "tts" / "outro_authoritative.wav",
              ep / "synctoon" / "outro" / "outro_audio_0db.wav"]:
        if c.exists():
            return c
    raise FileNotFoundError(f"no outro authoritative WAV found under {ep}")


def find_subscribe_time(audio: Path, word: str = "subscribe",
                        model_name: str | None = None) -> dict:
    """faster-whisper word timings -> the moment the narrator says `word`."""
    from faster_whisper import WhisperModel  # imported late: heavy

    model_name = model_name or os.environ.get("SUBSCRIBE_WHISPER_MODEL",
                                             os.environ.get("WHISPER_MODEL", "base.en"))
    device = os.environ.get("SUBSCRIBE_WHISPER_DEVICE", "cpu")
    compute = os.environ.get("SUBSCRIBE_WHISPER_COMPUTE_TYPE", "int8")
    model = WhisperModel(model_name, device=device, compute_type=compute)
    segments, info = model.transcribe(str(audio), word_timestamps=True,
                                      vad_filter=False, language="en")

    words: list[dict] = []
    for seg in segments:
        for w in (seg.words or []):
            words.append({"word": w.word, "start": float(w.start), "end": float(w.end),
                          "prob": float(getattr(w, "probability", 0.0) or 0.0)})

    target = word.strip().lower()
    exact = [w for w in words if w["word"].strip().lower().strip(".,!?;:") == target]
    stem = [w for w in words if w["word"].strip().lower().lstrip("\"'").startswith(target[:8])]
    hit = (exact or stem)
    if not hit:
        raise RuntimeError(
            f"the word {word!r} was not found in {audio.name}; "
            f"transcript: {' '.join(w['word'].strip() for w in words)[:300]}")

    chosen = hit[0]
    idx = words.index(chosen)
    context = [f"{w['word'].strip()}({w['start']:.2f})" for w in words[max(0, idx - 4):idx + 4]]
    return {
        "word": chosen["word"].strip(),
        "start": chosen["start"],
        "end": chosen["end"],
        "matched_exact": chosen in exact,
        "word_count": len(words),
        "context": " ".join(context),
        "whisper_model": model_name,
        "whisper_device": device,
    }


# --------------------------------------------------------------------------- #
# Overlay cache
# --------------------------------------------------------------------------- #

def overlay_key(props: dict) -> str:
    """Stable cache key: composition source + every render-affecting prop."""
    payload = {"component_sha256": component_sha(), "props": props}
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()[:20]


def _overlay_ok(path: Path, frames: int) -> bool:
    if not path.exists() or path.stat().st_size < 10000:
        return False
    try:
        vs = video_stream(probe(path))
    except Exception:
        return False
    return (vs.get("codec_name") == "prores"
            and str(vs.get("pix_fmt", "")).startswith("yuva")   # alpha must survive
            and int(vs.get("nb_frames") or 0) == frames)


def render_overlay(props: dict, out_mov: Path) -> None:
    # Remotion runs with cwd=remotion-renderer, so every path handed to it must be
    # absolute or the output lands inside the renderer project.
    out_mov = Path(out_mov).resolve()
    props_path = (REMOTION / "outro_subscribe_props.json").resolve()
    props_path.write_text(json.dumps(props, indent=2), encoding="utf-8")
    out_mov.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["cmd", "/c", "npx", "remotion", "render", "SubscribeLowerThird", str(out_mov),
           f"--props={props_path}", "--codec=prores", "--prores-profile=4444",
           "--pixel-format=yuva444p10le", "--image-format=png",
           # remotion.config.ts pins hardware acceleration to "required" for the
           # HEVC pipeline; ProRes has no HW encoder, so override it here.
           "--hardware-acceleration=if-possible",
           "--concurrency=2"]
    # Same transient headless-Chrome startup race as the synctoon effects pass
    # ("Visited http://localhost:3000/index.html but got no response"). Caching
    # limits how often this bites, but a single failure still aborts the
    # episode, so retry rather than let a browser hiccup take out the render.
    last = None
    for attempt in range(1, 4):
        print(f"[RETRY] overlay render attempt {attempt}/3", flush=True)
        try:
            run(cmd, cwd=REMOTION)
            last = None
            break
        except subprocess.CalledProcessError as e:
            last = e
            if out_mov.exists() and out_mov.stat().st_size > 10_000:
                print("[RETRY] partial overlay present - render completed", flush=True)
                last = None
                break
            print(f"[RETRY] failed rc={e.returncode}; {20 * attempt}s backoff", flush=True)
            if attempt < 3:
                time.sleep(20 * attempt)
    if last is not None:
        raise last


def get_overlay(props: dict, cache_dir: Path, refresh: bool = False,
                out_path: Path | None = None) -> dict:
    """Reuse the cached transparent overlay, or render it once and cache it.

    Returns {"path", "key", "from_cache", "frames", "metadata"}.
    """
    fps = float(props["fps"])
    frames = max(1, round(float(props["durationSeconds"]) * fps))
    key = overlay_key(props)
    cache_dir = Path(cache_dir)
    cached = cache_dir / f"{key}.mov"
    meta_path = cache_dir / f"{key}.json"

    if not refresh and cached.exists() and _overlay_ok(cached, frames):
        meta = {}
        if meta_path.exists():
            try:
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
            except Exception:
                meta = {}
        print(f"[CACHE] hit {cached.name} ({frames} frames, "
              f"component {component_sha()[:12]})")
        meta.setdefault("created_iso", "cached")
        meta.setdefault("props", props)
        return {"path": cached if out_path is None else _copy_to(cached, out_path),
                "key": key, "from_cache": True, "frames": frames, "metadata": meta}

    target = cached if out_path is None else Path(out_path)
    t0 = time.time()
    render_overlay(props, target)
    vs = video_stream(probe(target))
    if int(vs.get("nb_frames") or 0) != frames:
        raise RuntimeError(f"overlay has {vs.get('nb_frames')} frames, expected {frames}")
    if not str(vs.get("pix_fmt", "")).startswith("yuva"):
        raise RuntimeError(f"overlay lost its alpha channel (pix_fmt={vs.get('pix_fmt')})")
    meta = {"key": key, "component_sha256": component_sha(), "props": props,
            "frames": frames, "pix_fmt": vs.get("pix_fmt"), "codec": vs.get("codec_name"),
            "bytes": target.stat().st_size, "render_seconds": round(time.time() - t0, 1),
            "created": time.time(), "created_iso": time.strftime("%Y-%m-%d %H:%M:%S")}
    if out_path is None:
        meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"[RENDER] transparent overlay {frames} frames "
          f"({time.time() - t0:.0f}s) -> {target}")
    return {"path": target, "key": key, "from_cache": False, "frames": frames,
            "metadata": meta}


def _copy_to(src: Path, dest: Path) -> Path:
    dest = Path(dest).resolve()
    if dest.resolve() != Path(src).resolve():
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
    return dest


# --------------------------------------------------------------------------- #
# Composite + verification
# --------------------------------------------------------------------------- #

def composite(video: Path, overlay: Path, out: Path, offset: float, window: float) -> None:
    """Overlay only inside [offset, window]; the rest of the outro passes through."""
    expr = f"between(t,{offset:.6f},{window:.6f})"
    run([FFMPEG, "-y", "-v", "error",
         "-i", str(video),
         "-itsoffset", f"{offset:.6f}", "-i", str(overlay),
         "-filter_complex",
         f"[0:v][1:v]overlay=0:0:format=auto:eof_action=pass:enable='{expr}'[v]",
         "-map", "[v]", "-map", "0:a?",
         "-c:v", "hevc_nvenc", "-preset", "p7", "-rc", "vbr", "-cq", "28", "-b:v", "0",
         "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart",
         str(out)])


def _bar_region(size: tuple[int, int]) -> tuple[int, int, int, int]:
    w, h = size
    s = h / 1080
    return (round((w - BAR_W * s) / 2) + 8, round(h - (BAR_GAP + BAR_H) * s) + 8,
            round((w + BAR_W * s) / 2) - 8, round(h - BAR_GAP * s) - 8)


def _mean_gain(base: Path, comp: Path, at_seconds: float, tmp: Path, tag: str) -> float:
    from PIL import Image, ImageStat
    for src, name in ((base, f"{tag}_base.png"), (comp, f"{tag}_comp.png")):
        run([FFMPEG, "-y", "-v", "error", "-ss", f"{at_seconds:.3f}", "-i", str(src),
             "-frames:v", "1", str(tmp / name)])
    b = Image.open(tmp / f"{tag}_base.png").convert("RGB")
    c = Image.open(tmp / f"{tag}_comp.png").convert("RGB")
    region = _bar_region(c.size)
    mb = sum(ImageStat.Stat(b.crop(region)).mean) / 3
    mc = sum(ImageStat.Stat(c.crop(region)).mean) / 3
    return mc - mb


def pixel_proof(video: Path, composited: Path, at_seconds: float, ep: Path | None,
                absent_after: float | None = None) -> dict:
    """Prove the lower third really is in the frame at the flip, and gone after."""
    import tempfile

    tmp = Path(tempfile.mkdtemp(prefix="subproof_"))
    gain = _mean_gain(video, composited, at_seconds, tmp, "at")
    absent = None
    if absent_after is not None:
        absent = _mean_gain(video, composited, absent_after, tmp, "after")

    proof = None
    region = None
    if ep is not None:
        from PIL import Image, ImageDraw
        run([FFMPEG, "-y", "-v", "error", "-ss", f"{at_seconds:.3f}", "-i", str(video),
             "-frames:v", "1", str(tmp / "proof_base.png")])
        run([FFMPEG, "-y", "-v", "error", "-ss", f"{at_seconds:.3f}", "-i", str(composited),
             "-frames:v", "1", str(tmp / "proof_comp.png")])
        base = Image.open(tmp / "proof_base.png").convert("RGB")
        comp = Image.open(tmp / "proof_comp.png").convert("RGB")
        region = list(_bar_region(comp.size))
        sheet = Image.new("RGB", (base.width, base.height * 2), (0, 0, 0))
        sheet.paste(base, (0, 0))
        sheet.paste(comp, (0, base.height))
        d = ImageDraw.Draw(sheet)
        d.text((20, 20), f"source  t={at_seconds:.2f}s", fill=(255, 255, 0))
        d.text((20, base.height + 20),
               f"with subscribe lower third  t={at_seconds:.2f}s", fill=(255, 255, 0))
        out = ep / "synctoon" / "outro" / "subscribe_overlay_proof.png"
        sheet.resize((sheet.width // 2, sheet.height // 2)).save(out)
        proof = str(out)

    shutil.rmtree(tmp, ignore_errors=True)
    return {"at_seconds": round(at_seconds, 3),
            "bar_region": region,
            "mean_gain": round(gain, 1),
            "passed": gain >= BAR_MEAN_GAIN,
            "absent_at_seconds": round(absent_after, 3) if absent_after is not None else None,
            "absent_mean_gain": round(absent, 1) if absent is not None else None,
            "absent_passed": (absent is None) or (absent < ABSENT_MEAN_GAIN),
            "proof_image": proof}


def build_props(meta: dict, width: int, height: int, fps: float, duration: float,
                internal_toggle: float, slide_in: float, press_lead: float,
                exit_seconds: float, exit_lead_frames: int) -> dict:
    return {
        "channelName": meta["name"],
        "avatar": meta.get("avatar_public_path", "subscribe/splitnode_avatar.jpg"),
        "font": "subscribe/roboto-latin.woff2",
        "slideInSeconds": slide_in,
        "durationSeconds": duration,
        "toggleSeconds": round(internal_toggle, 4),
        "pressLeadSeconds": press_lead,
        "exitSeconds": exit_seconds,
        "exitLeadFrames": exit_lead_frames,
        "buttonTextBefore": "Subscribe",
        "buttonTextAfter": "Subscribed",
        "fps": float(fps),
        "width": int(width),
        "height": int(height),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", help="episode directory, e.g. episodes/episode_012")
    ap.add_argument("--video", help="explicit outro video (overrides --episode lookup)")
    ap.add_argument("--audio", help="explicit outro WAV for word timings")
    ap.add_argument("--output", help="composited output path")
    ap.add_argument("--channel-url", default=DEFAULT_CHANNEL)
    ap.add_argument("--word", default="subscribe", help="word to sync the button flip to")
    ap.add_argument("--offset", type=float, default=0.0,
                    help="seconds added to the detected word start")
    ap.add_argument("--slide-in", type=float, default=0.7)
    ap.add_argument("--press-lead", type=float, default=0.18)
    ap.add_argument("--exit-seconds", type=float, default=0.75)
    ap.add_argument("--exit-lead-frames", type=int, default=3)
    ap.add_argument("--duration", type=float, default=OVERLAY_SECONDS,
                    help=f"overlay length in seconds (default {OVERLAY_SECONDS})")
    ap.add_argument("--internal-toggle", type=float, default=INTERNAL_TOGGLE,
                    help=f"flip time INSIDE the overlay (default {INTERNAL_TOGGLE}s)")
    ap.add_argument("--fps", type=float, default=OVERLAY_FPS,
                    help=f"overlay frame rate (default {OVERLAY_FPS:g})")
    ap.add_argument("--toggle", type=float,
                    help="explicit flip time in the TARGET VIDEO's timeline "
                         "(skips word detection)")
    ap.add_argument("--cache-dir", default=str(CACHE_DIR_DEFAULT),
                    help="overlay cache directory (default remotion-renderer/cache/subscribe)")
    ap.add_argument("--no-cache", action="store_true",
                    help="re-render and refresh the cached overlay")
    ap.add_argument("--force", action="store_true",
                    help="rebuild the composited output even if it is current")
    ap.add_argument("--keep-overlay", action="store_true",
                    help="also leave a copy of the transparent .mov beside the outro")
    ap.add_argument("--overlay-only", action="store_true",
                    help="render ONLY the transparent ProRes 4444 overlay into the cache "
                         "and stop (no composite)")
    a = ap.parse_args()

    cache_dir = Path(a.cache_dir)
    duration = float(a.duration)
    internal_toggle = float(a.internal_toggle)
    if internal_toggle >= duration:
        ap.error("--internal-toggle must be inside the overlay duration")

    # ---- resolve the target ----
    if a.video:
        video = Path(a.video)
        ep = None
        for p in [video.parent, *video.parents]:
            if p.name.startswith("episode_"):
                ep = p
                break
    elif a.episode:
        ep = Path(a.episode)
        video = find_outro(ep)
    elif a.overlay_only:
        ep, video = None, None
    else:
        ap.error("--episode or --video is required")

    if video is not None:
        audio = Path(a.audio) if a.audio else (find_outro_audio(ep) if ep else None)
        if (audio is None or not audio.exists()) and a.toggle is None:
            raise FileNotFoundError("outro authoritative WAV not found; pass --audio or --toggle")
    else:
        audio = None

    ep = ep.resolve() if ep else None
    video = Path(video).resolve() if video else None
    audio = Path(audio).resolve() if audio else None

    # ---- geometry: follow the target video, or the defaults standalone ----
    if video is not None:
        info = probe(video)
        vs = video_stream(info)
        vfps = fps_of(vs)
        width, height = int(vs["width"]), int(vs["height"])
        vframes = int(vs.get("nb_frames") or 0) or round(float(info["format"]["duration"]) * vfps)
        vduration = vframes / vfps
    else:
        info = vs = None
        vfps, vframes, vduration = float(a.fps), 0, 0.0
        width, height = 2560, 1440

    if abs(vfps - float(a.fps)) > 0.01 and video is not None:
        print(f"[WARN] overlay renders at {a.fps:g}fps but the target video is {vfps:g}fps; "
              "the composite assumes a matching frame grid")

    meta = youtube_channel_meta.get_channel_meta(a.channel_url)
    print(f"[CHANNEL] {meta['name']} {meta['handle']} | {meta['subscriber_text']} "
          f"| overlay {duration:g}s @ {a.fps:g}fps {width}x{height}")

    props = build_props(meta, width, height, float(a.fps), duration, internal_toggle,
                        a.slide_in, a.press_lead, a.exit_seconds, a.exit_lead_frames)

    # ---- overlay-only: just make sure the cache entry exists ----
    if a.overlay_only:
        got = get_overlay(props, cache_dir, refresh=a.no_cache,
                          out_path=Path(a.output) if a.output else None)
        print(f"[OK] {got['path']}")
        print(f"[OK] cache key {got['key']} ({'reused' if got['from_cache'] else 'rendered'})")
        if video is None:
            print(f"[OK] flip at {internal_toggle:.3f}s inside the overlay; "
                  f"offset it so that lands on the spoken word")
        return 0

    out = Path(a.output).resolve() if a.output else video.with_name(video.stem + SUFFIX + video.suffix)
    manifest_path = out.parent / "outro_subscribe_overlay.json"

    # ---- idempotency: skip only when the composite still matches this source
    # AND the same cached overlay (component + props) ----
    src_sha = sha256(video)
    if out.exists() and manifest_path.exists() and not a.force:
        try:
            prev = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            prev = {}
        same_overlay = prev.get("overlay", {}).get("cache_key") == overlay_key(props)
        if (prev.get("source_video_sha256") == src_sha and same_overlay
                and prev.get("verification", {}).get("pixel_proof", {}).get("passed")):
            print(f"[SKIP] {out.name} is current for this outro and this overlay "
                  f"(use --force to rebuild)")
            return 0

    print(f"[OUTRO] {video.name}: {vs['width']}x{vs['height']} @ {vfps:g}fps, "
          f"{vframes} frames ({vduration:.3f}s)")

    # ---- sync: the global moment the word is spoken, and where the overlay sits ----
    if a.toggle is not None:
        words = {"word": a.word, "start": a.toggle, "end": a.toggle,
                 "matched_exact": True, "context": "(explicit --toggle)",
                 "word_count": 0, "whisper_model": None, "whisper_device": None}
        global_toggle = float(a.toggle)
        print(f"[SYNC] explicit toggle {global_toggle:.3f}s")
    else:
        words = find_subscribe_time(audio, a.word)
        global_toggle = words["start"] + a.offset
        print(f"[SYNC] \"{words['word']}\" at {words['start']:.3f}s "
              f"(exact={words['matched_exact']}, model={words['whisper_model']})")
        print(f"[SYNC] context: {words['context']}")

    offset = global_toggle - internal_toggle
    max_offset = vduration - duration
    if offset < 0:
        print(f"[SYNC] clamped overlay offset {offset:.3f}s -> 0s (word too early)")
        offset = 0.0
    if max_offset >= 0 and offset > max_offset:
        print(f"[SYNC] clamped overlay offset {offset:.3f}s -> {max_offset:.3f}s "
              "(overlay would run past the end of the outro)")
        offset = max_offset
    window = offset + duration
    landed = offset + internal_toggle
    print(f"[PLACE] overlay {offset:.3f}s -> {window:.3f}s; flip lands at {landed:.3f}s "
          f"(frame {round(landed * vfps)}; word at {global_toggle:.3f}s)")

    got = get_overlay(props, cache_dir, refresh=a.no_cache)
    overlay = Path(got["path"])
    if a.keep_overlay:
        _copy_to(overlay, out.parent / f"{video.stem}{SUFFIX}_overlay.mov")

    composite(video, overlay, out, offset, window)
    cinfo = probe(out)
    cvs = video_stream(cinfo)
    problems = []
    if int(cvs.get("nb_frames") or 0) != vframes:
        problems.append(f"frame count {cvs.get('nb_frames')} != {vframes}")
    if (cvs["width"], cvs["height"]) != (vs["width"], vs["height"]):
        problems.append("resolution changed")
    if abs(float(cinfo["format"]["duration"]) - float(info["format"]["duration"])) > 0.1:
        problems.append("duration drifted")
    if not any(s["codec_type"] == "audio" for s in cinfo["streams"]):
        problems.append("audio stream missing")
    run([FFMPEG, "-v", "error", "-i", str(out), "-f", "null", "-"])  # full decode
    if problems:
        raise RuntimeError("composite verification failed: " + "; ".join(problems))

    absent_after = window + 0.4 if window + 0.4 < vduration - 0.1 else None
    proof = pixel_proof(video, out, landed + 0.4, ep, absent_after=absent_after)

    manifest = {
        "episode": ep.name if ep else None,
        "source_video": str(video),
        "source_video_sha256": src_sha,
        "outro_audio": str(audio),
        "output_video": str(out),
        "output_sha256": sha256(out),
        "channel": {k: meta.get(k) for k in
                    ("name", "handle", "subscriber_count", "subscriber_text", "video_count",
                     "avatar_url", "avatar_local", "avatar_sha256", "source_url",
                     "fetched_at_iso")},
        "overlay": {"cache_key": got["key"], "path": str(overlay),
                    "from_cache": got["from_cache"], "frames": got["frames"],
                    "duration_seconds": duration, "internal_toggle_seconds": internal_toggle,
                    "component_sha256": component_sha(),
                    "cache_dir": str(cache_dir)},
        "placement": {"offset_seconds": round(offset, 4),
                      "window_start": round(offset, 4), "window_end": round(window, 4),
                      "flip_frame": int(round(landed * vfps)),
                      "flip_lands_at_seconds": round(landed, 4)},
        "sync": {**words, "offset": a.offset, "global_toggle_seconds": round(global_toggle, 4),
                 "press_lead_seconds": a.press_lead},
        "composition": {k: props[k] for k in
                        ("slideInSeconds", "exitSeconds", "exitLeadFrames",
                         "durationSeconds", "pressLeadSeconds", "toggleSeconds")},
        "video": {"width": int(vs["width"]), "height": int(vs["height"]), "fps": vfps,
                  "frames": vframes, "duration": vduration,
                  "codec": cvs["codec_name"], "audio_codec": next(
                      (s["codec_name"] for s in cinfo["streams"] if s["codec_type"] == "audio"),
                      None)},
        "verification": {"probe_passed": True, "frame_count_match": True,
                         "full_decode": True, "pixel_proof": proof},
        "created": time.time(),
        "created_iso": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    if not proof["passed"]:
        raise RuntimeError(f"pixel proof failed: bar brightness gain {proof['mean_gain']} "
                           f"< {BAR_MEAN_GAIN}")
    if not proof["absent_passed"]:
        raise RuntimeError(f"exit proof failed: bar still visible after its window "
                           f"(gain {proof['absent_mean_gain']})")

    print(f"[OK] {out}")
    print(f"[OK] flip at {landed:.3f}s (frame {manifest['placement']['flip_frame']}), "
          f"overlay {offset:.3f}-{window:.3f}s, proof {proof['proof_image']}")
    print(f"[OK] manifest {manifest_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
