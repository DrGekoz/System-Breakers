"""Assemble a timeline into a finished video.

Four passes, each independently re-runnable:

  1. **shot clips**  one short file per shot, at the exact measured duration
  2. **concat**      segments joined without re-encoding (identical encoder params)
  3. **audio**       narration + our music bed (muted where a clip brings its own) + clip
                     audio, built as one WAV against the shot timings
  4. **composite**   motion-graphic overlays burned on, audio muxed, H.265 out

Passes 1 and 3 are cached by file existence, so a crash in pass 4 does not re-render an
episode. Nothing here estimates a duration: every value comes from `Shot.duration_sec`,
which came from ffprobe of the real audio.
"""

from __future__ import annotations

import json
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from . import config
from .timeline import Shot, Timeline

PROGRESS_EVERY = 10


class ComposeError(RuntimeError):
    """Raised when a render cannot be produced correctly."""


@dataclass
class MotionOverlay:
    path: Path
    at_sec: float
    duration_sec: float
    label: str = ""


@dataclass
class RenderResult:
    video: Path
    duration_sec: float
    narration_wav: Path
    segments: int
    warnings: list[str] = field(default_factory=list)
    probe: dict = field(default_factory=dict)


# --------------------------------------------------------------------------- filters


def ken_burns_filter(motion: str, duration: float, fps: int = config.VIDEO_FPS) -> str:
    """Slow, tasteful movement on a still — never a whip or a bounce."""
    frames = max(1, int(round(duration * fps)))
    w, h = config.VIDEO_W, config.VIDEO_H
    # Oversample then crop so the move never shows an edge.
    pre = (
        f"scale={w * 2}:{h * 2}:force_original_aspect_ratio=increase,"
        f"crop={w * 2}:{h * 2},setsar=1"
    )

    if motion.startswith("zoom_out"):
        z = f"'1.10-0.10*on/{frames}'"
        x, y = "'iw/2-(iw/zoom/2)'", "'ih/2-(ih/zoom/2)'"
    elif motion == "pan_left":
        z = "'1.06'"
        x, y = f"'iw/2-(iw/zoom/2)-((iw*0.04)*on/{frames})'", "'ih/2-(ih/zoom/2)'"
    elif motion == "pan_right":
        z = "'1.06'"
        x, y = f"'iw/2-(iw/zoom/2)+((iw*0.04)*on/{frames})'", "'ih/2-(ih/zoom/2)'"
    elif motion == "pan_up":
        z = "'1.06'"
        x, y = "'iw/2-(iw/zoom/2)'", f"'ih/2-(ih/zoom/2)+((ih*0.04)*on/{frames})'"
    elif motion.startswith("zoom_in_slow"):
        z = f"'1.0+0.04*on/{frames}'"
        x, y = "'iw/2-(iw/zoom/2)'", "'ih/2-(ih/zoom/2)'"
    elif motion == "none":
        return (
            f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
            f"setsar=1,fps={fps},format=yuv420p"
        )
    else:  # zoom_in
        z = f"'1.0+0.08*on/{frames}'"
        x, y = "'iw/2-(iw/zoom/2)'", "'ih/2-(ih/zoom/2)'"

    return (
        f"{pre},zoompan=z={z}:x={x}:y={y}:d=1:s={w}x{h}:fps={fps},"
        f"setsar=1,format=yuv420p"
    )


def video_fill_filter(fps: int = config.VIDEO_FPS) -> str:
    w, h = config.VIDEO_W, config.VIDEO_H
    return (
        f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},"
        f"setsar=1,fps={fps},format=yuv420p"
    )


def music_mute_expression(windows: list[tuple[float, float]]) -> list[str]:
    """Chained volume filters that silence our bed inside each clip-music window."""
    filters: list[str] = []
    for start, end in windows:
        filters.append(f"volume=enable='between(t,{start:.3f},{end:.3f})':volume=0")
    return filters


def dim_under_overlay_filter(
    windows: list[tuple[float, float]], strength: float = 0.55
) -> list[str]:
    """Darken the footage beneath a motion graphic while it is on screen.

    The moves are designed to sit on a dark ground. Dropped straight onto a white
    screenshot their pale labels wash out, so every overlay window gets a scrim. Without
    this the graphic is technically composited and practically unreadable.
    """
    filters: list[str] = []
    for start, end in windows:
        filters.append(
            f"drawbox=x=0:y=0:w=iw:h=ih:color=black@{strength:.2f}:t=fill:"
            f"enable='between(t,{start:.3f},{end:.3f})'"
        )
    return filters


