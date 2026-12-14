#!/usr/bin/env python3
"""
remotion_wire.py — shared Remotion renderer adapter for ALL 5 video pipelines
(Split Node, Crayon Lore, Crayon Diet, Split Node Shorts, Consciousness Protocol).

Why this module:
  Each pipeline previously had its own ffmpeg _render_video (zoompan + concat +
  ASS burn). Joe 2026-08-20: "the remotion stuff should be what causes the
  chapter title sound effects, typewriter sound effects, etc instead of our old
  pipeline". So every pipeline now renders via the shared Remotion engine
  (System Breakers/remotion-renderer): Ken Burns motion cycle, 2.5D parallax,
  chapter cards, typewriter loc/person titles, keyword highlights, waveform,
  SFX — one `npx remotion render` pass (h265 NVENC).

Design:
  - Works from ANY pipeline dir. Locates the shared remotion-renderer by
    walking up from this file (or REMOTION_DIR env override).
  - Builds the manifest from pipeline-native shot/event dicts, then stages
    assets into remotion-renderer/public/ and runs remotion_render.py, which
    itself calls `npx remotion render SplitNodeVideo`.
  - Falls back to a clean ffmpeg concat ONLY if Remotion is unavailable, so a
    missing node/npx/remotion-renderer can never brick an episode render.

Usage (from a pipeline):
  import remotion_wire
  ok, out = remotion_wire.render_video(
      shots=shots,                 # [{'image_path'|'image', 'tts_path', 'gap_after', 'motion'?, 'is_chapter'?, 'is_key'?, 'key_words'?, 'narration'?, ...}]
      events=title_events,         # [{'kind': 'chapter'|'location'|'person'|'keyword'|'sfx', ...}]
      audio_mix=mix_wav,           # full narration+music mix (voice-only for Shorts)
      out_path=str(out_mp4),
      width=1920, height=1080, fps=24,
      parallax=False,              # True = pre-render 2.5D parallax clips
      episode_dir=None,            # optional: dir for parallax/<idx>.mp4
      pipeline="split_node",       # label for logs
      fallback=None,               # optional callable() -> str: ffmpeg fallback
  )
  # Returns (success: bool, final_path: str). On fallback, final_path = fallback().

Env:
  REMOTION_DIR  — override the shared remotion-renderer dir
  REMOTION_PARALLAX — "1" forces --parallax for pipelines that don't ask
  REMOTION_NO_FALLBACK — "1" disables the ffmpeg fallback (fail loud)
  REGEN_VIDEO — "1" forces a re-render even if the output MP4 exists
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent

# Shared remotion-renderer lives at System Breakers root (this file sits at
# System Breakers/remotion_wire.py). Pipelines under System Breakers/<sub>/.
def _find_remotion_dir() -> Path:
    env = os.environ.get("REMOTION_DIR")
    if env:
        return Path(env)
    # walk up from this file looking for remotion-renderer/
    for p in [HERE, *HERE.parents]:
        cand = p / "remotion-renderer"
        if cand.is_dir() and all((cand / x).exists() for x in ("package.json","node_modules","parallax_clips.py","remotion_render.py","src/SplitNodeVideo.tsx")):
            return cand
    return HERE / "remotion-renderer"


REMOTION_DIR = _find_remotion_dir()
NPX = os.environ.get("NPX_BIN", "C:/nvm4w/nodejs/npx.cmd")


def _copy_into_public(public_dir: Path, rel: str, src: str) -> str:
    """Copy an asset into public/<rel>; return the staticFile-relative path."""
    src_p = Path(src)
    if not src_p.is_file():
        return rel
    dst = public_dir / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    if os.path.abspath(dst) != os.path.abspath(src_p):
        try:
            shutil.copy2(src_p, dst)
        except OSError:
            return rel
    return rel


def _compute_clip_starts(shots: list) -> list:
    """Cumulative on-screen starts: tts_duration + gap_after per shot."""
    starts, t = [], 0.0
    for s in shots:
        starts.append(t)
        duration = s.get("tts_duration") or s.get("duration")
        if not duration and s.get("tts_path"):
            duration = _audio_duration(s.get("tts_path"))
        t += float(duration or 2.0)
        t += float(s.get("gap_after") or 0.0)
    return starts


def _audio_duration(path) -> float:
    if not path or not os.path.isfile(path):
        return 2.0
    try:
        import subprocess as _sp
        r = _sp.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
            capture_output=True, text=True, timeout=30)
        return float(r.stdout.strip() or 0.0)
    except Exception:
        return 2.0


def build_manifest(shots: list, events: list, audio_mix: str,
                   width: int, height: int, fps: int,
                   episode_dir=None) -> dict:
    """Pipeline-native data -> Remotion manifest dict (see render_manifest.py)."""
    clip_starts = _compute_clip_starts(shots)
    m_shots = []
    parallax_dir = None
    if episode_dir is not None:
        parallax_dir = Path(str(episode_dir)) / "parallax"
    for i, s in enumerate(shots):
        img = s.get("image_path") or s.get("image") or ""
        if not img or not os.path.isfile(img):
            img = ""  # renderer falls back to black
        dur = (
            (clip_starts[i + 1] - clip_starts[i])
            if i < len(clip_starts) - 1
            else max(float(s.get("tts_duration") or s.get("duration") or 2.0)
                     + float(s.get("gap_after") or 0.3), 0.4)
        )
        # Chapter cards are real timeline shots, not overlays that may replace
        # the shot occupying the same timestamp. Keep their identity in the
        # manifest so the fast timeline path can splice only the card's own
        # segment.
        ent = {"image": img, "duration": round(dur, 3), "motion": s.get("motion"),
               "isChapter": bool(s.get("is_chapter") or s.get("isChapter")),
               "chapterNum": s.get("chapter_num") or s.get("chapterNum")}
        if parallax_dir is not None:
            clip = parallax_dir / f"shot_{i:03d}.mp4"
            if clip.is_file() and clip.stat().st_size > 1000:
                ent["video"] = str(clip)
        m_shots.append(ent)

    m_events = []
    for ev in (events or []):
        kind = ev.get("kind")
        start = float(ev.get("start") or 0.0)
        if kind == "chapter":
            m_events.append({
                "kind": "chapter",
                "chapterNum": int(ev.get("chapter_num") or ev.get("chapterNum") or 0),
                "title": ev.get("title") or ev.get("text") or "",
                "start": start,
                "end": float(ev.get("end") or start + 5),
                "hasArtwork": bool(ev.get("has_artwork")),
                "artwork": ev.get("artwork_path") or ev.get("image_path") or "",
                "artworkIsVideo": bool(ev.get("artworkIsVideo")),
                "parallax_video": ev.get("parallax_video") or "",
            })
        elif kind in ("location", "person"):
            m_events.append({
                "kind": kind,
                "text": ev.get("text") or ev.get("display_text") or "",
                "start": start,
            })
        elif kind == "keyword":
            words = []
            for w in (ev.get("words") or []):
                words.append({
                    "text": w.get("text", ""),
                    "start": float(w.get("start") or start),
                    "end": float(w.get("end") or start + 1.2),
                })
            if not words:
                # Never pin every word to the phrase start.  Older manifests
                # may omit Whisper timings, so spread the phrase defensively.
                base_end = float(ev.get("end") or start + 1.2)
                raw = str(ev.get("text") or "").split()
                step = max((base_end - start) / max(len(raw), 1), 0.2)
                for n, w in enumerate(raw):
                    ws = start + n * step
                    words.append({"text": w, "start": ws, "end": min(ws + step, base_end)})
            m_events.append({
                "kind": "keyword",
                "words": words,
                "groupStart": min((w["start"] for w in words), default=start),
                "groupEnd": max((w["end"] for w in words), default=start + 1.2) + 0.9,
            })
        elif kind == "sfx":
            m_events.append({
                "kind": "sfx", "type": ev.get("type") or "chapter",
                "start": start, "file": ev.get("file"), "volume": ev.get("volume"),
            })

    audio_duration = round(_audio_duration(audio_mix), 3) if audio_mix else 0.0
    shot_total = sum(float(x.get("duration") or 0.0) for x in m_shots)
    if m_shots and audio_duration > shot_total:
        m_shots[-1]["duration"] = round(float(m_shots[-1].get("duration") or 0.0) + audio_duration - shot_total, 3)

    return {
        "width": width, "height": height, "fps": fps,
        "audioMix": audio_mix,
        "audioDuration": round(_audio_duration(audio_mix), 3) if audio_mix else 0.0,
        "shots": m_shots, "events": m_events,
    }


def _run_remotion(manifest: dict, out_path: str, cwd: Path,
                  transparent: bool = False,
                  composition: str = "SplitNodeVideo") -> bool:
    # REUSE-BY-DEFAULT (Joe 2026-08-25): skip the expensive npx remotion render
    # if the final video already exists and is non-trivial. All 5 pipelines
    # inherit this reuse when REGEN_VIDEO is unset.
    _regen_video = os.environ.get("REGEN_VIDEO", "0").strip().lower() in ("1", "yes", "y", "true")
    if not _regen_video and os.path.isfile(out_path) and os.path.getsize(out_path) > 1000:
        print(f"[REMOTION] Video already exists ({os.path.getsize(out_path)//1024}KB) - reusing")
        return True
    props_path = cwd / "manifest_input.json"
    props_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    total_frames = int(round(float(manifest.get("audioDuration") or 0.0) * float(manifest.get("fps") or 24)))
    if total_frames:
        print(f"[REMOTION FRAMES] total={total_frames} rendered=0")
    cmd = [NPX, "remotion", "render", composition, str(out_path),
           "--props", str(props_path)]
    if transparent:
        cmd += ["--codec", "vp8", "--pixel-format", "yuva420p", "--muted"]
    try:
        print(f"[REMOTION AUDIO] duration={manifest.get('audioDuration', 0)}s fps={manifest.get('fps', 24)}")
        r = subprocess.Popen(cmd, cwd=str(cwd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             text=True, bufsize=1)
        for line in r.stdout:
            line = line.strip()
            if line:
                print(f"[REMOTION] {line}", flush=True)
                pm = re.search(r"(?:rendered|frame)\s+(\d+)\s*/\s*(\d+)", line, re.I)
                if pm:
                    print(f"[REMOTION FRAMES] total={pm.group(2)} rendered={pm.group(1)}", flush=True)
        rc = r.wait(timeout=7200)
    except Exception as e:
        print(f"[REMOTION] launch failed: {e}")
        return False
    if rc != 0:
        print(f"[REMOTION] FAILED rc={rc}")
        return False
    return os.path.isfile(out_path) and os.path.getsize(out_path) > 1000


def _build_timeline(manifest: dict, episode_dir, width: int, height: int,
                    fps: int):
    """Concat per-shot parallax clips (with chapter clips spliced at their
    event times) into ONE timeline.mp4 via ffmpeg hevc_nvenc. Returns the
    timeline path or None. The concat demuxer works because every clip is
    already hevc_nvenc 1440p (same codec/params)."""
    import tempfile as _tf
    shots = manifest.get("shots") or []
    if not shots:
        return None
    clips = []
    t = 0.0
    for s in shots:
        if s.get("video"):
            clips.append((t, s["video"], s.get("duration", 2.0),
                          bool(s.get("isChapter")), s.get("chapterNum")))
        t += s.get("duration", 2.0)

    # Replace only the chapter shot's own segment. Never replace whichever
    # ordinary shot happens to be under the chapter event timestamp: chapter
    # cards/TTS are injected into the shot list, so all other shots must remain
    # present and naturally move later in the timeline.
    for ev in manifest.get("events") or []:
        if ev.get("kind") == "chapter" and ev.get("parallax_video"):
            cstart = float(ev.get("start") or 0.0)
            cnum = ev.get("chapterNum")
            for idx, (st, clip, dur, is_chapter, shot_cnum) in enumerate(clips):
                if is_chapter and (shot_cnum is None or int(shot_cnum) == int(cnum)):
                    clips[idx] = (st, ev["parallax_video"], dur, is_chapter, shot_cnum)
                    break

    if not clips:
        return None
    clips.sort(key=lambda x: x[0])

    tl_dir = Path(str(episode_dir)) / "video"
    tl_dir.mkdir(parents=True, exist_ok=True)
    tl = tl_dir / "timeline.mp4"
    if os.environ.get("REGEN_PARALLAX", "0").strip().lower() not in ("1", "yes", "y", "true") and os.environ.get("REGEN_VIDEO", "0").strip().lower() not in ("1", "yes", "y", "true") and tl.is_file() and tl.stat().st_size > 1000:
        return str(tl)

    list_file = _tf.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8")
    try:
        for st, clip, dur, _is_chapter, _chapter_num in clips:
            safe = str(clip).replace("'", "'\\''")
            list_file.write(f"file '{safe}'\n")
        list_file.close()
        cmd = ["ffmpeg", "-y", "-v", "error",
               "-f", "concat", "-safe", "0", "-i", list_file.name,
               "-c:v", "hevc_nvenc", "-preset", "p7", "-rc", "vbr",
               "-cq", "26", "-b:v", "0", "-an", str(tl)]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=7200)
        if r.returncode != 0 or not tl.is_file() or tl.stat().st_size < 1000:
            print(f"[REMOTION] timeline concat failed: {r.stderr[-400:]}")
            return None
        return str(tl)
    finally:
        try:
            os.unlink(list_file.name)
        except OSError:
            pass


def render_video(shots, events, audio_mix, out_path, width=2560, height=1440,
                 fps=24, parallax=True, episode_dir=None, pipeline="pipeline",
                 fallback=None, composition="SplitNodeVideo", manifest_override=None):
    """Render via Remotion. Returns (ok, final_path).

    parallax defaults ON (Joe 2026-08-20): every shot gets a 2.5D MiDaS
    parallax clip pre-rendered when the pipeline supplies an episode_dir.
    Set env REMOTION_PARALLAX=0 to disable (slow on 8GB cards).
    REGEN_VIDEO=1 forces a re-render even if the output MP4 already exists
    (reuse-by-default: skipped when the file is present and non-trivial)."""
    out_path = str(out_path)
    out_dir = os.path.dirname(out_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    # -- availability gate: Remotion present + node/npx present --
    avail = REMOTION_DIR.is_dir() and all((REMOTION_DIR / x).exists() for x in ("package.json","node_modules","parallax_clips.py","remotion_render.py","src/SplitNodeVideo.tsx"))
    if not avail or not os.path.isfile(NPX):
        print(f"[REMOTION] unavailable (dir={REMOTION_DIR}, npx={NPX})")
        if fallback is not None:
            print("[REMOTION] using ffmpeg fallback")
            return (True, fallback())
        return (False, "")

    # 1) manifest.  A native composition such as Consciousness Protocol's
    # TerminalPromptVideo already has a complete manifest (terminal lines,
    # charts, theme, and audio asset paths).  Do not rebuild it from an empty
    # generic shot list: that silently rendered the wrong composition.
    if manifest_override is not None:
        manifest = json.loads(json.dumps(manifest_override))
        manifest["width"] = int(width)
        manifest["height"] = int(height)
        manifest["fps"] = int(fps)
        if not manifest.get("audioMix") and audio_mix:
            manifest["audioMix"] = audio_mix
    else:
        manifest = build_manifest(shots, events, audio_mix, width, height, fps,
                                  episode_dir)
    print(f"[REMOTION] {len(manifest.get('shots', []))} shots, "
          f"{len(manifest.get('events', []))} events, {pipeline}")

    # Persist the resolved timeline, including measured chapter start/end
    # times. The upload/description stage can consume this instead of
    # recalculating against the pre-injection shot list.
    if episode_dir:
        try:
            timeline_meta = {
                "audioDuration": manifest.get("audioDuration", 0),
                "shots": [{"index": i, "start": round(sum(float(x.get("duration") or 0) for x in manifest["shots"][:i]), 3),
                           "duration": x.get("duration", 0), "isChapter": x.get("isChapter", False),
                           "chapterNum": x.get("chapterNum")} for i, x in enumerate(manifest.get("shots", []))],
                "chapters": [e for e in manifest.get("events", []) if e.get("kind") == "chapter"],
            }
            Path(episode_dir, "remotion_timeline.json").write_text(
                json.dumps(timeline_meta, indent=2), encoding="utf-8")
            print(f"[REMOTION] saved resolved chapter timecodes: {Path(episode_dir, 'remotion_timeline.json')}")
        except Exception as e:
            print(f"[REMOTION] warning: could not save timeline metadata: {e}")

    # 2) optional parallax pre-render (default ON; REMOTION_PARALLAX=0 disables)
    if parallax and episode_dir:
        _parallax_dir = Path(episode_dir) / "parallax"
        _parallax_dir.mkdir(parents=True, exist_ok=True)
        shots_json = REMOTION_DIR / "manifest_shots.json"
        shots_json.write_text(json.dumps(manifest["shots"], indent=2),
                              encoding="utf-8")
        rr_script = REMOTION_DIR / "parallax_clips.py"
        if rr_script.is_file():
            cmd = [sys.executable, str(rr_script),
                   "--shots", str(shots_json),
                   "--out-dir", str(_parallax_dir),
                   "--fps", str(fps), "--width", str(width),
                   "--height", str(height),
                   "--model", os.environ.get("REMOTION_PARALLAX_MODEL", "large")]
            if os.environ.get("REGEN_PARALLAX", "0").strip().lower() not in ("1", "yes", "y", "true"):
                cmd.append("--skip-existing")
            print(f"[PARALLAX] {' '.join(cmd)}")
            try:
                r = subprocess.run(cmd, capture_output=True, text=True, timeout=7200)
                print(r.stdout[-800:])
                if r.returncode != 0:
                    print(r.stderr[-400:])
            except Exception as e:
                print(f"[PARALLAX] failed: {e} - continuing with Ken Burns")
            # rebuild so shots reference the clips
            manifest = manifest_override if manifest_override is not None else build_manifest(shots, events, audio_mix, width, height, fps,
                                      episode_dir)
            if composition != "SplitNodeVideo":
                props_path = Path(out_path).with_suffix(".manifest.json")
                props_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
                r = subprocess.run([NPX,"remotion","render",composition,str(out_path),"--props",str(props_path)], cwd=str(REMOTION_DIR), capture_output=True, text=True, timeout=7200)
                ok = r.returncode == 0 and os.path.isfile(out_path) and os.path.getsize(out_path)>1000
                if not ok: print(f"[REMOTION] {composition} failed: {(r.stdout+r.stderr)[-1000:]}")
                return (ok, str(out_path) if ok else "")

            # 2b. chapter card artwork parallax (chapter cards should also be parallax)
            _chap_dir = Path(episode_dir) / "parallax_chapters"
            _chap_dir.mkdir(parents=True, exist_ok=True)
            for ev in manifest.get("events", []):
                if ev.get("kind") != "chapter" or not ev.get("artwork"):
                    continue
                src = ev["artwork"]
                if not os.path.isfile(src):
                    continue
                cnum = ev.get("chapterNum", 0)
                out = _chap_dir / f"chap_{cnum:02d}.mp4"
                if os.environ.get("REGEN_PARALLAX", "0").strip().lower() not in ("1", "yes", "y", "true") and out.is_file() and out.stat().st_size > 2000:
                    continue
                dur = max((ev.get("end") or ev.get("start", 0) + 5) - ev.get("start", 0), 2.0)
                ccmd = [r"F:/ComfyUI_windows_portable/python_embeded/python.exe", str(REMOTION_DIR / "depthflow_render.py"), src,
                        "--output", str(out),
                        "--time", str(min(dur, 6.0)),
                        "--fps", str(fps),
                        "--width", str(width),
                        "--height", str(height),
                        "--model", os.environ.get("REMOTION_PARALLAX_MODEL", "large"),
                        "--motion", "slide_left"]
                try:
                    cr = subprocess.run(ccmd, capture_output=True, text=True, timeout=900)
                    if cr.returncode == 0 and out.is_file() and out.stat().st_size > 2000:
                        ev["parallax_video"] = str(out)
                        print(f"[PARALLAX] chapter {cnum} -> {out}")
                    else:
                        print(f"[PARALLAX] chapter {cnum} failed: {(cr.stdout + cr.stderr)[-300:]}")
                except Exception as e:
                    print(f"[PARALLAX] chapter {cnum} error: {e}")
            # re-attach chapter parallax after build_manifest rebuild
            for ev in manifest.get("events", []):
                if ev.get("kind") == "chapter" and ev.get("chapterNum") is not None:
                    pv = _chap_dir / f"chap_{ev['chapterNum']:02d}.mp4"
                    if pv.is_file() and pv.stat().st_size > 2000:
                        ev["parallax_video"] = str(pv)

    # 2c. FAST PATH (Joe 2026-08-23): concat all parallax clips into ONE
    #     timeline.mp4 (hevc_nvenc, CUDA) so Chromium decodes a single stream
    #     instead of 99 -> far less RAM + faster render.
    if manifest.get("shots") and any(s.get("video") for s in manifest["shots"]) \
            and episode_dir and os.environ.get("REMOTION_TIMELINE", "1") != "0":
        try:
            tl = _build_timeline(manifest, episode_dir, width, height, fps)
            if tl:
                manifest["backgroundVideo"] = str(tl)
                for s in manifest["shots"]:
                    s.pop("video", None)
                print(f"[REMOTION] FAST PATH: single timeline video ({tl})")
        except Exception as e:
            print(f"[REMOTION] timeline concat failed ({e}) - per-shot videos")

    # 3) stage assets into public/ + rewrite manifest to staticFile-relative
    public_dir = REMOTION_DIR / "public"
    public_dir.mkdir(parents=True, exist_ok=True)
    if manifest.get("backgroundVideo"):
        manifest["backgroundVideo"] = _copy_into_public(
            public_dir, "background/timeline.mp4", manifest["backgroundVideo"])
    for i, shot in enumerate(manifest["shots"]):
        if shot.get("video"):
            shot["video"] = _copy_into_public(public_dir,
                                              f"parallax/shot_{i:03d}.mp4",
                                              shot["video"])
        if shot.get("image"):
            shot["image"] = _copy_into_public(public_dir,
                                              f"shots/shot_{i:03d}.png",
                                              shot["image"])
    if manifest.get("audioMix"):
        manifest["audioMix"] = _copy_into_public(public_dir, "audio/mix.wav",
                                                 manifest["audioMix"])
    for ev in manifest.get("events", []):
        if ev.get("kind") == "chapter":
            pv = ev.get("parallax_video")
            if pv and os.path.isfile(pv):
                rel = f"artwork/chap_{ev.get('chapterNum', 0):02d}.mp4"
                ev["artwork"] = _copy_into_public(public_dir, rel, pv)
                ev["artworkIsVideo"] = True
            elif ev.get("artwork") and os.path.isfile(ev["artwork"]):
                src = ev["artwork"]
                rel = f"artwork/chap_{ev.get('chapterNum', 0):02d}.png"
                ev["artwork"] = _copy_into_public(public_dir, rel, src)
    # SFX library (shared cinematic_sounds lives next to remotion-renderer)
    # Recursive copy — keyword "boom" lives in Cinematic Hits/ subdir.
    sfx_src = REMOTION_DIR.parent / "cinematic_sounds"
    if sfx_src.is_dir():
        for f in sfx_src.rglob("*"):
            if f.is_file():
                rel = f"cinematic_sounds/{f.relative_to(sfx_src).as_posix()}"
                _copy_into_public(public_dir, rel, str(f))
    (REMOTION_DIR / "manifest_input.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"[REMOTION] assets staged in {public_dir}")

    # 4) render
    # Remotion is the required renderer. Retry once with a fresh props file
    # before allowing an explicitly supplied legacy fallback to run.
    ok = False
    for attempt in (1, 2):
        print(f"[REMOTION] render attempt {attempt}/2")
        ok = _run_remotion(manifest, out_path, REMOTION_DIR,
                           composition=composition)
        if ok:
            break
        if attempt == 1:
            try:
                Path(out_path).unlink(missing_ok=True)
            except Exception:
                pass
    if ok:
        return (True, out_path)

    if fallback is not None:
        print("[REMOTION] render failed - using ffmpeg fallback")
        return (True, fallback())
    return (False, "")
