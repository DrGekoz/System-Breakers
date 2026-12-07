"""Sample-accurate quote reverb-tail extraction and narration-overlap mixing.

Dialogue core clips define the speech clock. Their quoted reverb returns are
extracted as separate wet-only tail events and mixed back over that continuous
clock, so tails neither stall the next narrator line nor get chopped at a
paragraph/card boundary. The final tail is allowed to extend the story end.
"""
from __future__ import annotations

import shutil
import subprocess
import wave
from collections import defaultdict
from pathlib import Path
from ffmpeg_tools import FFMPEG

SAMPLE_RATE = 48_000
CHANNELS = 1
TAIL_WINDOW_SECONDS = 30


def wav_info(path: str | Path) -> dict:
    path = Path(path)
    with wave.open(str(path), "rb") as wav:
        info = {"path": str(path.resolve()), "channels": wav.getnchannels(),
                "sample_rate": wav.getframerate(), "sample_width_bytes": wav.getsampwidth(),
                "frames": wav.getnframes(), "duration_seconds": wav.getnframes() / wav.getframerate(),
                "compression": wav.getcomptype()}
    if info["compression"] != "NONE":
        raise RuntimeError(f"Compressed WAV is not supported for timeline mixing: {path}")
    return info


def _require_mix_format(info: dict, path: str | Path) -> None:
    if info["sample_rate"] != SAMPLE_RATE or info["channels"] != CHANNELS:
        raise RuntimeError(f"Dialogue-tail timeline requires mono {SAMPLE_RATE} Hz PCM: {path} "
                           f"has {info['channels']} channel(s) at {info['sample_rate']} Hz")
    if info["sample_width_bytes"] not in (2, 4):
        raise RuntimeError(f"Unsupported PCM sample width in {path}: {info['sample_width_bytes']}")


def _run_filter(input_paths: list[Path], graph: str, output: Path, sample_format="pcm_s16le") -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    cmd = [FFMPEG, "-hide_banner", "-y", "-v", "error"]
    for path in input_paths:
        cmd += ["-i", str(path)]
    cmd += ["-filter_complex", graph, "-map", "[out]", "-ar", str(SAMPLE_RATE),
            "-ac", str(CHANNELS), "-c:a", sample_format, str(output)]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(f"FFmpeg dialogue-tail operation failed: {result.stderr[-3000:]}")


def split_processed_quote(processed_wav: str | Path, dry_source_wav: str | Path,
                          core_output_wav: str | Path, tail_output_wav: str | Path,
                          expected_tail_s: float, tolerance_s: float = 0.03) -> dict:
    """Trim an effected quote to its speech clock and export its trailing return."""
    processed_wav, dry_source_wav = Path(processed_wav), Path(dry_source_wav)
    core_output_wav, tail_output_wav = Path(core_output_wav), Path(tail_output_wav)
    dry_info, fx_info = wav_info(dry_source_wav), wav_info(processed_wav)
    _require_mix_format(dry_info, dry_source_wav)
    _require_mix_format(fx_info, processed_wav)
    core_frames = dry_info["frames"]
    if fx_info["frames"] < core_frames:
        raise RuntimeError(f"Processed dialogue is shorter than its dry source: {fx_info['frames']} < {core_frames}")
    tail_frames = fx_info["frames"] - core_frames
    expected_frames = round(float(expected_tail_s) * SAMPLE_RATE)
    if abs(tail_frames - expected_frames) > round(float(tolerance_s) * SAMPLE_RATE):
        raise RuntimeError(f"Processed dialogue tail length mismatch: got {tail_frames / SAMPLE_RATE:.6f}s, "
                           f"expected {expected_tail_s:.6f}s (tolerance {tolerance_s:.3f}s)")
    core_graph = (f"[0:a]atrim=end_sample={core_frames},asetpts=PTS-STARTPTS,"
                  f"aformat=sample_rates={SAMPLE_RATE}:channel_layouts=mono[out]")
    _run_filter([processed_wav], core_graph, core_output_wav)
    if wav_info(core_output_wav)["frames"] != core_frames:
        raise RuntimeError("Trimmed dialogue core does not preserve the exact dry-source sample count")
    if tail_frames:
        tail_graph = (f"[0:a]atrim=start_sample={core_frames}:end_sample={fx_info['frames']},"
                      f"asetpts=PTS-STARTPTS,aformat=sample_rates={SAMPLE_RATE}:channel_layouts=mono[out]")
        _run_filter([processed_wav], tail_graph, tail_output_wav)
        if wav_info(tail_output_wav)["frames"] != tail_frames:
            raise RuntimeError("Extracted reverb tail does not preserve its exact sample count")
    else:
        tail_output_wav.unlink(missing_ok=True)
    return {"core_frames": core_frames, "tail_frames": tail_frames, "sample_rate": SAMPLE_RATE,
            "core_wav": str(core_output_wav.resolve()),
            "tail_wav": str(tail_output_wav.resolve()) if tail_frames else None,
            "expected_tail_seconds": float(expected_tail_s), "measured_tail_seconds": tail_frames / SAMPLE_RATE,
            "verified": True}


