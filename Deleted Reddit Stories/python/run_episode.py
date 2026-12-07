"""Run one Deleted Reddit Stories episode from links to published video.

This is the single entry point for a new episode. Every stage is resumable: each
step is skipped when its artefacts already exist and validate, so re-running the
same command after a failure continues instead of restarting.

    # linked-real episode (real Reddit posts)
    python python/run_episode.py --episode episodes/episode_006 \
        --url https://www.reddit.com/r/TalesFromTheCreeps/comments/1wq5uam \
        --url https://www.reddit.com/r/TalesFromTheCreeps/comments/1wrpra7

    # stages: scrape, package, prepare, segments, thumbnail, publish
    python python/run_episode.py --episode episodes/episode_006 --only segments

Use ``--through publish`` to run everything, or ``--through segments`` to stop
after the video is rendered and hand it back for a manual look before upload.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import shutil
import sys
import time
from collections import deque
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    import gpu_lock
except Exception as _gpu_lock_err:      # never let the lock's own import kill a run
    gpu_lock = None
    print(f"[GPU] lock unavailable ({_gpu_lock_err}); running unguarded", flush=True)

# psutil is how the duplicate-runner guard sees other processes. It ships with
# this interpreter, but the guard degrades to lock-file-only without it.
try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
PY = ROOT / "python"
if str(PY) not in sys.path:
    sys.path.insert(0, str(PY))
from drs_llm_config import configure_drs_llm
configure_drs_llm()
import drs_runtime

# The pipelines run on the machine's Python 3.11 install, which carries the
# image/audio/Google dependencies (PIL, svglib, google-api-python-client).
# Launching from whatever interpreter happens to be first on PATH picks up
# unrelated venvs instead.
PYTHON = sys.executable
# This interpreter hosts the PTY wrapper only. The wrapper itself resolves and
# executes the separately installed Hermes CLI, so no Hermes venv is required.
HERMES_PYTHON = Path(os.environ.get("DRS_HERMES_PYTHON") or sys.executable)

STAGES = ["scrape", "package", "prepare", "sound", "segments",
          "sfx-timeline", "thumbnail", "publish", "shorts"]


class StageCommandError(RuntimeError):
    def __init__(self, label: str, command: list[str], returncode: int, output: str):
        self.label = label
        self.command = tuple(command)
        self.returncode = int(returncode)
        self.output = output[-100_000:]
        from drs_self_repair import redact
        diagnostic = next((line.strip() for line in reversed(output.splitlines())
                           if re.match(r"^[A-Za-z_.]*(?:Error|Exception|Expired):", line.strip())), "")
        detail = f"; {redact(diagnostic)[:600]}" if diagnostic else ""
        super().__init__(f"[{label}] failed with exit code {returncode}{detail}: {subprocess.list2cmdline(command)}")


def run(cmd, label: str) -> None:
    command = [str(c) for c in cmd]
    print(f"\n===== [{label}] {' '.join(command)}", flush=True)
    tail = deque(maxlen=1200)
    capture_dir = Path(os.environ.get("DRS_STAGE_LOG_DIR", ROOT / "logs"))
    capture_dir.mkdir(parents=True, exist_ok=True)
    safe_label = re.sub(r"[^A-Za-z0-9_.-]+", "_", label).strip("_") or "stage"
    capture_path = capture_dir / f"stage_{safe_label}_{time.time_ns()}.log"
    try:
        process = subprocess.Popen(
            command, cwd=str(ROOT), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
        )
        assert process.stdout is not None
        with capture_path.open("w", encoding="utf-8", errors="replace") as capture:
            capture.write("COMMAND: " + subprocess.list2cmdline(command) + "\nCWD: " + str(ROOT) + "\n\n")
            for line in process.stdout:
                sys.stdout.write(line)
                sys.stdout.flush()
                tail.append(line)
                capture.write(line)
                capture.flush()
            returncode = process.wait()
            capture.write(f"\nEXIT_CODE: {returncode}\n")
        print(f"[STAGE LOG] {capture_path}", flush=True)
    except OSError as exc:
        raise RuntimeError(f"[{label}] could not start command: {exc}; diagnostics: {capture_path}") from exc
    if returncode:
        raise StageCommandError(label, command, returncode, "".join(tail))


def _ancestor_pids() -> set[int]:
    """Every PID in our own process ancestry, including this process.

    `run_queue.py` invokes `run_episode.py` as a child, so the queue runner is
    always in our ancestry. Without this the guard sees its own parent, reports
    "a queue runner is already live", and refuses - which is what silently
    failed every episode in the 18-33 range with `exit 3` before the fix.
    """
    pids = {os.getpid()}
    if psutil is None:
        return pids
    try:
        cur = psutil.Process(os.getpid())
        for parent in cur.parents():
            pids.add(parent.pid)
    except Exception:
        pass
    return pids


def _live_queue_runner() -> int | None:
    """PID of a live `run_queue.py`, or None.

    Read from the lock file first (cheap, and it is the runner's own record),
    then confirm the PID is alive and really is a run_queue.py. A stale lock
    from a crashed runner must not block a legitimate manual run.

    A runner in our own ancestry is the queue runner that spawned us, not a
    competing one, so it never counts as "another live runner".
    """
    self_chain = _ancestor_pids()
    lock = ROOT / "logs" / "queue.lock"
    if lock.exists():
        try:
            pid = int(json.loads(lock.read_text(encoding="utf-8")).get("pid") or 0)
        except Exception:
            pid = 0
        if pid and pid not in self_chain and _is_queue_runner(pid):
            return pid
    # Lock missing or stale - scan for a runner we did not start.
    for proc in _iter_processes():
        if proc.pid == os.getpid() or proc.pid in self_chain:
            continue
        try:
            parts = list(proc.cmdline() or [])
        except Exception:
            continue
        # Only a real invocation: run_queue.py must be an actual argv entry, and
        # the process must be a python interpreter. Without this, any process
        # that merely MENTIONS run_queue.py (a shell running a test, a grep, this
        # detector's own parent) is a false positive that blocks a legitimate run.
        if not any(str(a).endswith("run_queue.py") for a in parts):
            continue
        if not str(parts[0]).lower().endswith(("python.exe", "python", "pythonw.exe")):
            continue
        return proc.pid
    return None


def _is_queue_runner(pid: int) -> bool:
    if psutil is None:
        return False
    try:
        parts = list(psutil.Process(pid).cmdline() or [])
    except Exception:
        return False
    if not parts or not str(parts[0]).lower().endswith(("python.exe", "python", "pythonw.exe")):
        return False
    return any(str(a).endswith("run_queue.py") for a in parts)


def _iter_processes():
    if psutil is None:
        return []
    try:
        return psutil.process_iter(["pid", "cmdline"])
    except Exception:
        return []


def py(script: str, *args) -> list:
    return [PYTHON, str(PY / script), *[str(a) for a in args]]


def _segments(ep: Path) -> list[str]:
    """Every independent animation segment for this episode, in pipeline order.

    Comment segments whose transcript is empty are omitted: a post with no
    usable comments must not be sent to TTS.
    """
    segs: list[str] = []

    def usable(path: Path) -> bool:
        try:
            return bool(path.read_text(encoding="utf-8").strip())
        except Exception:
            return False

    for stem in ("intro", "outro"):
        transcript = ep / f"{stem}_transcript.txt"
        audio = ep / f"{stem}_authoritative.wav"
        if transcript.exists() and usable(transcript):
            segs.append(f"{stem}={transcript},{audio}")
    # Title cards have saved text and verified WAVs independent of the narrative
    # TTS list. Include them on every resume so segment receipts can be checked
    # and the segment manifest is not silently incomplete.
    try:
        title_count = len((json.loads((ep / "titles.json").read_text(encoding="utf-8")) or {}).get("titles", []))
    except Exception:
        title_count = 0
    for i in range(1, title_count + 1):
        name = f"title_{i:02d}"
        transcript = ep / "title_tts" / f"{name}.txt"
        audio = ep / f"{name}_authoritative.wav"
        if transcript.is_file() and usable(transcript):
            segs.append(f"{name}={transcript},{audio}")
    for t in sorted((ep / "transitions").glob("transition_*_transcript.txt")):
        if not usable(t):
            continue
        name = t.stem.removesuffix("_transcript")
        segs.append(f"{name}={t},{(ep / 'transitions' / (name + '_authoritative.wav'))}")
    for t in sorted(ep.glob("personal_thought*_transcript.txt")):
        if not usable(t):
            continue
        name = t.stem.removesuffix("_transcript")
        segs.append(f"{name}={t},{ep / (name + '_authoritative.wav')}")
    for i in range(1, 41):
        story = ep / f"story_{i:02d}_transcript.txt"
        if not story.exists():
            continue
        segs.append(f"story_{i:02d}={story},{ep / f'story_{i:02d}_authoritative.wav'}")
        comments = ep / f"story_{i:02d}_comments_transcript.txt"
        if comments.exists() and usable(comments):
            segs.append(f"story_{i:02d}_comments={comments},"
                        f"{ep / f'story_{i:02d}_comments_authoritative.wav'}")
    return segs


def _gpu(stage: str, ep: Path | None = None):
    """Reserve the card for `stage`, using whichever consumer that stage needs.

    Returns a context manager, or a null one when the lock could not import so a
    broken lock degrades to today's behaviour instead of failing the episode.
    """
    import contextlib
    if gpu_lock is None:
        return contextlib.nullcontext(None)
    kind = gpu_lock.kind_for(stage)
    if kind is None:
        print(f"[GPU] {stage} needs no card - running unlocked", flush=True)
        return contextlib.nullcontext(None)
    if kind == "mixed":
        # No stage may mix LLM and TTS under a single lock.
        # That ambiguity is a hard error, not a reason to downclassify the stage.
        # Split the LLM and TTS work into separate explicit stages.
        # Never proceed with an ambiguous consumer type.
        raise RuntimeError(f"GPU stage {stage!r} mixes LLM and TTS; split the stage before execution")
    return gpu_lock.hold(kind, note=f"{stage}:{ep.name if ep else ''}")


def stage_scrape(ep: Path, urls: list[str], local: dict | None = None,
                 fandom_urls: list[str] | None = None) -> None:
    """Source ingest only: fetch -> story JSON -> comment cards -> background plan.

    Stops before TTS so this stage can run on CPU/network while the GPU is busy
    with another episode (the "head start" pattern). The sound-design PLAN is
    built here too (idempotent; deterministic fallback if the LLM is unhealthy)
    because the story TTS in `segments` needs it to strip author sound spans.
    """
    if fandom_urls:
        args = ["--episode", str(ep), "--resume", "--scrape-only"]
        for url in fandom_urls:
            args += ["--fandom-url", url]
        run(py("master_episode_pipeline.py", *args), "scrape-fandom")
    elif local:
        import_args = ["--episode", str(ep), "--text-file", local["file"],
                       "--title", local["title"], "--author", local["author"],
                       "--subreddit", local["subreddit"]]
        if local.get("original_drgekoz"):
            import_args.append("--original-drgekoz")
        run(py("import_local_story.py", *import_args), "scrape-import")
        run(py("master_episode_pipeline.py", "--episode", str(ep), "--resume",
               "--scrape-only", "--use-local-sources"), "scrape")
    elif not urls:
        print("[scrape] no --url supplied; assuming sources already exist")
    else:
        args = ["--episode", str(ep), "--resume", "--scrape-only"]
        for url in urls:
            args += ["--reddit-url", url]
        run(py("master_episode_pipeline.py", *args), "scrape")
    try:
        skip = json.loads((ep / "episode_skip.json").read_text(encoding="utf-8"))
    except Exception:
        skip = {}
    if skip.get("status") == "skipped_all_stories_deleted" and not (ep / "youtube_upload_result.json").is_file():
        print(f"[EPISODE SKIP] {ep.name}: suppressing sound planning and later stages", flush=True)
        return
    # Sound-plan generation is owned by the explicit `sound` stage. Do not run
    # Gemma here after scrape: the sound stage must materialize narrative inputs
    # first, then checks/builds the plan exactly once.


def stage_package(ep: Path, extended_outro: bool, force: bool, confession: bool = False) -> None:
    warning=ep/"warning.txt"
    if warning.exists():
        print(f"[PACKAGE] warning.txt is retired metadata; removing {warning.name}", flush=True)
        warning.unlink()
    args = ["--episode", str(ep), "--resume"]
    if extended_outro:
        args.append("--extended-outro")
    if confession:
        args.append("--confession")
    if force:
        args.append("--force")
    run(py("make_episode_packaging.py", *args), "package")
    title_args = ["--episode", str(ep)]
    if force:
        title_args.append("--force")
    run(py("make_episode_title.py", *title_args), "package-title")


def stage_prepare(ep: Path) -> None:
    """Prepare narrative WAVs from the config authored by the package stage.

    This stage is TTS-only; all LLM-authored narrative copy is completed in
    ``package`` before Higgs is scheduled.
    ``--skip-cards`` is mandatory here: the story-card manifest reads the
    per-paragraph WAVs that the TTS batch produces, so it can only run after the
    segments stage has synthesised them. ``master_episode_pipeline.py`` runs it
    automatically once the batch completes.
    """
    run(py("prepare_episode_assets.py", "--episode", str(ep), "--skip-cards"), "prepare")


def stage_sound(ep: Path) -> None:
    """Sound-design planning and source-only SFX resolution; no AudioGen stage.

    Gemma plans cues and voice actions before Higgs TTS. The approved source
    library supplies every effect; no generated SFX are permitted.
    """
    # Materialize intro/outro/transitions/personal-thought text before the style
    # planner. This flag is strictly file preparation and must not invoke Higgs.
    run(py("prepare_narrative_assets.py", "--episode", str(ep), "--text-only"),
        "narrative-transcripts")
    run(py("analyze_real_music.py"), "real-music-analysis")
    run(py("sound_stage.py", "--episode", str(ep)), "sound")
    # Voice-action and sentence-style planning share the already-resident Gemma
    # lane. Higgs is stopped before this stage and is not started until TTS.
    run(py("../tools/tag_voice_actions.py", "--episode", str(ep)),
            "voice-actions")
    # Generate exact per-sentence delivery styles for every transcript while the
    # Gemma process is resident. The stage coordinator starts Higgs afterward.
    run(py("tts_style_stage.py", "--episode", str(ep)), "tts-style-plan")
    # Master rendering currently asks background_planner.ensure_plan() while
    # preparing segments. Build it here, during the Gemma lane, so the later
    # Higgs/render lane never triggers a hidden LLM request.
    import background_planner
    segment_names = [item.split("=", 1)[0] for item in _segments(ep)]
    background_plan = background_planner.ensure_plan(ep, segment_names)
    if background_plan is None and os.environ.get("DRS_BACKGROUND_PLAN", "1").casefold() not in {"0", "false", "off"}:
        raise RuntimeError("background plan was expected but not created during the Gemma stage")


def _prepared_narrative_receipt_misses(ep: Path) -> list[tuple[str, Path, Path]]:
    """Find prepared narrative WAVs that lack current text/profile/style receipts."""
    from narrative_tts_reuse import validate_prepared_narrative_tts
    rows = [("intro", ep/"intro_transcript.txt", ep/"intro_authoritative.wav"),
            ("outro", ep/"outro_transcript.txt", ep/"outro_authoritative.wav")]
    for transcript in sorted((ep/"transitions").glob("transition_*_transcript.txt")):
        stem = transcript.name.removesuffix("_transcript.txt")
        rows.append((stem, transcript, transcript.parent/f"{stem}_authoritative.wav"))
    misses = []
    for name, transcript, audio in rows:
        if not transcript.is_file() or not transcript.read_text(encoding="utf-8").strip():
            continue
        valid, reason = validate_prepared_narrative_tts(ep, name, transcript, audio)
        if not valid:
            misses.append((name, transcript, audio))
            print(f"[NARRATIVE TTS] receipt refresh required for {name}: {reason}", flush=True)
    return misses


def stage_segments(ep: Path) -> None:
    force_all_tts = os.environ.get("DRS_TTS_FORCE_REGEN", "0").casefold() in {"1", "true", "yes", "on"}
    # If source TTS is changing, no downstream artifact may survive as a cache hit.
    if force_all_tts:
        derivatives = [ep/"render_chunks", ep/"music_timeline.m4a",
                       ep/"music_selection_plan.json", ep/"music_selection_receipt.json",
                       ep/"sfx_timeline.wav", ep/"sfx_timeline.json",
                       ep/"critical_checklist.json", ep/"render_manifest.json"]
        for path in derivatives:
            if path.is_dir(): shutil.rmtree(path)
            else: path.unlink(missing_ok=True)
        for path in ep.glob("synctoon"):
            if path.is_dir(): shutil.rmtree(path)
        for path in ep.glob("*comments_timing*"):
            if path.is_file(): path.unlink(missing_ok=True)
            elif path.is_dir(): shutil.rmtree(path)
    # The segment cache may contain legacy intro/outro audio without the exact
    # transcript, style, normalization, and TTS receipts. Refresh those before
    # final assembly; otherwise the publish checklist correctly rejects the CTA.
    if force_all_tts:
        os.environ["DRS_TTS_FORCE_REGEN"] = "1"
    narrative_misses = _prepared_narrative_receipt_misses(ep)
    if force_all_tts or narrative_misses:
        # Validate before loading Higgs; the recovery callback can repair a
        # stale style with Gemma without first allocating the speech model.
        from tts_style_stage import verify_manifest
        if not os.environ.get("DRS_SKIP_STYLE_VERIFY", "").strip().lower() in {"1", "true", "yes", "on"}:
            try:
                verify_manifest(ep)
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise RuntimeError(f"sentence-style manifest failed before narrative TTS: {exc}") from exc
        drs_runtime.switch_for_stage("segments", "tts")
        try:
            force_args = ["--force-tts"] if force_all_tts else []
            run(py("prepare_narrative_assets.py", "--episode", str(ep), *force_args),
                "narrative-tts-receipts")
        finally:
            drs_runtime.switch_for_stage("segments", None)
    args = ["--episode", str(ep), "--force-lipsync" if force_all_tts else "--resume",
            "--titles-json", str(ep / "titles.json"),
            "--prepare-cards", "--assemble"]
    if os.environ.get("DRS_BACKGROUND_PLAN", "1").casefold() not in {"0", "false", "off"} and not (ep / "background_plan.json").is_file():
        raise RuntimeError("background_plan.json is missing; run the Gemma sound/planning stage before Higgs segments")
    # Retire legacy standalone warning assets. Warnings stay in platform
    # metadata, never in the opening timeline or spoken audio.
    stale_warning = [ep/"warning_transcript.txt",ep/"warning.txt",ep/"warning_authoritative.wav",
        ep/"warning_tts_manifest.json",ep/"title_renders"/"warning_final.mp4",
        ep/"title_renders"/"props_warning.json",ep/"title_renders"/"warning.props.sha256"]
    for stale in stale_warning:
        if stale.exists():
            print(f"[PACKAGE] removing retired warning artifact {stale.name}", flush=True)
            stale.unlink()
    for seg in _segments(ep):
        args += ["--segment", seg]
    # Add persisted title-card narration as ordinary source segments so a partial
    # resume can recover its missing audio from title_tts/*.txt and the validated
    # WAVs without re-running packaging or losing them.
    titles_path = ep / "titles.json"
    if titles_path.is_file():
        titles_data = json.loads(titles_path.read_text(encoding="utf-8"))
        for i, _title in enumerate(titles_data.get("titles", []), 1):
            name = f"title_{i:02d}"
            transcript = ep / "title_tts" / f"{name}.txt"
            audio = ep / f"{name}_authoritative.wav"
            if transcript.is_file() and transcript.read_text(encoding="utf-8").strip():
                args += ["--segment", f"{name}={transcript},{audio}"]
    run(py("master_episode_pipeline.py", *args), "segments")


def stage_thumbnail(ep: Path) -> None:
    # The title-derived thumbnail phrase is deterministic; no LLM quote/hook is requested.
    stories = sorted(p for p in ep.glob("story_*_transcript.txt")
                     if "comments" not in p.name)
    if not stories:
        raise SystemExit("[thumbnail] no story transcript found")
    final = stories[-1]
    args = ["--episode", str(ep), "--thumbnail-story", str(final)]
    final_png = ep / "thumbnail_codex.png"
    import thumbnail_codex as thumbnail
    if thumbnail.canonical_thumbnail_ok(ep):
        print("[thumbnail] verified GPT Image 2.5 Sunburst master/JPEG; skipping")
        return
    drs_runtime.switch_for_stage("thumbnail-analysis", "llm")
    # A reviewed phrase is a deliberate editorial decision (the review tool's whole
    # point); regenerating the analysis would silently overwrite it, which is how a
    # title-repeating phrase kept coming back after it had been fixed by hand.
    analysis_path = ep / "thumbnail_prompt_analysis.json"
    approved = False
    if analysis_path.is_file():
        try:
            existing = json.loads(analysis_path.read_text(encoding="utf-8"))
            approved = bool(str(existing.get("phrase") or "").strip()
                            and existing.get("phrase_reviewed"))
        except (OSError, ValueError):
            approved = False
    if approved:
        print("[thumbnail] approved phrase already on disk; keeping it", flush=True)
    else:
        run(py("master_episode_pipeline.py", *args), "thumbnail-analysis")
    # Image generation is a distinct model phase; do not keep Gemma resident.
    drs_runtime.switch_for_stage("thumbnail-image", None)
    thumb_args = ["--episode", str(ep)]
    if final_png.exists():
        thumb_args.append("--force")
    run(py("thumbnail_codex.py", *thumb_args), "thumbnail-codex")
    if not thumbnail.canonical_thumbnail_ok(ep):
        raise RuntimeError("publish blocked: no verified GPT Image 2.5 Sunburst thumbnail PNG/JPEG pair")


def stage_sfx_timeline(ep: Path) -> None:
    """Render standalone SFX WAV and verify only duration/stream metadata."""
    run(py("render_sfx_timeline.py", "--episode", str(ep)), "sfx-timeline")


def _captions_file_ok(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8").strip()
        return bool(text and "-->" in text and len(re.findall(r"(?m)^\d+\s*$", text)) > 0)
    except Exception:
        return False


def _discord_receipt_ok(path: Path) -> bool:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        receipts = data.get("receipts") or []
        return bool(receipts) and all(
            row.get("ok") is True and bool(row.get("message_id"))
            for row in receipts if isinstance(row, dict)
        ) and len(receipts) == sum(isinstance(row, dict) for row in receipts)
    except Exception:
        return False


def _sfx_timeline_gate(ep: Path) -> None:
    """Fail closed unless the standalone SFX timeline artifact and receipt pass."""
    if os.environ.get("DRS_SOUND_DESIGN", "1").casefold() in {"0", "false", "off"}:
        return
    wav = ep / "sfx_timeline.wav"
    receipt = ep / "sfx_timeline.json"
    if not wav.is_file() or wav.stat().st_size < 5000:
        raise RuntimeError(f"SFX timeline gate failed: missing/invalid {wav}")
    if not receipt.is_file():
        raise RuntimeError(f"SFX timeline gate failed: missing {receipt}")
    data = json.loads(receipt.read_text(encoding="utf-8"))
    audio = data.get("audio_stream") or {}
    if (data.get("ok") is not True or data.get("duration_match") is not True
            or data.get("matches_final_video") is not True
            or data.get("audio_analysis_skipped") is not False
            or data.get("cue_presence_verification") != "ffmpeg_volumedetect_per_scheduled_cue"
            or int(data.get("cues_scheduled", 0)) <= 0
            or int(data.get("cues_verified", -1)) != int(data.get("cues_scheduled", 0))
            or data.get("cues_missing") != []
            or data.get("full_file_loudness_analysis_skipped") is not True
            or audio.get("codec_name") != "pcm_s16le"
            or int(audio.get("sample_rate") or 0) != 48000
            or int(audio.get("channels") or 0) != 2):
        raise RuntimeError(f"SFX timeline gate failed: {data}")


def stage_publish(ep: Path) -> None:
    # Publish is fail-closed on comment-section content. CPU/int8 ASR validates
    # every non-empty thread against the actual audio before any remote write.
    comment_receipt = ep / "comments_tts_verification.json"
    has_comment_source = any(p.is_file() and p.read_text(encoding="utf-8").strip()
                            for p in ep.glob("story_*_comments_transcript.txt"))
    if has_comment_source:
        run(py("verify_comments_tts.py", "--episode", str(ep)), "publish-comments-tts-verification")
    elif not comment_receipt.is_file():
        comment_receipt.write_text(json.dumps({"ok": True, "stories": [], "reason": "no non-empty authoritative comment transcripts"}), encoding="utf-8")
    if not comment_receipt.is_file() or json.loads(comment_receipt.read_text(encoding="utf-8")).get("ok") is not True:
        raise RuntimeError("publish blocked: comment-section TTS verification is missing or failed")
    # Recover the standalone timeline if a resumed queue reached publish before
    # that stage wrote its artifact. Keep verification mandatory.
    wav = ep / "sfx_timeline.wav"
    receipt = ep / "sfx_timeline.json"
    if not wav.is_file() or not receipt.is_file():
        run(py("render_sfx_timeline.py", "--episode", str(ep)),
            "publish-sfx-timeline-recovery")
    # Re-probe duration/streams. A plan refresh may leave a stale receipt; on
    # that precise validation error, rebuild from the current approved plan and
    # verify again rather than letting a resumed publish fail repeatedly.
    try:
        run(py("render_sfx_timeline.py", "--episode", str(ep), "--verify-only"),
            "publish-sfx-timeline-metadata")
    except StageCommandError:
        # A stale or invalid receipt must not pass. Rebuild from current plan
        # and require the second verify-only run to succeed.
        run(py("render_sfx_timeline.py", "--episode", str(ep)),
            "publish-sfx-timeline-refresh")
        run(py("render_sfx_timeline.py", "--episode", str(ep), "--verify-only"),
            "publish-sfx-timeline-metadata-retry")
    if os.environ.get("DRS_SOUND_DESIGN", "1").casefold() not in {"0", "false", "off"}:
        _sfx_timeline_gate(ep)
    # Validate Synctoon normalization from the real per-asset receipts if the manifest-level
    # record was lost. Never trust a boolean without checking its referenced artifacts.
    manifest_path = ep / "render_manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    verification = manifest.setdefault("verification", {})
    sync = verification.get("synctoon_voice_normalization") or {}
    if not sync.get("ok"):
        import render_episode_chunked as rec
        rows = []
        work = ep / "render_chunks"
        for idx, item in enumerate(manifest.get("timeline") or []):
            if item.get("kind") not in {"synctoon_intro", "synctoon_outro", "comments", "transition"}:
                continue
            asset = work / f"asset_{idx:05d}.mp4"
            receipt = asset.with_suffix(asset.suffix + ".normalization.json")
            if not asset.is_file() or not receipt.is_file():
                raise RuntimeError(f"publish blocked: Synctoon normalization evidence missing for timeline asset {idx}")
            evidence = json.loads(receipt.read_text(encoding="utf-8"))
            if (not evidence.get("verified")
                    or evidence.get("loudnorm") != rec.SYNCTOON_VOICE_LOUDNORM
                    or Path(evidence.get("output", "")).resolve() != asset.resolve()):
                raise RuntimeError(f"publish blocked: invalid Synctoon normalization receipt {receipt}")
            rows.append({"order": item.get("order"), "kind": item.get("kind"),
                         "target": "-16 LUFS integrated / -1 dBTP",
                         "normalized_asset": str(asset), "receipt": str(receipt)})
        if not rows:
            raise RuntimeError("publish blocked: no Synctoon normalized assets were verified")
        verification["synctoon_voice_normalization"] = {
            "ok": True, "version": rec.SYNCTOON_VOICE_NORMALIZATION_VERSION,
            "filter": rec.SYNCTOON_VOICE_LOUDNORM,
            "segment_count": len(rows), "segments": rows,
            "reconstructed_from_verified_asset_receipts": True}
        manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    # Do not publish a visually complete file with unresolved per-quote
    # location assignments or a failed critical render checklist.
    if os.environ.get("DRS_SOUND_DESIGN", "1").casefold() not in ("0", "false"):
        import sound_design_planner as sdp
        story_ids = sdp._stories_present(ep)
        plan = sdp.load_plan(ep)
        gaps = sdp.dialogue_coverage_fallbacks(plan, story_ids)
        if gaps and not sdp.dialogue_coverage_fallbacks_valid(plan, story_ids):
            raise RuntimeError(
                f"publish blocked: unsafe dialogue quote-location fallbacks remain: {gaps}; "
                "repair the sound plan and rerender before upload")
        if gaps:
            print(f"[publish] accepting {sum(int(g['count']) for g in gaps)} exact-quote "
                  "assignments with the explicit no-location/default-room fallback", flush=True)
        checklist_path = ep / "critical_checklist.json"
        if not checklist_path.is_file():
            raise RuntimeError("publish blocked: critical_checklist.json is missing")
        checklist = json.loads(checklist_path.read_text(encoding="utf-8"))
        failed = checklist.get("failed_gates") or []
        refreshable = {"normal_sfx_minus9", "sfx_track_mixed",
                       "synctoon_voice_normalization", "outro_fade_to_black",
                       "intro_four_keyword_blur_alignment",
                       "intro_keyword_swoosh_boom_four_pairs",
                       "intro_keyword_text_padded_clear_of_center"}
        if failed and set(failed).issubset(refreshable):
            # A resumed publish can inherit the pre-assembly checklist from an
            # earlier failed render. Re-run the canonical assembly verifier
            # against the existing timeline/audio; do not mark gates by hand.
            run(py("master_episode_pipeline.py", "--episode", str(ep),
                   "--resume", "--assemble"), "publish-refresh-final-checklist")
            checklist = json.loads(checklist_path.read_text(encoding="utf-8"))
            failed = checklist.get("failed_gates") or []
        if checklist.get("publishable") is not True or failed:
            raise RuntimeError(f"publish blocked: critical render gates failed: {failed}")

    import thumbnail_codex as thumbnail
    if not thumbnail.canonical_thumbnail_ok(ep):
        print("[publish] thumbnail is missing/stale; retrying GPT Image 2.5 Sunburst", flush=True)
        run(py("thumbnail_codex.py", "--episode", ep, "--force"), "publish-thumbnail-retry")
    if not thumbnail.canonical_thumbnail_ok(ep):
        raise RuntimeError("publish blocked: no verified GPT Image 2.5 Sunburst thumbnail PNG/JPEG pair")
    run(py("description_builder.py", "--episode", str(ep)), "publish-description")
    # HARD RULE (Joe, 2026-12-05): no caption tracks are ever uploaded to
    # YouTube; its auto-captions are used. The SRT is therefore not a publish
    # dependency any more - building it here used to block the upload when the
    # caption pass failed.
    upload_args = ["--episode", str(ep)]
    if os.environ.get("DRS_SKIP_CAPTIONS") == "1":
        raise RuntimeError("publish blocked: DRS_SKIP_CAPTIONS is forbidden for new DRS episodes")
    upload_receipt = ep / "youtube_upload_result.json"
    if upload_receipt.is_file():
        # Resume after a Shorts failure or interrupted announcement without
        # ever creating a second long-form upload.
        try:
            existing = json.loads(upload_receipt.read_text(encoding="utf-8"))
        except Exception as exc:
            raise RuntimeError(f"existing upload receipt is unreadable; refusing duplicate upload: {exc}") from exc
        if (not existing.get("video_id") or existing.get("thumbnail_set") is not True
                or existing.get("privacy") != "public"
                or existing.get("title_verified") is not True):
            raise RuntimeError("existing upload receipt is incomplete; refusing to upload a duplicate")
        if not _discord_receipt_ok(ep / "discord_announcement_result.json"):
            run(py("announce_discord.py", "--episode", str(ep)), "publish-announce-resume")
        if not _discord_receipt_ok(ep / "discord_announcement_result.json"):
            raise RuntimeError("publish blocked: Discord announcement receipt is missing or incomplete")
        print(f"[publish] verified existing upload {existing['video_id']}; no duplicate upload", flush=True)
        return
    run(py("upload_episode_canonical.py", *upload_args), "publish-upload")
    upload_receipt = ep / "youtube_upload_result.json"
    try:
        upload = json.loads(upload_receipt.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError(f"publish blocked: upload receipt missing/unreadable: {exc}") from exc
    if (not upload.get("video_id") or upload.get("thumbnail_set") is not True
            or upload.get("privacy") != "public"
            or upload.get("title_verified") is not True):
        raise RuntimeError(f"publish blocked: YouTube receipt is incomplete: {upload}")
    run(py("announce_discord.py", "--episode", str(ep)), "publish-announce")
    announcement = ep / "discord_announcement_result.json"
    if not _discord_receipt_ok(announcement):
        raise RuntimeError("publish blocked: Discord announcement receipt is missing or incomplete")
    # Publish is not finished until the episode has left the live queue, been
    # logged as published, rebuilt into the story ledger and pushed to the site.
    # This used to be four manual commands run after every upload; skipping them
    # left EP032 in the queue with a stale upload failure on the site.
    number = int(ep.name.rsplit("_", 1)[-1])
    run(py("queue_publish_finalize.py", "--episode", str(number)), "publish-finalize")


def stage_shorts(ep: Path) -> None:
    """Build and publish every eligible story Short after full episode publication."""
    _sfx_timeline_gate(ep)
    if not (ep / "youtube_upload_result.json").is_file() or not _discord_receipt_ok(ep / "discord_announcement_result.json"):
        raise RuntimeError("Shorts blocked: parent upload/Discord receipts incomplete")
    shorts_dir = ROOT / "shorts"
    run([PYTHON, shorts_dir / "shorts_builder.py", "--episode-dir", str(ep)], "shorts-build")
    queue = json.loads((shorts_dir / "queue.json").read_text(encoding="utf-8"))
    cards = [c for c in queue.get("cards", []) if Path(str(c.get("episode_dir") or "")).resolve() == ep.resolve()]
    for card in cards:
        run([PYTHON, shorts_dir / "run_shorts_queue.py", "--card-id", card["card_id"]], f"shorts-{card['card_id']}")
    registry_path = shorts_dir / "uploaded_registry.json"
    registry = json.loads(registry_path.read_text(encoding="utf-8")) if registry_path.is_file() else {"uploaded": []}
    uploaded = {row.get("card_id") for row in registry.get("uploaded", [])}
    missing = [c["card_id"] for c in cards if c["card_id"] not in uploaded]
    receipt = {"episode": ep.name, "status": "failed" if missing else ("no_eligible_stories" if not cards else "complete"),
               "cards": [c["card_id"] for c in cards], "missing_uploads": missing}
    if missing:
        receipt["status"] = "failed"
        (ep / "shorts_completion.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
        raise RuntimeError(f"Shorts stage incomplete; not uploaded: {missing}")
    if str(shorts_dir) not in sys.path:
        sys.path.insert(0, str(shorts_dir))
    # Joe (2026-12-07): the related-video link is not part of the unattended night. It is an
    # interactive browser session, it fails often, and he adds the link by hand when he wants
    # it. Opt in explicitly with DRS_RELATED_VIDEO=1; the nightly cron always skips it.
    if os.environ.get("DRS_RELATED_VIDEO", "0").casefold() in {"", "0", "false", "off", "no"}:
        receipt["related_video_links"] = {"status": "disabled"}
        (ep / "shorts_completion.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
        print("[shorts] related-video step disabled; skipping (DRS_RELATED_VIDEO=1 to run)", flush=True)
        return
    import related_video_bridge
    try:
        related = related_video_bridge.run_for_episode(
            ep, cards, shorts_dir, HERMES_PYTHON,
            lambda command, label: run(command, label),
        )
    except Exception as exc:
        # Joe (2026-12-07): a failed related-video link must never stop the night. The short
        # is already uploaded; only the "related video" pointer is missing, so record the skip
        # and let the nightly chain move on rather than failing the whole episode stage.
        if os.environ.get("DRS_RELATED_VIDEO_STRICT") == "1":
            receipt["status"] = "related_video_links_failed"
            receipt["related_video_links"] = {"status": "failed", "error": str(exc)[:1200]}
            (ep / "shorts_completion.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
            raise
        receipt["status"] = "complete"
        receipt["related_video_links"] = {"status": "skipped", "error": str(exc)[:1200]}
        (ep / "shorts_completion.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
        print(f"[shorts] related-video link skipped (non-fatal): {str(exc)[:300]}", flush=True)
        return
    receipt["related_video_links"] = related
    receipt["status"] = "complete"
    (ep / "shorts_completion.json").write_text(json.dumps(receipt, indent=2), encoding="utf-8")
    print(f"[shorts] complete: {len(cards)} cards; Related video {related['status']} "
          f"({related['verified']}/{related['eligible']} verified)", flush=True)


def _write_episode_kind(ep: Path, confession: bool, fandom: bool = False) -> str:
    """Persist the source-specific kind so playlist and metadata routing stay truthful."""
    kind = "creepypasta_fandom_wiki" if fandom else ("confessions_scraped" if confession else "reddit_stories_submitted")
    marker = ep / "episode_kind.json"
    if marker.exists():
        try:
            existing = str((json.loads(marker.read_text(encoding="utf-8")) or {}).get("kind") or "")
            if existing == "confessions_scraped" and kind != "confessions_scraped":
                return existing
            if existing == "creepypasta_fandom_wiki" and not fandom:
                return existing
        except (OSError, ValueError):
            pass
    try:
        marker.write_text(json.dumps({"kind": kind}, indent=2), encoding="utf-8")
    except OSError:
        pass
    return kind


def _all_stories_deleted(ep: Path) -> dict | None:
    try:
        result = json.loads((ep / "episode_skip.json").read_text(encoding="utf-8"))
        return result if result.get("status") == "skipped_all_stories_deleted" else None
    except Exception:
        return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True)
    ap.add_argument("--url", action="append", default=[])
    ap.add_argument("--fandom-url", action="append", default=[],
                    help="CreepyPasta Fandom Wiki story URL")
    ap.add_argument("--source-file", type=str, default=None,
                    help="local .txt story source for custom episodes (instead of --url)")
    ap.add_argument("--story-title", type=str, default=None)
    ap.add_argument("--story-author", type=str, default=None)
    ap.add_argument("--story-subreddit", type=str, default=None)
    ap.add_argument("--through", default="shorts", choices=STAGES)
    ap.add_argument("--only", action="append", default=[], choices=STAGES)
    ap.add_argument("--extended-outro", action="store_true")
    ap.add_argument("--confession", action="store_true", help="confession episode: use compassionate packaging")
    ap.add_argument("--original-drgekoz", action="store_true",
                    help="treat a local story as an original Split Node work displayed under a synthetic r/nosleep identity")
    ap.add_argument("--force-package", action="store_true")
    ap.add_argument("--skip-shorts", action="store_true",
                    help="do not add the Shorts stage after publishing")
    ap.add_argument("--rebuild-cache-stages", action="store_true",
                    help="explicitly rerun model-backed stages even when Python cache audits pass")
    args = ap.parse_args()
    cache_audit_enabled = (os.environ.get("DRS_PROGRAMMATIC_RESUME_CACHE", "1").casefold()
                           not in {"0", "false", "no", "off"}) and not args.rebuild_cache_stages
    if not cache_audit_enabled:
        os.environ["DRS_PROGRAMMATIC_RESUME_CACHE"] = "0"
    if args.original_drgekoz:
        if args.confession or args.url:
            raise SystemExit("--original-drgekoz cannot be combined with --confession or real Reddit URLs")
        if not args.source_file or not args.story_title:
            raise SystemExit("--original-drgekoz requires --source-file and --story-title")
        if args.story_subreddit and args.story_subreddit.casefold().removeprefix("r/") != "nosleep":
            raise SystemExit("--original-drgekoz uses the synthetic r/nosleep display identity")
        args.story_author = args.story_author or "SplitNodeOriginal"
        args.story_subreddit = "nosleep"
    ep = Path(args.episode).resolve()
    ep.mkdir(parents=True, exist_ok=True)
    skip_receipt = _all_stories_deleted(ep)
    if skip_receipt and not (ep / "youtube_upload_result.json").is_file():
        if args.source_file or args.original_drgekoz:
            (ep / "episode_skip.json").unlink(missing_ok=True)
            print(f"[SCRAPE] episode source changed to local input; clearing Reddit deletion skip for {ep.name}", flush=True)
            skip_receipt = None
        previous_urls = sorted(str(x.get("url") or "") for x in skip_receipt.get("deleted_sources", [])) if skip_receipt else []
        requested_urls = sorted(str(x) for x in args.url)
        if skip_receipt and requested_urls and requested_urls != previous_urls:
            (ep / "episode_skip.json").unlink(missing_ok=True)
            print(f"[SCRAPE] source list changed for {ep.name}; rechecking the new Reddit sources", flush=True)
        elif skip_receipt:
            print(f"[EPISODE SKIP] {ep.name}: all Reddit stories were confirmed deleted; "
                  "downstream stages are suppressed", flush=True)
            return 0
    _write_episode_kind(ep, args.confession, fandom=bool(args.fandom_url))

    wanted = args.only or STAGES[:STAGES.index(args.through) + 1]
    # A publish request always means the full delivery lifecycle: main video,
    # Discord announcement, then eligible Shorts. Prevent legacy --through
    # publish / --only publish invocations from silently omitting Shorts.
    if "publish" in wanted and "shorts" not in wanted and not args.skip_shorts:
        wanted = list(wanted) + ["shorts"]

    # Refuse to start GPU work while a queue runner is live. Higgs is
    # single-concurrency, so a manual run racing the service runner on the SAME
    # episode makes every clip crawl (measured 0.03x realtime, and a
    # --max-time 1800 curl that only looks hung because it is queued behind the
    # shim). The queue lock only guards run_queue.py; a hand-launched
    # run_episode.py never took it, which is exactly how two runners ended up
    # driving episode_016 at once.
    if any(s in wanted for s in ("segments", "prepare", "sound")):
        live = _live_queue_runner()
        if live:
            print(f"[GUARD] a queue runner is already live (pid {live}). "
                  f"Stopping - two runners on one episode collapse TTS throughput.\n"
                  f"         Kill it first, or use run_queue.py for the whole range.",
                  flush=True)
            raise SystemExit(3)

    local = None
    if args.source_file:
        missing = [k for k in ("story_title", "story_author", "story_subreddit") if not getattr(args, k)]
        if missing:
            raise SystemExit(f"--source-file also requires {', '.join('--' + m.replace('_', '-') for m in missing)}")
        source_file = Path(args.source_file).expanduser().resolve()
        if args.original_drgekoz:
            if not source_file.is_file():
                raise SystemExit(f"original story source not found: {source_file}")
            # Preserve the requested plain-text deliverable inside the durable
            # episode folder, even when the caller supplied a scratch path.
            if source_file.parent != ep:
                durable_source = ep / "original_story.txt"
                if durable_source.exists() and durable_source.read_bytes() != source_file.read_bytes():
                    raise SystemExit(f"refusing to replace different original story: {durable_source}")
                if not durable_source.exists():
                    shutil.copy2(source_file, durable_source)
                source_file = durable_source
        local = {"file": str(source_file), "title": args.story_title,
                 "author": args.story_author, "subreddit": args.story_subreddit,
                 "original_drgekoz": bool(args.original_drgekoz)}
    if args.original_drgekoz:
        meta_path = ep / "description_meta.json"
        meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
        previous_mode = str(meta.get("source_mode") or "")
        if previous_mode and previous_mode != "original-drgekoz":
            raise SystemExit(f"episode already belongs to source_mode={previous_mode!r}; refusing to relabel it")
        meta.update({
            "source_mode": "original-drgekoz",
            "story_provenance": "original fiction written for Split Node; no Reddit source post exists",
            "original_story_author": "Split Node",
            "synthetic_display_author": args.story_author,
            "synthetic_display_subreddit": "nosleep",
            "sources": [],
        })
        meta_path.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    # Joe's rule (2026-10-04): ONE GPU process at a time, and every Gemma 4
    # call finishes BEFORE any TTS starts. Reordering the LM stages ahead of the
    # TTS stages is what makes that possible - it is also what unblocks the
    # 8 GB VRAM overshoot (Higgs 4.1 GB + Gemma 5.89 GiB > 8192 MiB).
    # package already wrote narrative_config; prepare is TTS-only.
    # Stage order below locks it as Higgs after all LLM stages.
    lm_first = [s for s in wanted if s in gpu_lock.stages_needing("lm")] if gpu_lock else wanted
    tts_last = [s for s in wanted if s not in lm_first]
    ordered = ["scrape"] if "scrape" in wanted else []
    ordered.extend(s for s in (lm_first + tts_last) if s != "scrape")
    if ordered != wanted:
        print(f"[GPU] stage order: {wanted} -> {ordered} "
              f"(all Gemma 4 work before any TTS)", flush=True)

    if args.fandom_url and args.url:
        raise SystemExit("--fandom-url cannot be mixed with Reddit --url sources")
    handlers = {"scrape": lambda: stage_scrape(ep, args.url, local, args.fandom_url),
                "package": lambda: stage_package(ep, args.extended_outro, args.force_package, args.confession),
                "prepare": lambda: stage_prepare(ep),
                "sound": lambda: stage_sound(ep),
                "segments": lambda: stage_segments(ep),
                "sfx-timeline": lambda: stage_sfx_timeline(ep),
                "thumbnail": lambda: stage_thumbnail(ep),
                "publish": lambda: stage_publish(ep),
                "shorts": lambda: stage_shorts(ep)}
    from drs_self_repair import run_with_recovery

    def _repair_style_record(target):
        from tts_style_stage import verify_manifest
        with _gpu("sound", ep):
            manifest = ep / "tts_style_manifest.json"
            if manifest.is_file():
                backup = ep / "self_repair" / f"style-before-{time.time_ns()}.json"
                backup.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(manifest, backup)
            # Targeted repair is for a complete manifest with one runtime
            # alignment fault. Whole-manifest drift needs a transactional
            # rebuild that reuses all matching rows, not a forced overwrite.
            try:
                verify_manifest(ep)
            except (OSError, ValueError, KeyError, TypeError):
                target = None
            drs_runtime.switch_for_stage("sound", "lm")
            command = py("tts_style_stage.py", "--episode", str(ep), "--transactional")
            if target:
                segment_name, paragraph_index = target
                command.extend(["--repair-segment", segment_name,
                                "--repair-paragraph", str(paragraph_index)])
                print(f"[SELF-REPAIR] replan only {segment_name} paragraph {paragraph_index}", flush=True)
            else:
                print("[SELF-REPAIR] reconcile only stale or missing style and classification rows", flush=True)
            try:
                run(command, "self-repair-style-plan")
                verify_manifest(ep)
            finally:
                drs_runtime.switch_for_stage("style_repair_complete", None)
        return f"verified style repair for target={target!r}"

    def _audit_recovery_inputs(stage_name):
        # Read-only tools choose recoveries from verified dependencies, before
        # the GPU is allocated. No model sees tracebacks, paths, or commands.
        if stage_name not in {"prepare", "segments"}:
            return
        from tts_style_stage import verify_manifest
        try:
            verify_manifest(ep)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise RuntimeError(f"sentence-style manifest failed before {stage_name}: {exc}") from exc
        if stage_name == "segments":
            import background_planner as planner
            from drs_episode_kind import is_original_drgekoz_episode
            if planner.enabled() and not is_original_drgekoz_episode(ep):
                try:
                    evidence = planner.verify(ep)
                except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
                    raise RuntimeError(f"background plan preflight failed: {exc}") from exc
                if not evidence.get("plan_verified"):
                    raise RuntimeError(f"background plan preflight failed: {evidence.get('problems', [])}")

    def _repair_background_plan():
        import background_planner as planner
        names = [item.split("=", 1)[0] for item in _segments(ep)]
        if not names:
            raise RuntimeError("cannot repair backgrounds without authoritative segment transcripts")
        with _gpu("sound", ep):
            drs_runtime.switch_for_stage("background_plan", "lm")
            try:
                previous = ep / planner.PLAN_NAME
                if any((ep / "synctoon").rglob("segment_checklist.json")):
                    if not os.environ.get("DRS_ALLOW_PLAN_REASSIGN", "").strip().lower() in {"1", "true", "yes", "on"}:
                        raise RuntimeError("background plan is invalid and there are rendered segments; refusing to assign different plates automatically")
                    print("[segments] re-assigning plates over existing renders (DRS_ALLOW_PLAN_REASSIGN=1)", flush=True)
                if previous.is_file():
                    backup = ep / "self_repair" / f"background-before-{time.time_ns()}.json"
                    backup.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(previous, backup)
                planner.ensure_plan(ep, names, force=previous.is_file())
                evidence = planner.verify(ep, names)
                if not evidence.get("plan_verified"):
                    raise RuntimeError(f"rebuilt background plan did not verify: {evidence.get('problems', [])}")
            finally:
                drs_runtime.switch_for_stage("background_repair_complete", None)
        return "background plan rebuilt and verified"

    def _recycle_higgs(stage_name):
        with _gpu(stage_name, ep):
            drs_runtime.stop_breeze()

    # Model startup performs its own file preflight after the cache audit.
    # Publish/SFX/Shorts can resume without requiring either model install.
    runtime_required = any(stage not in {"publish", "sfx-timeline", "shorts"} for stage in ordered)
    if runtime_required:
        drs_runtime.acquire_session()
    else:
        print("[DRS-RUNTIME] publish/render-only stages: leaving shared model service untouched", flush=True)
    from resume_cache_audit import stage_current as _stage_cache_current
    try:
        for stage in ordered:
            if cache_audit_enabled and stage in {"package", "prepare", "sound", "segments", "sfx-timeline"}:
                current, evidence = _stage_cache_current(stage, ep,
                    extended_outro=args.extended_outro, confession=args.confession)
                force_segments = (stage == "segments" and os.environ.get("DRS_TTS_FORCE_REGEN", "0").casefold()
                                  in {"1", "true", "yes", "on"})
                if current and not ((stage == "package" and args.force_package) or force_segments):
                    print(f"[RESUME CACHE] {stage}: Python audit passed; skipping without starting Gemma/Higgs ({evidence})", flush=True)
                    continue
                print(f"[RESUME CACHE] {stage}: cache miss; running stage ({evidence})", flush=True)
            def _run_locked_stage(stage_name=stage):
                _audit_recovery_inputs(stage_name)
                cache_verdict = None
                if cache_audit_enabled and stage_name == "segments":
                    from resume_cache_audit import segment_audio_cache_status
                    audio_cached, audio_evidence = segment_audio_cache_status(ep)
                    cache_verdict = "valid" if audio_cached else "miss"
                    print(f"[RESUME CACHE] segment WAV audit: {cache_verdict} ({audio_evidence})", flush=True)
                previous_verdict = os.environ.get("DRS_SEGMENT_AUDIO_CACHE_VERDICT")
                if cache_verdict:
                    os.environ["DRS_SEGMENT_AUDIO_CACHE_VERDICT"] = cache_verdict
                try:
                    if stage_name in {"publish", "sfx-timeline", "shorts"}:
                        # These stages do not invoke Gemma/Higgs and must not
                        # switch/stop a model owned by the CRM keeper or another
                        # runtime session. Shorts reserve their own NVENC lane.
                        # YouTube upload is network-bound; once the upload bytes
                        # are being sent, permit later LLM/GPU production stages
                        # to overlap. The upload itself remains independently
                        # tracked and resumable, and does not own the DRS GPU lock.
                        return handlers[stage_name]()
                    with _gpu(stage_name, ep):
                        kind = gpu_lock.kind_for(stage_name) if gpu_lock else None
                        if stage_name == "segments":
                            # The master owns phase-level TTS/Gemma transitions:
                            # start neither model at stage entry. It audits every
                            # WAV first and starts Higgs or Gemma only immediately
                            # before the corresponding uncached consumer phase.
                            kind = None
                        # Thumbnail analysis needs Gemma, but the subsequent image
                        # request is separate. stage_thumbnail owns both transitions.
                        if stage_name == "thumbnail":
                            drs_runtime.switch_for_stage(stage_name, None)
                        else:
                            drs_runtime.switch_for_stage(stage_name, kind)
                        return handlers[stage_name]()
                finally:
                    if cache_verdict:
                        if previous_verdict is None:
                            os.environ.pop("DRS_SEGMENT_AUDIO_CACHE_VERDICT", None)
                        else:
                            os.environ["DRS_SEGMENT_AUDIO_CACHE_VERDICT"] = previous_verdict
            run_with_recovery(ep, stage, _run_locked_stage, repair_style=_repair_style_record,
                              repair_background=_repair_background_plan,
                              recycle_tts=(lambda: _recycle_higgs(stage)) if stage in {"segments", "prepare"} else None)
            if stage == "segments":
                # Segment child exits only after all sequential Synctoon renders
                # finish. Drop both local model services before music/render/upload.
                drs_runtime.switch_for_stage("segments_complete", None)
            print(f"[STAGE DONE] {stage}", flush=True)
            if _all_stories_deleted(ep) and not (ep / "youtube_upload_result.json").is_file():
                print(f"[EPISODE SKIP] {ep.name}: stopping after scrape; no later stages will run", flush=True)
                return 0
    finally:
        if runtime_required:
            drs_runtime.release_session()
    print(f"\n[EPISODE DONE] {ep} stages={','.join(wanted)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