# --------------------------------------------------------------------------- composer


class Composer:
    def __init__(self, work_dir: Path, music_path: Path | None = None, fps: int | None = None) -> None:
        self.work = Path(work_dir)
        self.work.mkdir(parents=True, exist_ok=True)
        self.segments_dir = self.work / "segments"
        self.segments_dir.mkdir(parents=True, exist_ok=True)
        self.music_path = Path(music_path) if music_path else None
        self.fps = fps or config.VIDEO_FPS
        self._encoder = self._pick_encoder()

    # -- capability ------------------------------------------------------

    def _pick_encoder(self) -> str:
        probe = subprocess.run(
            ["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=120
        )
        return "hevc_nvenc" if "hevc_nvenc" in (probe.stdout or "") else "libx264"

    @property
    def encoder(self) -> str:
        return self._encoder

    def _video_args(self, quality: str = "final") -> list[str]:
        if self._encoder == "hevc_nvenc":
            args = ["-c:v", "hevc_nvenc", "-preset", "p4", "-rc", "vbr",
                    "-b:v", config.VIDEO_BITRATE, "-pix_fmt", "yuv420p"]
            if quality == "intermediate":
                args += ["-preset", "p3"]
            return args
        return ["-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p"]

    # -- pass 1: segments ------------------------------------------------

    def render_segments(self, timeline: Timeline, progress=None) -> list[Path]:
        paths: list[Path] = []
        total = len(timeline.shots)
        # Cumulative frame boundaries: each segment gets the exact frame count that keeps
        # the running total aligned to the timeline. Using -t per segment lets ffmpeg round
        # every segment up to the next frame, which drifts ~2 frames per shot.
        cumulative = 0.0
        prev_frames = 0
        for position, shot in enumerate(timeline.shots):
            cumulative += shot.duration_sec
            target_frames = max(prev_frames + 1, int(round(cumulative * self.fps)))
            frames = target_frames - prev_frames
            prev_frames = target_frames

            # Positional filename: a duplicate or stale shot.index must never cause one
            # segment to overwrite another.
            out = self.segments_dir / f"seg_{position:04d}.mp4"
            if not out.is_file() or out.stat().st_size < 2000:
                self._render_shot(shot, out, frames)
            paths.append(out)
            if progress and (position % PROGRESS_EVERY == 0 or position == total - 1):
                progress(position + 1, total, shot)

        if len(paths) != total:
            raise ComposeError(f"expected {total} segments, built {len(paths)}")
        return paths

    def _render_shot(self, shot: Shot, out: Path, frames: int | None = None) -> None:
        visual = Path(shot.visual)
        if not visual.is_file():
            raise ComposeError(f"shot {shot.index}: missing visual {visual}")

        is_video = visual.suffix.lower() in {".mp4", ".mov", ".webm", ".mkv", ".m4v"}
        duration = shot.duration_sec
        n_frames = frames or max(1, int(round(duration * self.fps)))
        cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-v", "error"]

        if is_video:
            # Loop the source so a short demo clip can fill a longer beat, and never
            # let it run past the shot's duration.
            cmd += ["-stream_loop", "-1", "-i", str(visual), "-an"]
            vf = video_fill_filter(self.fps)
        else:
            cmd += ["-loop", "1", "-i", str(visual)]
            vf = ken_burns_filter(shot.motion, duration, self.fps)

        cmd += [
            "-frames:v", str(n_frames),
            "-vf", vf,
            "-r", str(self.fps),
            *self._video_args("intermediate"),
            str(out),
        ]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        if r.returncode != 0 or not out.is_file():
            raise ComposeError(
                f"shot {shot.index} failed ({shot.label}): {(r.stderr or '')[-500:]}"
            )

    # -- pass 2: concat --------------------------------------------------

    def concat(self, segments: list[Path], out: Path) -> Path:
        listing = self.work / "segments.txt"
        listing.write_text(
            "\n".join(f"file '{p.as_posix()}'" for p in segments) + "\n", encoding="utf-8"
        )
        cmd = [
            "ffmpeg", "-hide_banner", "-nostdin", "-y", "-v", "error",
            "-f", "concat", "-safe", "0", "-i", str(listing),
            "-c", "copy", str(out),
        ]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
        if r.returncode != 0 or not out.is_file():
            raise ComposeError(f"concat failed: {(r.stderr or '')[-600:]}")
        return out

    # -- pass 3: audio ---------------------------------------------------

    def build_audio(self, timeline: Timeline, out: Path) -> Path:
        """One WAV: narration on its shots, our bed where it belongs, clip audio elsewhere."""
        narration_inputs: list[tuple[Path, float]] = []
        asset_inputs: list[tuple[Path, float, float]] = []  # path, start, gain_db

        for shot in timeline.shots:
            if shot.narration is not None:
                narration_inputs.append((Path(shot.narration.path), shot.start_sec))
            if shot.asset_audio is not None and shot.mix.music == "clip":
                # A clip that brings its own music is ducked to our bed level so the mix
                # stays consistent; a clip with speech is left at full level.
                gain = config.MUSIC_DB if shot.kind != "speech" else -3.0
                asset_inputs.append((Path(shot.asset_audio), shot.start_sec, gain))

        duration = timeline.duration_sec
        if duration <= 0:
            raise ComposeError("timeline has no duration")

        music_windows: list[tuple[float, float]] = [
            (s.start_sec, s.start_sec + s.duration_sec)
            for s in timeline.shots
            if s.mix.music == "clip"
        ]

        cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-v", "error"]
        for path, _ in narration_inputs:
            cmd += ["-i", str(path)]
        for path, _, _ in asset_inputs:
            cmd += ["-i", str(path)]
        has_music = bool(self.music_path and self.music_path.is_file())
        if has_music:
            cmd += ["-stream_loop", "-1", "-i", str(self.music_path)]

        parts: list[str] = []
        mix_labels: list[str] = []

        # narration, delayed onto its shot start
        for idx, (_, start) in enumerate(narration_inputs):
            delay = int(round(start * 1000))
            parts.append(
                f"[{idx}:a]aresample=48000,aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"adelay={delay}|{delay}[n{idx}]"
            )
            mix_labels.append(f"[n{idx}]")

        offset = len(narration_inputs)
        for j, (_, start, gain_db) in enumerate(asset_inputs):
            delay = int(round(start * 1000))
            parts.append(
                f"[{offset + j}:a]aresample=48000,"
                f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"volume={gain_db}dB,adelay={delay}|{delay}[a{j}]"
            )
            mix_labels.append(f"[a{j}]")

        if has_music:
            midx = offset + len(asset_inputs)
            chain = (
                f"[{midx}:a]aresample=48000,"
                f"aformat=sample_fmts=fltp:channel_layouts=stereo,"
                f"volume={config.MUSIC_DB}dB"
            )
            for f in music_mute_expression(music_windows):
                chain += f",{f}"
            chain += ",atrim=0:%d,asetpts=N/SR/TB[m]" % int(duration + 2)
            parts.append(chain)
            mix_labels.append("[m]")

        if not mix_labels:
            parts.append(
                f"anullsrc=r=48000:cl=stereo,atrim=0:{duration:.3f}[m]"
            )
            mix_labels = ["[m]"]

        parts.append(
            "".join(mix_labels)
            + f"amix=inputs={len(mix_labels)}:duration=longest:normalize=0,"
            f"atrim=0:{duration:.3f},loudnorm=I={config.NARRATION_TARGET_LUFS}:TP=-1.5:LRA=11,"
            f"aresample=48000[out]"
        )

        cmd += ["-filter_complex", ";".join(parts), "-map", "[out]",
                "-c:a", "pcm_s16le", "-ar", "48000", str(out)]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
        if r.returncode != 0 or not out.is_file():
            raise ComposeError(f"audio build failed: {(r.stderr or '')[-800:]}")
        return out

    # -- pass 4: composite -----------------------------------------------

    def composite(
        self,
        base_video: Path,
        audio: Path,
        out: Path,
        overlays: list[MotionOverlay] | None = None,
    ) -> Path:
        overlays = [o for o in (overlays or []) if Path(o.path).is_file()]
        cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-y", "-v", "error",
               "-i", str(base_video)]

        filters: list[str] = []
        last = "[0:v]"

        # Scrim under every overlay window so the graphic reads on any footage.
        if overlays:
            windows = [(o.at_sec, o.at_sec + o.duration_sec) for o in overlays]
            for f in dim_under_overlay_filter(windows):
                filters.append(f"{last}{f}[d{len(filters)}]")
                last = f"[d{len(filters) - 1}]"

        for i, ov in enumerate(overlays, 1):
            cmd += ["-i", str(ov.path)]
            filters.append(
                f"{last}[{i}:v]overlay=x=0:y=0:"
                f"enable='between(t,{ov.at_sec:.3f},{ov.at_sec + ov.duration_sec:.3f})':"
                f"eof_action=pass[o{i}]"
            )
            last = f"[o{i}]"

        if filters:
            filters.append(f"{last}format=yuv420p[vout]")
            vmap = "[vout]"
        else:
            vmap = "0:v"

        cmd += ["-i", str(audio)]

        if filters:
            cmd += ["-filter_complex", ";".join(filters)]

        cmd += ["-map", vmap, "-map", f"{len(overlays)+1}:a"]

        cmd += [*self._video_args("final"),
                "-c:a", "aac", "-b:a", config.AUDIO_BITRATE,
                "-ar", "48000", "-shortest",
                "-movflags", "+faststart", str(out)]

        r = subprocess.run(cmd, capture_output=True, text=True, timeout=7200)
        if r.returncode != 0 or not out.is_file():
            raise ComposeError(f"composite failed: {(r.stderr or '')[-900:]}")
        return out

    # -- orchestration ---------------------------------------------------

    def render(
        self,
        timeline: Timeline,
        out: Path,
        overlays: list[MotionOverlay] | None = None,
        progress=None,
    ) -> RenderResult:
        warnings: list[str] = []
        if not self.music_path:
            warnings.append("no music bed supplied - rendering voice and clip audio only")

        self.render_segments(timeline, progress=progress)
        segments = sorted(self.segments_dir.glob("seg_*.mp4"))

        base = self.work / "base_video.mp4"
        self.concat(segments, base)
        audio = self.work / "mix.wav"
        self.build_audio(timeline, audio)
        self.composite(base, audio, Path(out), overlays)

        probe = probe_video(Path(out))
        problems = validate_probe(probe, timeline.duration_sec)
        if problems:
            raise ComposeError("rendered file failed validation: " + "; ".join(problems))

        return RenderResult(
            video=Path(out),
            duration_sec=probe.get("duration_sec", 0.0),
            narration_wav=audio,
            segments=len(segments),
            warnings=warnings,
            probe=probe,
        )