def _mix_window(events: list[dict], base_frame: int, output: Path) -> dict:
    paths = [Path(event["path"]).resolve() for event in events]
    graph_parts, labels = [], []
    for idx, (event, path) in enumerate(zip(events, paths)):
        info = wav_info(path)
        _require_mix_format(info, path)
        if info["frames"] != int(event["tail_frames"]):
            raise RuntimeError(f"Tail asset sample count changed after planning: {path}")
        delay = int(event["offset_frames"]) - base_frame
        if delay < 0:
            raise RuntimeError("Tail event assigned to a window earlier than its start")
        graph_parts.append(f"[{idx}:a]adelay=delays={delay}S:all=1[t{idx}]")
        labels.append(f"[t{idx}]")
    if len(events) == 1:
        graph_parts.append(f"{labels[0]}anull[out]")
    else:
        graph_parts.append("".join(labels) + f"amix=inputs={len(events)}:duration=longest:"
                            "normalize=0:dropout_transition=0[out]")
    _run_filter(paths, ";".join(graph_parts), output, sample_format="pcm_s16le")
    info = wav_info(output)
    _require_mix_format(info, output)
    expected_end = max(int(e["offset_frames"]) - base_frame + int(e["tail_frames"]) for e in events)
    if abs(info["frames"] - expected_end) > 1:
        raise RuntimeError(f"Tail-window bus truncated or padded unexpectedly: {output} "
                           f"got {info['frames']} frames, expected {expected_end}")
    return {"path": str(output.resolve()), "base_frame": base_frame,
            "frames": info["frames"], "events": len(events)}


def mix_tails_over_core(core_audio: str | Path, tail_events: list[dict],
                        output_audio: str | Path, work_dir: str | Path) -> dict:
    """Mix quote tails over the continuous speech clock; preserve the final tail."""
    core_audio, output_audio, work_dir = Path(core_audio), Path(output_audio), Path(work_dir)
    core_info = wav_info(core_audio)
    _require_mix_format(core_info, core_audio)
    work_dir.mkdir(parents=True, exist_ok=True)
    events, grouped = [], defaultdict(list)
    window_frames = TAIL_WINDOW_SECONDS * SAMPLE_RATE
    for raw in tail_events:
        event = dict(raw)
        event["path"] = str(Path(event["path"]).resolve())
        event["offset_frames"], event["tail_frames"] = int(event["offset_frames"]), int(event["tail_frames"])
        if event["offset_frames"] < 0 or event["tail_frames"] <= 0:
            raise ValueError(f"Invalid dialogue reverb-tail event: {event}")
        info = wav_info(event["path"])
        _require_mix_format(info, event["path"])
        if info["frames"] != event["tail_frames"]:
            raise RuntimeError(f"Dialogue reverb tail length changed: {event['path']}")
        base = event["offset_frames"] // window_frames * window_frames
        event["window_base_frame"] = base
        event["overlap_with_core_frames"] = max(0, min(
            event["offset_frames"] + event["tail_frames"], core_info["frames"]) - event["offset_frames"])
        grouped[base].append(event)
        events.append(event)
    buses = []
    for index, base in enumerate(sorted(grouped)):
        buses.append(_mix_window(grouped[base], base, work_dir / f"tail_window_{index:04d}.wav"))
    expected_frames = max([core_info["frames"]] + [e["offset_frames"] + e["tail_frames"] for e in events])
    if not buses:
        output_audio.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(core_audio, output_audio)
        normalization = {"verified": True, "skipped": True, "reason": "no reverb tails"}
    else:
        graph_parts = [f"[0:a]aformat=sample_rates={SAMPLE_RATE}:channel_layouts=mono[core]"]
        labels = ["[core]"]
        for idx, bus in enumerate(buses, 1):
            graph_parts.append(f"[{idx}:a]adelay=delays={int(bus['base_frame'])}S:all=1[bus{idx}]")
            labels.append(f"[bus{idx}]")
        graph_parts.append("".join(labels) + f"amix=inputs={len(labels)}:duration=longest:"
                            "normalize=0:dropout_transition=0,aformat="
                            f"sample_rates={SAMPLE_RATE}:channel_layouts=mono[out]")
        float_mix = work_dir / "story_reverb_mix_float.wav"
        cmd = [FFMPEG, "-hide_banner", "-y", "-v", "error", "-i", str(core_audio)]
        for bus in buses:
            cmd += ["-i", bus["path"]]
        cmd += ["-filter_complex", ";".join(graph_parts), "-map", "[out]", "-ar", str(SAMPLE_RATE),
                "-ac", str(CHANNELS), "-c:a", "pcm_f32le", str(float_mix)]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(f"FFmpeg story reverb-tail mix failed: {result.stderr[-4000:]}")
        import audio_normalization
        normalization = audio_normalization.normalize_peak_0db(float_mix, output_audio)
    final_info = wav_info(output_audio)
    _require_mix_format(final_info, output_audio)
    if abs(final_info["frames"] - expected_frames) > 1:
        raise RuntimeError(f"Story reverb-tail mix truncated/extended on wrong boundary: "
                           f"got {final_info['frames']} frames, expected {expected_frames}")
    manifest = {"schema_version": 1,
        "contract": "sample-aligned reverb tails overlay dry narration; never truncate; final tail runs to completion",
        "sample_rate": SAMPLE_RATE, "core_audio": str(core_audio.resolve()),
        "core_frames": core_info["frames"], "core_duration_seconds": core_info["duration_seconds"],
        "output_audio": str(output_audio.resolve()), "output_frames": final_info["frames"],
        "expected_output_frames": expected_frames, "output_duration_seconds": final_info["duration_seconds"],
        "tail_events": events, "tail_buses": buses,
        "all_tails_preserved": final_info["frames"] >= expected_frames - 1,
        "tail_overlaps_narration": any(e["overlap_with_core_frames"] > 0 for e in events),
        "tails_end_at_or_before_story_end": all(e["offset_frames"] + e["tail_frames"] <= final_info["frames"] + 1 for e in events),
        "normalization": normalization}
    manifest["verified"] = bool(manifest["all_tails_preserved"]
        and manifest["tails_end_at_or_before_story_end"]
        and normalization.get("verified"))
    if not manifest["verified"]:
        raise RuntimeError(f"Story reverb-tail timeline failed verification: {manifest}")
    return manifest


