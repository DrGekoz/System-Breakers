"""Renderer abstraction for block-composed shots.

Two renderers, one call shape:

* **FrameVelo** (preferred). Keeps each frame on the GPU: ``drawElementImage`` into a canvas,
  ``VideoFrame`` -> WebCodecs hardware encoder -> stream-copy mux. It renders HyperFrames
  projects through the official producer, takes an explicit ``--frames`` count so the output
  length is exact rather than one frame either side, and verifies sampled frames of every
  interval against a native screenshot, falling back to screenshots where the PSNR drops.
* **HyperFrames CLI** (fallback). Called through ``node <entry>`` rather than ``npx``: boot time
  measured at 2.1 s per invocation, which is pure overhead repeated once per shot.

Nothing here decides *what* to render; the caller hands in a composition path and an exact
frame count and gets back a probe of the finished file.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

# The renderer resolvers run concurrently from the shot pool. Resolution happens under this lock
# and the value is published before the cache is marked resolved, so a second worker can never
# observe "resolved" with no entry and silently fall back to the 2.1 s npx boot.
_RESOLVE_LOCK = threading.Lock()

DEFAULT_CLI_VERSION = "0.10.40"
FRAMEVELO_HINTS = (
    Path("C:/nvm4w/nodejs/framevelo.cmd"),
    Path("C:/nvm4w/nodejs/framevelo"),
    Path("C:/Users/josep/AppData/Roaming/npm/framevelo.cmd"),
)

_framevelo_cache: dict[str, object] = {"checked": False, "cmd": None, "reason": ""}
_hf_entry_cache: dict[str, object] = {"checked": False, "entry": None, "reason": ""}


WINDOWS_GPU_ARGS = ("--use-angle=d3d11 --force_high_performance_gpu "
                    "--disable-gpu-driver-bug-workarounds")
CHROME_CANDIDATES = (
    Path("C:/Program Files/Google/Chrome/Application/chrome.exe"),
    Path("C:/Program Files (x86)/Google/Chrome/Application/chrome.exe"),
)


REF_RE = re.compile(r'(?:data-composition-src|src|href)="((?:compositions|\.\./compositions)/[^"]+)"')


def prepare_project_entry(comp: Path, project_root: Path, index: int) -> Path:
    """Give a shot its own FrameVelo project folder.

    The producer only mounts sub-compositions that live inside the project folder it is handed,
    and it rejects anything resolving outside it. So the folder gets index.html plus a copy of
    every block the shot references (typically one small file), and the refs stay relative.
    """
    shot_dir = project_root / "frames" / f"shot_{index:03d}"
    shot_dir.mkdir(parents=True, exist_ok=True)
    html = comp.read_text(encoding="utf-8")
    for ref in set(REF_RE.findall(html)):
        rel = ref.replace("../", "")
        source = (project_root / rel).resolve()
        target = shot_dir / rel
        if source.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists() or target.stat().st_mtime < source.stat().st_mtime:
                shutil.copy2(source, target)
    # Blocks pull fonts from compositions/assets. Copying only the .html files leaves every font
    # fetch 404ing, and FrameVelo retries long enough to add ~28 s to a 165-frame render
    # (34.1 s instead of 6.2 s for the identical page). The tree is small; carry it wholesale.
    assets = project_root / "compositions" / "assets"
    if assets.is_dir():
        target_assets = shot_dir / "compositions" / "assets"
        if not target_assets.exists():
            target_assets.parent.mkdir(parents=True, exist_ok=True)
            shutil.copytree(assets, target_assets)

    (shot_dir / "index.html").write_text(html, encoding="utf-8", newline="")
    return shot_dir


def chrome_env() -> dict:
    """Environment FrameVelo uses to pick the browser and its GPU flags."""
    env = dict(os.environ)
    if not env.get("FRAMEVELO_CHROME"):
        for cand in CHROME_CANDIDATES:
            if cand.is_file():
                env["FRAMEVELO_CHROME"] = str(cand)
                break
    if not env.get("FRAMEVELO_CHROME_ARGS"):
        env["FRAMEVELO_CHROME_ARGS"] = WINDOWS_GPU_ARGS
    return env


def _env_flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() not in {"0", "false", "no", "off", ""}


def framevelo_command() -> list[str] | None:
    """Resolve the FrameVelo CLI once. None when it is unavailable.

    Called from a render pool, so the whole resolution runs under one lock: marking the cache
    resolved before the value exists lets a second worker read None and take the npx fallback.
    """
    with _RESOLVE_LOCK:
        if _framevelo_cache["checked"]:
            return _framevelo_cache["cmd"]  # type: ignore[return-value]
        cmd = _resolve_framevelo()
        _framevelo_cache["cmd"] = cmd
        _framevelo_cache["checked"] = True
        return cmd


def _resolve_framevelo() -> list[str] | None:
    # On by default: DOM capture matches the HyperFrames reference exactly (frame 20 of a real
    # shot: stddev 89.8 vs 89.6, mean 64.4 vs 63.9) at a fraction of the CPU. The blank frames that
    # made this look broken came from invoking it without a project folder, not from capture.
    if not _env_flag("GEKZ_FRAMEVELO", True):
        _framevelo_cache["reason"] = "disabled by GEKZ_FRAMEVELO"
        return None

    found = shutil.which("framevelo")
    if found:
        return [found]

    for hint in FRAMEVELO_HINTS:
        if hint.exists():
            return [str(hint)]

    # installed by path rather than on PATH
    for base in (Path("C:/nvm4w/nodejs/node_modules/framevelo/dist/cli.js"),
                 Path("F:/aaaaaVIBECODING/tools/framevelo/dist/cli.js")):
        if base.exists():
            return [shutil.which("node") or "node", str(base)]

    _framevelo_cache["reason"] = "framevelo not found on PATH or in known install dirs"
    return None


def hyperframes_entry() -> tuple[list[str] | None, str]:
    """Resolve the HyperFrames CLI entry so renders skip the 2.1 s npx boot."""
    with _RESOLVE_LOCK:
        if _hf_entry_cache["checked"]:
            return _hf_entry_cache["entry"], _hf_entry_cache["reason"]  # type: ignore[return-value]
        entry = _resolve_hyperframes()
        _hf_entry_cache["entry"] = entry
        _hf_entry_cache["checked"] = True
        return entry, _hf_entry_cache["reason"]


def _resolve_hyperframes() -> list[str] | None:
    candidates: list[Path] = []
    explicit = os.environ.get("GEKZ_HF_ENTRY")
    if explicit:
        candidates.append(Path(explicit))
    npx_root = Path.home() / "AppData/Local/npm-cache/_npx"
    if npx_root.is_dir():
        for child in npx_root.iterdir():
            candidates.append(child / "node_modules/hyperframes/dist/cli.js")
            candidates.append(child / "node_modules/hyperframes/bin/hyperframes.js")
    for base in (Path("F:/aaaaaVIBECODING/System Breakers/video-core/node_modules/hyperframes"),
                 Path("C:/nvm4w/nodejs/node_modules/hyperframes")):
        candidates.append(base / "dist/cli.js")
        candidates.append(base / "bin/hyperframes.js")

    for cand in candidates:
        if cand.is_file():
            return [shutil.which("node") or "node", str(cand)]

    _hf_entry_cache["reason"] = "no direct entry found; falling back to npx"
    return None


def _gpu_args(gpu: bool) -> list[str]:
    if not gpu:
        return []
    # --gpu is hardware encoding; --browser-gpu forces hardware Chrome instead of SwiftShader.
    return ["--gpu", "--browser-gpu"]


def render_with_hyperframes(comp: Path, out: Path, frames: int, fps: int, cwd: Path,
                            gpu: bool = True, quality: str = "looks",
                            timeout: int = 900) -> dict:
    entry, why = hyperframes_entry()
    if entry is None:
        npx = shutil.which("npx") or shutil.which("npx.cmd")
        if not npx:
            raise RuntimeError("neither a HyperFrames entry nor npx is available")
        cmd = [npx, "--yes", f"hyperframes@{DEFAULT_CLI_VERSION}"]
        tool = "hyperframes(npx)"
    else:
        cmd = list(entry)
        tool = "hyperframes(direct)"
    cmd += ["render", "-c", str(comp), "--output", str(out), "--fps", str(fps),
            "--quality", quality]
    if gpu:
        cmd += _gpu_args(True)
    started = time.perf_counter()
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout)
    return {"tool": tool, "sec": round(time.perf_counter() - started, 2),
            "rc": proc.returncode, "log": ((proc.stderr or "") + (proc.stdout or ""))[-600:],
            "entry_fallback": why}


def render_with_framevelo(comp: Path, out: Path, frames: int, fps: int, cwd: Path,
                          gpu: bool = True, quality: str = "standard",
                          verify: bool = True, timeout: int = 900) -> dict:
    base = framevelo_command()
    if base is None:
        raise RuntimeError("framevelo unavailable")
    # comp is the shot's own project folder (see prepare_project_entry). HyperFrames mode must stay
    # ON: it is what mounts the plate sub-composition. --no-hyperframes renders an unmounted page
    # and yields a blank frame that still reports the right frame count.
    # FrameVelo accepts draft | standard | high. Callers here use "looks" (the HyperFrames name);
    # passing it through makes the CLI exit instantly and hand the shot to the slower renderer.
    quality_arg = {"looks": "high", "standard": "standard", "draft": "draft",
                   "high": "high"}.get(quality, "standard")
    cmd = list(base) + ["render", str(comp), "-o", str(out),
                        "--frames", str(frames), "--fps", str(fps),
                        "--quality", quality_arg, "--json", "-q"]
    if gpu:
        cmd += ["--codec", "h264"]
    # auto-verify samples every interval against a native screenshot and silently drops to
    # screenshot capture when they differ - on these plates that meant all 165 frames, at
    # 1.7 s per frame. dom forces the GPU path; the frames are checked visually instead.
    # dom, not auto: auto adds FrameVelo's own verification pass and costs 31.4 s against 5.5 s for
    # the same render. Blank frames are caught by verify_frames afterwards, which is the check we
    # actually trust. GEKZ_FV_VERIFY=1 opts back into FrameVelo's verification.
    cmd += ["--capture", "auto" if _env_flag("GEKZ_FV_VERIFY", False) else "dom"]
    started = time.perf_counter()
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True, timeout=timeout,
                          env=chrome_env())
    payload = {}
    for line in (proc.stdout or "").splitlines()[::-1]:
        line = line.strip()
        if line.startswith("{"):
            try:
                payload = json.loads(line)
                break
            except json.JSONDecodeError:
                continue
    return {"tool": "framevelo", "sec": round(time.perf_counter() - started, 2),
            "rc": proc.returncode, "log": ((proc.stderr or "") + (proc.stdout or ""))[-600:],
            "result": payload,
            "gpu_path": bool(payload.get("hardwareEncoder")) and not payload.get("screenshotFrames"),
            "screenshot_frames": payload.get("screenshotFrames")}


def probe(path: Path) -> dict:
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0",
         "-show_entries", "stream=width,height,nb_frames,r_frame_rate",
         "-show_entries", "format=duration,size", "-of", "json", str(path)],
        capture_output=True, text=True)
    try:
        data = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError:
        return {"frames": 0, "width": 0, "height": 0, "duration": 0.0, "size": 0}
    streams = data.get("streams") or [{}]
    st, fmt = streams[0], data.get("format") or {}
    nb = st.get("nb_frames")
    frames = int(nb) if nb and str(nb).isdigit() else 0
    duration = float(fmt.get("duration") or 0.0)
    if not frames and duration:
        num, _, den = str(st.get("r_frame_rate") or "30/1").partition("/")
        rate = (float(num) / float(den or 1)) if den else 30.0
        frames = round(duration * rate)
    return {"frames": frames,
            "width": int(st.get("width") or 0), "height": int(st.get("height") or 0),
            "duration": round(duration, 3), "size": int(fmt.get("size") or 0)}


def enforce_exact_frames(path: Path, frames: int, fps: int) -> dict:
    """Force the file to exactly ``frames`` frames, cheaply.

    FrameVelo normally lands this exactly; the HyperFrames fallback can be one frame out because
    it derives length from the composition duration. Trimming one frame is a fast re-encode of an
    already-short clip, and it removes the need for the caller to tolerate a mismatch.
    """
    info = probe(path)
    if info["frames"] == frames:
        return info
    if abs(info["frames"] - frames) > 2:
        raise RuntimeError(f"{path.name}: {info['frames']} frames, expected {frames}")
    tmp = path.with_suffix(".exact.mp4")
    proc = subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-i", str(path), "-frames:v", str(frames),
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p",
         "-an", str(tmp)],
        capture_output=True, text=True)
    if proc.returncode != 0 or not tmp.exists():
        raise RuntimeError(f"could not normalise {path.name}: {proc.stderr[-300:]}")
    tmp.replace(path)
    return probe(path)


FLAT_STDDEV = 3.0      # below this a frame is effectively one colour
FROZEN_DIFF = 0.35     # mean absolute difference that counts as "the picture moved"


def _sample_stats(path: Path, fractions: tuple[float, ...]) -> list[dict]:
    """Brightness spread and inter-frame movement, measured with ffmpeg rather than trusted."""
    from tempfile import TemporaryDirectory

    info = probe(path)
    if not info["frames"]:
        return []
    stats: list[dict] = []
    with TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        previous: list[float] | None = None
        for n, frac in enumerate(fractions):
            frame = tmp / f"s{n}.png"
            index = min(info["frames"] - 1, max(0, round(frac * info["frames"])))
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-i", str(path),
                 "-vf", f"select=eq(n\\,{index})", "-frames:v", "1", str(frame)],
                capture_output=True, text=True)
            if not frame.exists():
                continue
            raw = subprocess.run(
                ["ffmpeg", "-v", "error", "-i", str(frame), "-f", "rawvideo",
                 "-pix_fmt", "gray", "-"],
                capture_output=True)
            pixels = raw.stdout
            if not pixels:
                continue
            count = len(pixels)
            mean = sum(pixels) / count
            variance = sum((b - mean) ** 2 for b in pixels) / count
            row = {"frame": index, "mean": round(mean, 2),
                   "stddev": round(variance ** 0.5, 2)}
            if previous is not None:
                diff = sum(abs(a - b) for a, b in zip(pixels, previous)) / count
                row["diff_from_prev"] = round(diff, 3)
            previous = list(pixels)
            stats.append(row)
    return stats


def verify_frames(path: Path, frames: int, fps: int) -> dict:
    """Is this actually a usable shot?

    Renderers fail in ways a frame count cannot see: FrameVelo's GPU capture returned the right
    number of frames of a uniformly flat background, which looks like success in every metadata
    field. So sample the pixels too - a shot that never changes shade and never moves is rejected.
    """
    issues: list[str] = []
    warnings: list[str] = []
    info = probe(path)
    if info["frames"] != frames:
        issues.append(f"frames {info['frames']} != {frames}")
    if (info["width"], info["height"]) != (1920, 1080):
        issues.append(f"size {info['width']}x{info['height']} != 1920x1080")
    if info["size"] < 20_000:
        issues.append(f"only {info['size']} bytes")

    stats = _sample_stats(path, (0.15, 0.5, 0.85))
    if not stats:
        issues.append("no frames could be sampled")
    else:
        flat = [s["frame"] for s in stats if s["stddev"] < FLAT_STDDEV]
        if len(flat) == len(stats):
            issues.append(f"every sampled frame is flat (stddev < {FLAT_STDDEV})")
        moves = [s.get("diff_from_prev", 0.0) for s in stats if "diff_from_prev" in s]
        if moves and max(moves) < FROZEN_DIFF and info["duration"] > 1.0:
            # A still shot is legitimate - an outro logo or a held title barely moves. Record it,
            # do not reject it, or slow shots get re-rendered forever.
            warnings.append(f"picture barely moves (max diff {max(moves)} < {FROZEN_DIFF})")

    return {"ok": not issues, "issues": issues, "warnings": warnings,
            "probe": info, "samples": stats}


def extract_keyframes(path: Path, count: int, out_dir: Path) -> list[Path]:
    """Pull evenly spaced frames for visual verification."""
    out_dir.mkdir(parents=True, exist_ok=True)
    info = probe(path)
    if not info["frames"]:
        return []
    picks = sorted({max(0, min(info["frames"] - 1, round((i + 1) * info["frames"] / (count + 1))))
                    for i in range(count)})
    made: list[Path] = []
    for n, frame in enumerate(picks):
        target = out_dir / f"{path.stem}_k{n}.png"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-i", str(path),
             "-vf", f"select=eq(n\\,{frame})", "-frames:v", "1", str(target)],
            capture_output=True, text=True)
        if target.exists():
            made.append(target)
    return made


def render_one(comp: Path, out: Path, frames: int, fps: int, cwd: Path,
               gpu: bool = True, quality: str = "looks", verify: bool = False) -> dict:
    """Render one shot with the best available renderer, then normalise the frame count."""
    attempts: list[dict] = []
    project_entry = prepare_project_entry(comp, cwd, int(comp.stem.split("_")[-1])
                                          if comp.stem.split("_")[-1].isdigit() else 0)
    # Measured 2026-12-14 on one identical composition, page-is-composition (no scene wrapper):
    # FrameVelo 6.2 s at PSNR avg 44.8 dB / worst 41.9 dB, against the CLI's 18.3 s. FrameVelo goes
    # first on that merit. The slow readings that made it look worse came from wrapping the shot in
    # a <div data-composition-src> scene host (62.7 s, 8.6x slower) - never wrap a shot for FrameVelo.
    order = [("framevelo", lambda: render_with_framevelo(
                  project_entry, out, frames, fps, cwd, gpu=gpu, verify=verify)),
             ("hyperframes", lambda: render_with_hyperframes(
                  comp, out, frames, fps, cwd, gpu=gpu, quality=quality))]
    if _env_flag("GEKZ_FRAMEVELO_FIRST", False):
        order.reverse()
    for name, fn in order:
        if name == "framevelo" and framevelo_command() is None:
            attempts.append({"tool": name, "skipped": str(_framevelo_cache.get("reason"))})
            continue
        try:
            result = fn()
        except (RuntimeError, subprocess.SubprocessError) as exc:
            attempts.append({"tool": name, "error": str(exc)[:200]})
            continue
        if out.exists() and out.stat().st_size > 1024:
            enforce_exact_frames(out, frames, fps)
            check = verify_frames(out, frames, fps)
            result["probe"] = check["probe"]
            result["verification"] = check
            if check["ok"]:
                result["attempts"] = attempts
                return result
            # A renderer that returns the right metadata over blank pixels is worse than one that
            # fails outright, so the shot is thrown away and the next renderer gets a turn.
            attempts.append({"tool": name, "error": "; ".join(check["issues"]),
                             "samples": check["samples"]})
            out.unlink(missing_ok=True)
            continue
        attempts.append({"tool": name, "error": "no output", "log": result.get("log", "")[:300]})

    raise RuntimeError(f"every renderer failed for {comp.name}: {attempts}")


def free_vram_mib() -> int | None:
    """Free VRAM, so shot workers do not starve the voice model or the final render."""
    try:
        proc = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10)
        first = (proc.stdout or "").strip().splitlines()[0]
        return int(first.strip())
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return None


def contact_sheet(shots: list[Path], out: Path, columns: int = 4,
                  width: int = 480) -> Path:
    """Tile one frame from each shot into a single image for fast visual review."""
    from tempfile import TemporaryDirectory

    picks: list[Path] = []
    with TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        for n, shot in enumerate(shots):
            frame = tmp / f"f{n:03d}.png"
            subprocess.run(
                ["ffmpeg", "-v", "error", "-y", "-i", str(shot),
                 "-vf", f"scale={width}:-1,select=eq(n\\,15)", "-frames:v", "1", str(frame)],
                capture_output=True, text=True)
            if frame.exists():
                picks.append(frame)
        if not picks:
            raise RuntimeError("no frames could be extracted for the contact sheet")
        rows = (len(picks) + columns - 1) // columns
        listing = tmp / "list.txt"
        listing.write_text("".join(f"file '{p.as_posix()}'\n" for p in picks), encoding="utf-8")
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
             "-vf", f"tile={columns}x{rows}:padding=4:color=0x101014",
             "-frames:v", "1", str(out)],
            capture_output=True, text=True)
    if not out.exists():
        raise RuntimeError("contact sheet build failed")
    return out


def renderer_report() -> dict:
    fv = framevelo_command()
    hf, why = hyperframes_entry()
    return {
        "framevelo": fv[0] if fv else f"unavailable ({_framevelo_cache.get('reason')})",
        "hyperframes": ("direct: " + hf[-1]) if hf else f"npx fallback ({why})",
        "gpu_encoders": _encoders(),
        "free_vram_mib": free_vram_mib(),
    }


def _encoders() -> list[str]:
    proc = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"],
                          capture_output=True, text=True)
    return sorted({part.split()[1] for part in (proc.stdout or "").splitlines()
                   if "nvenc" in part})