# --------------------------------------------------------------------------- probing


def probe_video(path: Path) -> dict:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-print_format", "json",
         "-show_format", "-show_streams", str(path)],
        capture_output=True, text=True, timeout=300,
    )
    if r.returncode != 0:
        raise ComposeError(f"ffprobe failed on {path}: {(r.stderr or '')[-300:]}")
    data = json.loads(r.stdout or "{}")
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), {})
    audio = next((s for s in streams if s.get("codec_type") == "audio"), {})
    return {
        "duration_sec": float((data.get("format") or {}).get("duration") or 0),
        "size_bytes": int((data.get("format") or {}).get("size") or 0),
        "video_codec": video.get("codec_name"),
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "fps": video.get("r_frame_rate"),
        "pix_fmt": video.get("pix_fmt"),
        "audio_codec": audio.get("codec_name"),
        "has_audio": bool(audio),
    }


def validate_probe(probe: dict, expected_duration: float, tolerance: float = 1.5) -> list[str]:
    problems: list[str] = []
    if not probe.get("has_audio"):
        problems.append("no audio stream")
    if probe.get("width") != config.VIDEO_W or probe.get("height") != config.VIDEO_H:
        problems.append(f"wrong size {probe.get('width')}x{probe.get('height')}")
    if probe.get("video_codec") not in {"hevc", "h264"}:
        problems.append(f"unexpected codec {probe.get('video_codec')}")
    if abs(float(probe.get("duration_sec") or 0) - expected_duration) > tolerance:
        problems.append(
            f"duration {probe.get('duration_sec')}s does not match timeline {expected_duration}s"
        )
    return problems


def clear_segments(work_dir: Path) -> None:
    seg = Path(work_dir) / "segments"
    if seg.is_dir():
        shutil.rmtree(seg, ignore_errors=True)