def split_mixed_story_into_paragraphs(mixed_story: str | Path,
                                     paragraph_paths: list[str | Path],
                                     work_dir: str | Path) -> dict:
    """Slice the continuous story mix back into exact paragraph/card intervals."""
    mixed_story, work_dir = Path(mixed_story), Path(work_dir)
    paragraph_paths = [Path(p) for p in paragraph_paths]
    mixed_info = wav_info(mixed_story)
    _require_mix_format(mixed_info, mixed_story)
    core_infos = [wav_info(path) for path in paragraph_paths]
    for path, info in zip(paragraph_paths, core_infos):
        _require_mix_format(info, path)
    core_frames = sum(info["frames"] for info in core_infos)
    if mixed_info["frames"] < core_frames:
        raise RuntimeError("Mixed story is shorter than its continuous speech clock")
    work_dir.mkdir(parents=True, exist_ok=True)
    starts, replacements, cursor = [], [], 0
    for index, (path, info) in enumerate(zip(paragraph_paths, core_infos)):
        start = cursor
        end = mixed_info["frames"] if index == len(paragraph_paths) - 1 else start + info["frames"]
        if end <= start:
            raise RuntimeError(f"Empty dialogue-timeline paragraph slice: {path}")
        temp_path = work_dir / f"paragraph_{index + 1:04d}.wav"
        graph = (f"[0:a]atrim=start_sample={start}:end_sample={end},asetpts=PTS-STARTPTS,"
                 f"aformat=sample_rates={SAMPLE_RATE}:channel_layouts=mono[out]")
        _run_filter([mixed_story], graph, temp_path)
        frames = wav_info(temp_path)["frames"]
        if frames != end - start:
            raise RuntimeError(f"Paragraph slice lost samples: {path} ({frames} != {end - start})")
        starts.append({"paragraph": index + 1, "path": str(path.resolve()),
            "start_frame": start, "end_frame": end, "frames": frames,
            "speech_clock_frames": info["frames"],
            "includes_final_tail": index == len(paragraph_paths) - 1 and end > start + info["frames"]})
        replacements.append((temp_path, path))
        cursor = start + info["frames"]
    for temp_path, original_path in replacements:
        temp_path.replace(original_path)
    paragraph_frames = sum(wav_info(path)["frames"] for path in paragraph_paths)
    result = {"paragraph_slices": starts, "core_frames": core_frames,
        "mixed_story_frames": mixed_info["frames"], "paragraph_audio_frames": paragraph_frames,
        "paragraph_audio_matches_mixed_story": paragraph_frames == mixed_info["frames"],
        "verified": paragraph_frames == mixed_info["frames"]}
    if not result["verified"]:
        raise RuntimeError("Paragraph card audio slices do not reconstruct the mixed story duration")
    return result


def compose_paragraphs_with_tails(paragraph_paths: list[str | Path],
                                  tail_events: list[dict],
                                  work_dir: str | Path) -> dict:
    """Mix all quote tails over consecutive paragraph speech clips.

    Paragraph WAVs are the video-card audio inputs. The function maintains a
    speech-only core copy, mixes wet tails on the continuous story clock, then
    re-slices the result back onto paragraph boundaries. Thus each in-story
    clip keeps its speech duration, tails flow underneath subsequent narration
    across card boundaries, and the final paragraph extends until the final
    tail has finished. Core copies keyed by hashes make this operation safe to
    rerun without accumulating the same tails twice.
    """
    import hashlib
    import json
    import os
    import tempfile

    paths = [Path(path).resolve() for path in paragraph_paths]
    work = Path(work_dir).resolve()
    work.mkdir(parents=True, exist_ok=True)
    manifest_path = work / "dialogue_fx_timeline.json"
    previous = {}
    try:
        old = json.loads(manifest_path.read_text(encoding="utf-8"))
        previous = {str(row["paragraph_path"]): row for row in old.get("paragraphs", [])}
    except (OSError, ValueError, KeyError, TypeError):
        old = {}
    core_dir = work / "speech_core"
    core_dir.mkdir(parents=True, exist_ok=True)
    core_paths, records = [], []
    for index, path in enumerate(paths, 1):
        if not path.is_file():
            raise FileNotFoundError(f"Missing paragraph speech clip: {path}")
        current_hash = hashlib.sha256(path.read_bytes()).hexdigest()
        entry = previous.get(str(path), {})
        cached_core = Path(entry["core_path"]) if entry.get("core_path") else None
        if (entry.get("mixed_sha256") == current_hash and cached_core and cached_core.is_file()
                and hashlib.sha256(cached_core.read_bytes()).hexdigest() == entry.get("core_sha256")):
            core_path = cached_core
        else:
            core_path = core_dir / f"paragraph_{index:04d}.wav"
            temp_core = core_path.with_suffix(".tmp.wav")
            shutil.copy2(path, temp_core)
            os.replace(temp_core, core_path)
        core_hash = hashlib.sha256(core_path.read_bytes()).hexdigest()
        info = wav_info(core_path)
        _require_mix_format(info, core_path)
        core_paths.append(core_path)
        records.append({"paragraph": index, "paragraph_path": str(path),
                        "core_path": str(core_path), "core_sha256": core_hash,
                        "core_frames": info["frames"]})
    if not core_paths:
        raise ValueError("No paragraph WAVs provided for dialogue-tail mix")

    concat_list = work / "speech_core_concat.txt"
    concat_list.write_text("\n".join(
        "file '" + str(path).replace("'", "'\\''") + "'" for path in core_paths),
        encoding="utf-8")
    core_story = work / "speech_core_story.wav"
    run = subprocess.run([FFMPEG, "-hide_banner", "-y", "-v", "error", "-f", "concat",
                          "-safe", "0", "-i", str(concat_list), "-c", "copy", str(core_story)],
                         capture_output=True, text=True)
    if run.returncode:
        raise RuntimeError(f"Could not assemble continuous dialogue speech clock: {run.stderr[-3000:]}")
    core_info = wav_info(core_story)
    _require_mix_format(core_info, core_story)
    expected_core = sum(row["core_frames"] for row in records)
    if core_info["frames"] != expected_core:
        raise RuntimeError(f"Speech core concatenation changed the sample clock: "
                           f"{core_info['frames']} != {expected_core}")

    mixed_story = work / "speech_with_reverb_tails.wav"
    mix_record = mix_tails_over_core(core_story, tail_events, mixed_story, work / "tail_mix")
    slice_record = split_mixed_story_into_paragraphs(mixed_story, paths, work / "paragraph_slices")
    for row, path in zip(records, paths):
        row["mixed_sha256"] = hashlib.sha256(path.read_bytes()).hexdigest()
        row["mixed_frames"] = wav_info(path)["frames"]
    manifest = {"schema_version": 2,
        "contract": "quote reverb tails overlap subsequent dry narration across paragraph clips and play to completion",
        "paragraphs": records, "tail_event_count": len(tail_events),
        "mix": mix_record, "slices": slice_record,
        "verified": bool(mix_record["verified"] and slice_record["verified"]
                          and (not tail_events or mix_record["all_tails_preserved"]))}
    if not manifest["verified"]:
        raise RuntimeError(f"Paragraph dialogue-tail composition failed verification: {manifest}")
    tmp = manifest_path.with_suffix(".tmp.json")
    tmp.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    os.replace(tmp, manifest_path)
    return manifest
