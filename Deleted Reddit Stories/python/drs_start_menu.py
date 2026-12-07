"""Interactive, resumable Start Menu controller for Deleted Reddit Stories.

The controller is intentionally an orchestrator, not a second episode pipeline:
queue builds go through python/run_queue.py; ad-hoc builds go through
python/run_episode.py; shorts go through shorts/run_shorts_queue.py.  The existing
Arctic Shift, Gemma, Higgs, text-card, audio, render, upload and announcement
implementations therefore remain the production source of truth.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
import queue
import re
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY_DIR = ROOT / "python"
SYSTEM_ROOT = ROOT.parent
if str(PY_DIR) not in sys.path:
    sys.path.insert(0, str(PY_DIR))
from synctoon_effect_cache_contract import current_effect_receipt as synctoon_effect_receipt_current

try:
    import psutil
    from rich.console import Console, Group
    from rich.live import Live
    from rich.panel import Panel
    from rich.progress import BarColumn, Progress, TextColumn, TimeElapsedColumn
    from rich.table import Table
    from rich.text import Text
except ImportError as exc:  # fail clearly; the .bat uses the installed Python 3.11
    raise SystemExit(f"DRS launcher dependency missing: {exc}. Install rich and psutil in Python 3.11.")
EPISODES = ROOT / "episodes"
SHORTS = ROOT / "shorts"
LOG_DIR = ROOT / "logs"
QUEUE_STATUS = LOG_DIR / "queue_status.json"
from drs_runtime import BREEZE_SHIM_LOG
YOUTUBE_REAUTH = SYSTEM_ROOT / "youtube_reauth.py"
SHORTS_BUILDER = SHORTS / "shorts_builder.py"
SHORTS_RUNNER = SHORTS / "run_shorts_queue.py"
UPLOAD_AUTH_RE = re.compile(
    r"\[AUTH_REQUIRED\]|invalid_grant|unauthorized|401\b|insufficient.*(?:scope|permission)|login_required",
    re.IGNORECASE,
)
URL_RE = re.compile(r"^https?://(?:(?:www|old)\.)?reddit\.com/r/[^/]+/comments/[A-Za-z0-9]+(?:/[^\s]*)?$", re.I)

console = Console(highlight=False, soft_wrap=True)
progress = Progress(TextColumn("[bold cyan]{task.description}"),BarColumn(bar_width=None,complete_style="bright_cyan",finished_style="green",pulse_style="bright_magenta"),TextColumn("{task.percentage:>5.1f}%"),TimeElapsedColumn(),console=console,transient=False,refresh_per_second=8)


def parse_mode(value: str) -> str:
    value = value.strip().casefold()
    if value in {"adhoc", "ad hoc", "a"}:
        return "adhoc"
    if value in {"queue", "from queue", "from the queue", "q"}:
        return "queue"
    raise ValueError("Type ADHOC or QUEUE.")


def queue_candidates(numbers: list[int], states: dict[int, str],
                     episode_dirs: dict[int, bool], upload_receipts: dict[int, bool],
                     announcements: dict[int, bool] | None = None) -> list[int]:
    """Return queue work that is new, resumable, or needs publication settlement.

    A missing episode folder is recoverable: the authoritative queue contains
    its source records, so allow the pipeline to recreate it on selection.
    A video receipt in a `building` row remains selectable so only missing
    publication/announcement settlement is repaired; it is never re-uploaded.
    """
    del announcements  # settlement is determined from the receipt inside the runner
    result: list[int] = []
    for number in sorted({int(n) for n in numbers}):
        status = str(states.get(number, "queued") or "queued").strip().casefold()
        uploaded = bool(upload_receipts.get(number, False))
        if status in {"published", "uploaded"}:
            continue
        # A receipt-bearing item still in the source queue needs settlement,
        # even if an older registry erroneously says "queued".
        if not uploaded and status in {"building", "in_progress", "in progress"} and not episode_dirs.get(number, False):
            continue
        result.append(number)
    return result


def select_queue_count(candidates: list[int], count: int) -> list[int]:
    if count < 1:
        raise ValueError("Episode count must be at least 1.")
    if count > len(candidates):
        raise ValueError(f"You requested {count}, but only {len(candidates)} queue episodes are available/resumable.")
    return list(candidates[:count])


def episode_dir(number: int) -> Path:
    return EPISODES / f"episode_{int(number):03d}"


def _json(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write_json_atomic(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + f".{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _active_episode_numbers() -> set[int]:
    """Episodes with a live DRS queue/run/upload process; never reset their state."""
    active: set[int] = set()
    for proc in psutil.process_iter(["name", "cmdline"]):
        try:
            name = str(proc.info.get("name") or "").casefold()
            if not name.startswith("python"):
                continue
            args = [str(x).replace("\\", "/") for x in (proc.info.get("cmdline") or [])]
            joined = " ".join(args).replace("\\", "/")
            if not any(Path(arg).name.casefold() in {
                    "run_queue.py", "run_episode.py", "upload_episode_canonical.py",
                    "master_episode_pipeline.py", "make_episode_packaging.py"} for arg in args):
                continue
            match = re.search(r"episode_(\d{3})", joined, re.I)
            if match:
                active.add(int(match.group(1)))
            elif any(Path(arg).name.casefold() == "run_queue.py" for arg in args):
                # Preserve only the episode currently being operated on by the
                # queue; stale build stamps on later episodes must remain
                # selectable after the runner exits or fails.
                current = re.search(r"episode_(\d{3})", joined, re.I)
                if current:
                    active.add(int(current.group(1)))
        except (psutil.NoSuchProcess, psutil.AccessDenied, TypeError, ValueError):
            continue
    return active


def queue_snapshot() -> tuple[list[int], list[int], dict[int, str], list[int]]:
    sys.path.insert(0, str(PY_DIR))
    import episode_queue
    import episode_state

    source = episode_queue.load()
    numbers = sorted(int(n) for n in source)
    states = {n: str(episode_state.state(n) or "queued") for n in numbers}
    # Never hide stale building episodes from the queue picker. The runner's
    # single-instance lock blocks concurrent work separately; a building stamp
    # is not proof an episode is published or currently active.
    dirs = {n: episode_dir(n).is_dir() for n in numbers}
    receipts = {n: (episode_dir(n) / "youtube_upload_result.json").is_file() for n in numbers}
    orphans = [n for n in numbers if states[n] == "building" and not dirs[n]]
    # Discovery is read-only. A stopped process is not a reason to downgrade
    # a receipt-bearing episode and make it ineligible for settlement.
    return numbers, queue_candidates(numbers, states, dirs, receipts), states, orphans


def _prompt(text: str, default: str | None = None) -> str:
    suffix = f" [{default}]" if default is not None else ""
    return console.input(f"[bold cyan]{text}{suffix}[/] > ").strip() or (default or "")


def _yes_no(text: str, default: bool = False) -> bool:
    auto_key = "DRS_AUTO_SHORTS" if "short" in text.casefold() else ""
    if auto_key and auto_key in os.environ:
        answer = os.environ[auto_key].strip().casefold() in {"1", "true", "yes", "y"}
        console.print(f"[dim]Automatic {auto_key}: {'yes' if answer else 'no'}[/]")
        return answer
    while True:
        answer = _prompt(text, "Y" if default else "N").strip().casefold()
        if answer in {"y", "yes", "1"}:
            return True
        if answer in {"n", "no", "0"}:
            return False
        console.print("[yellow]Answer Y or N.[/]")


def _ask_count(maximum: int | None = None) -> int:
    auto = os.environ.get("DRS_AUTO_COUNT", "").strip()
    if auto.isdecimal() and int(auto) > 0:
        count = int(auto)
        if maximum is not None and count > maximum:
            raise ValueError(f"DRS_AUTO_COUNT={count}, but only {maximum} queue episodes are eligible.")
        console.print(f"[dim]Automatic episode count: {count}[/]")
        return count
    raw = _prompt("How many episodes do you want generated? (number only)", "1")
    if not raw.isdecimal():
        raise ValueError("Enter a whole number, for example 3.")
    count = int(raw)
    if count < 1:
        raise ValueError("Episode count must be at least 1.")
    if maximum is not None and count > maximum:
        raise ValueError(f"Requested {count}; queue has only {maximum} eligible episode(s). Nothing was started.")
    return count


def _ensure_breeze() -> dict:
    import drs_runtime
    # Check each model independently. A cache-only run must not be blocked by
    # a missing executable for a model it will never start.
    for kind, label in (("llm", "Gemma"), ("tts", "Higgs")):
        try:
            artifacts = drs_runtime.preflight(kind)
        except FileNotFoundError as exc:
            console.print(Text(f"[WARN] {label} is required only if a stage needs it: {exc}", style="yellow"))
        else:
            console.print(Text(f"[OK] {label} runtime files: {next(iter(artifacts.values()))}", style="green"))
    return {"engine": "higgs-audio-v3", "state": "on-demand"}


def _verify_gemma() -> dict:
    sys.path.insert(0,str(PY_DIR)); import drs_llm_config
    cfg=drs_llm_config.configure_drs_llm()
    console.print(f"[green][OK][/] Gemma route pinned to {cfg['model']} at {cfg['base_url']} (16K, load on demand)")
    return cfg


def _running_queue_pids() -> list[tuple[int, str]]:
    result = []
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            name = str(proc.info.get("name") or "").casefold()
            args = proc.info.get("cmdline") or []
            if not name.startswith("python"):
                continue
            if any(Path(str(arg).replace("\\", "/")).name.casefold() == "run_queue.py" for arg in args):
                result.append((int(proc.info["pid"]), name))
        except (psutil.NoSuchProcess, psutil.AccessDenied, TypeError):
            continue
    return result


def _verify_no_competing_queue_runner() -> None:
    running = _running_queue_pids()
    if running:
        details = ", ".join(f"pid {pid} ({name})" for pid, name in running)
        raise RuntimeError(f"A DRS queue runner is already active: {details}. Do not start a second GPU pipeline.")


def _ensure_thumbnail_api() -> None:
    """Start/verify the canonical local CLIProxyAPI Sunburst thumbnail route."""
    helper = Path(r"C:/Users/josep/.hermes/scripts/rygel-imagegen.py")
    if not helper.is_file():
        raise RuntimeError(f"CLIProxyAPI image helper is missing: {helper}")
    result = subprocess.run([sys.executable, str(helper), "--check"],
                            capture_output=True, text=True, timeout=90, check=False)
    output = (result.stdout or "").strip()
    if output:
        console.print(Text(output, style="dim"))
    if result.returncode != 0:
        detail = (result.stderr or output or "no diagnostic returned").strip()[-1200:]
        raise RuntimeError(f"GPT Image 2.5 Sunburst preflight failed: {detail}")
    console.print("[green][OK][/] GPT Image 2.5 Sunburst/Max is ready through CLIProxyAPI.")


def _thumbnail_generation_needed(episode_paths: list[Path] | None) -> bool:
    if episode_paths is None:
        return True
    from thumbnail_codex import canonical_thumbnail_ok
    for ep in episode_paths:
        ep = Path(ep)
        # An uploaded episode is settlement-only; do not preflight a generator
        # for work that must never be retrofitted onto the published video.
        if _episode_upload_receipt(ep):
            continue
        if _episode_all_stories_deleted(ep):
            continue
        try:
            if canonical_thumbnail_ok(ep):
                continue
        except Exception:
            pass
        return True
    return False


def preflight(episode_paths: list[Path] | None = None) -> None:
    console.print("\n[bold]Pre-flight: DRS Gemma/Higgs on-demand runtimes, CLIProxyAPI thumbnails, queue runner, and GPU-safe stage locks[/bold]")
    _verify_no_competing_queue_runner()
    try:
        _numbers, candidates, states, _orphans = queue_snapshot()
        if candidates:
            next_number = candidates[0]
            state = states.get(next_number, "queued")
            console.print(f"[bold cyan][NEXT][/bold cyan] Episode {next_number:03d} ({state}) is next in the queue.")
        else:
            console.print("[yellow][NEXT][/] No eligible episodes are currently queued.")
    except Exception as exc:
        console.print(f"[yellow][NEXT][/] Could not determine the next episode: {type(exc).__name__}: {exc}")
    gemma = _verify_gemma()
    breeze = _ensure_breeze()
    if _thumbnail_generation_needed(episode_paths):
        try:
            _ensure_thumbnail_api()
        except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
            # A health check can fail transiently. The real thumbnail stage
            # will retry its canonical service and still must pass its gate.
            console.print(Text(f"[WARN] Thumbnail preflight: {exc}", style="yellow"))
    else:
        console.print("[green][OK][/] Thumbnail API preflight skipped; selected episodes need no thumbnail generation.")
    console.print("[green][OK][/] GPU work will use the existing DRS stage lock; all Gemma stages precede TTS per episode.")
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=5, check=False)
        if result.returncode == 0:
            console.print(f"[dim]GPU free/total MiB: {result.stdout.strip()} (inference remains serialized)[/]")
    except Exception:
        pass
    console.print(f"[dim]Higgs log tail is linked in the live dashboard: {BREEZE_SHIM_LOG}[/]")
    console.print(f"[dim]Pinned DRS LLM: {gemma['model']} | Higgs: {breeze.get('engine')}[/]")


def _episode_upload_receipt(ep: Path) -> dict | None:
    path = ep / "youtube_upload_result.json"
    data = _json(path)
    return data if isinstance(data, dict) else None


def _discord_receipt_ok(path: Path) -> bool:
    data = _json(path)
    rows = data.get("receipts") if isinstance(data, dict) else None
    return bool(rows) and all(
        isinstance(row, dict) and row.get("ok") is True and bool(row.get("message_id"))
        for row in rows
    )


def _captions_ok(path: Path) -> bool:
    try:
        data = path.read_text(encoding="utf-8").strip()
        return bool(data and "-->" in data and re.search(r"(?m)^\d+\s*$", data))
    except Exception:
        return False


def _episode_all_stories_deleted(ep: Path) -> dict | None:
    try:
        record = json.loads((ep / "episode_skip.json").read_text(encoding="utf-8"))
        if record.get("status") != "skipped_all_stories_deleted":
            return None
        try:
            episode_number = int(ep.name.rsplit("_", 1)[-1])
            import episode_queue
            current_urls = sorted(str(url) for url in episode_queue.urls(episode_number))
            previous_urls = sorted(str(x.get("url") or "") for x in record.get("deleted_sources", []))
            if not current_urls or current_urls != previous_urls:
                return None
        except Exception:
            pass
        return record
    except Exception:
        return None


def _publication_ok(ep: Path) -> tuple[bool, str]:
    sys.path.insert(0, str(PY_DIR))
    import thumbnail_codex
    receipt = _episode_upload_receipt(ep)
    if not receipt or not receipt.get("video_id"):
        return False, "YouTube video receipt is missing"
    if receipt.get("privacy") != "public" or receipt.get("title_verified") is not True:
        return False, "YouTube title/privacy read-back is not verified"
    if receipt.get("thumbnail_set") is not True or not thumbnail_codex.canonical_thumbnail_ok(ep):
        return False, "GPT Image 2.5 Sunburst thumbnail is missing or not verified as attached"
    if not receipt.get("caption_id") or not _captions_ok(ep / "captions.srt"):
        return False, "native captions are missing or not verified"
    playlist = receipt.get("playlist") or {}
    if not (playlist.get("added") or playlist.get("reason") == "already in playlist"):
        return False, "YouTube playlist assignment is not verified"
    if not _discord_receipt_ok(ep / "discord_announcement_result.json"):
        return False, "Discord announcement receipt is missing or incomplete"
    return True, str(receipt.get("url") or f"https://youtu.be/{receipt['video_id']}")


def _run_interactive(command: list[str], label: str) -> int:
    console.print(Panel(f"[bold yellow]{label}[/]\n" + " ".join(command), title="Interactive authorization"))
    return subprocess.run(command, cwd=str(SYSTEM_ROOT), env=os.environ.copy(), check=False).returncode


def _reauth_split_node() -> bool:
    if not YOUTUBE_REAUTH.is_file():
        raise RuntimeError(f"Split Node re-auth helper missing: {YOUTUBE_REAUTH}")
    if os.environ.get("YOUTUBE_REAUTH_WAIT_FOR_FILE", "").strip().casefold() in {"1", "true", "yes"}:
        auth_detail = (
            f"Open the authorization URL shown in Langflow, complete consent, then save the FULL localhost "
            f"redirect URL to {os.environ.get('YOUTUBE_REAUTH_CODE_FILE', SYSTEM_ROOT / 'drs_langflow_oauth_code.txt')}. "
            "It will be consumed privately and the runner will resume automatically."
        )
    else:
        auth_detail = "Complete Google's browser consent and paste the redirect URL/code into this terminal."
    console.print(Panel(
        "YouTube rejected the Split Node channel token. A fresh authorization link will be printed below. " + auth_detail,
        title="Split Node YouTube authorization", border_style="yellow"))
    rc = _run_interactive([sys.executable, str(YOUTUBE_REAUTH), "--channel", "split-node"],
                          "Generate Split Node OAuth link")
    if rc != 0:
        console.print("[red][FAIL][/] YouTube re-auth did not complete.")
        return False
    console.print("[green][OK][/] Split Node OAuth helper exited successfully.")
    return True


def _log_tail(path: Path, n: int = 4) -> list[str]:
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - 16_384))
            text = handle.read().decode("utf-8", "replace")
        return [line.strip() for line in text.splitlines()[-n:] if line.strip()]
    except OSError:
        return []


def _safe_log(line: str) -> str:
    line = re.sub(r"(?i)(access_token|refresh_token|client_secret|bot_token|api_key)([=: ]+)\S+",
                  r"\1\2[REDACTED]", line)
    return line.rstrip("\r\n")[:500]


def _stage_percent(ep: Path, stage: str | None) -> float:
    data = _json(ep / "master_pipeline_progress.json", {}) or {}
    try:
        return max(0.0, min(100.0, float(data.get("percent", 0))))
    except (TypeError, ValueError):
        return 0.0


def _lane_percent(row: dict, ep: Path, lane: str, upload_pct: float | None = None) -> float:
    state = str(row.get(lane, "pending")).casefold()
    if state == "done":
        return 100.0
    if state != "running":
        return 0.0
    if lane == "upload" and upload_pct is not None:
        return max(0.0, min(100.0, upload_pct))
    metrics = _episode_progress_metrics(ep, upload_pct)
    if lane == "prep":
        indexes = (0, 1, 2, 3)
    elif lane == "gpu":
        indexes = (4, 5, 6, 7, 8, 9, 10, 11, 12)
    else:
        indexes = (13, 14)
    values = [metrics[i]["percent"] for i in indexes if i < len(metrics)]
    return sum(values) / len(values) if values else 0.0


def _activity_bar(width: int = 18) -> Text:
    """Indeterminate marquee: active generation without fabricated percentages."""
    width = max(8, int(width))
    span = max(3, width // 4)
    start = int(time.monotonic() * 7) % (width + span) - span
    bar = Text()
    for i in range(width):
        moving = start <= i < start + span
        bar.append("█" if moving else "░", style="bright_cyan" if moving else "dim")
    return bar


def _bar(value: float, color: str, width: int = 26) -> Text:
    pct = max(0.0, min(100.0, float(value)))
    width = max(0, int(width))
    eighths = int(round(width * pct * 8.0 / 100.0))
    full, remainder = divmod(eighths, 8)
    partials = " ▏▎▍▌▋▊▉"
    bar = "█" * min(full, width)
    if full < width and remainder:
        bar += partials[remainder]
    used = len(bar)
    bar += "░" * max(0, width - used)
    out = Text("[")
    out.append(bar, style=color)
    out.append("]")
    out.append(f" {pct:5.1f}%", style="bold " + color)
    return out


def _build_episode_checklist(ep: Path) -> list[tuple[str, list[tuple[str, bool]]]]:
    """Artifact-backed stage checklist with generated-item counts."""
    stories = sorted(ep.glob("story_[0-9][0-9].json"))
    story_count = len(stories)
    transcripts = [p for p in ep.glob("story_[0-9][0-9]_transcript.txt")
                   if p.is_file() and p.stat().st_size > 0]
    transcript_count = len(transcripts)
    tts_accounting = tts_call_accounting(ep)
    state = _json(ep / "master_pipeline_state.json", {}) or {}
    sources = state.get("story_sources") or []
    selected_rows = [r for r in sources if isinstance(r, dict) and
                     ("selected_comments" in r or "selected_threads" in r)]
    comments_count = sum(len(r.get("selected_comments") or []) for r in selected_rows)
    selected_thread_count = sum(len(r.get("selected_threads") or []) for r in selected_rows)
    sound = _json(ep / "sound_design.json", {}) or {}
    sound_stories = sound.get("stories") or {}
    sound_values = [r for r in sound_stories.values() if isinstance(r, dict)] \
        if isinstance(sound_stories, dict) else []
    sfx_count = sum(len(r.get("sfx") or []) for r in sound_values)
    ambience_count = sum(len(r.get("ambience") or []) for r in sound_values)
    meta_count = sum(len(r.get("meta_spans") or []) for r in sound_values)
    dialogue_fx_count = sum(len(r.get("dialogue_fx") or []) for r in sound_values)
    sound_sfx = bool(sound_values) and all("sfx" in r for r in sound_values)
    sound_ambience = bool(sound_values) and all("ambience" in r for r in sound_values)
    music_plan = _json(ep / "music_selection_plan.json", {}) or {}
    music_cues = music_plan.get("cues") or []
    music_tracks = int(music_plan.get("unique_source_tracks") or len({str(r.get("source") or r.get("track") or "") for r in music_cues if isinstance(r, dict) and (r.get("source") or r.get("track"))}))
    segment_states = state.get("segments") or {}
    segment_total = len(segment_states) if isinstance(segment_states, dict) else 0
    segment_done = sum(1 for r in segment_states.values() if isinstance(r, dict) and
                       r.get("final") and Path(r["final"]).is_file()) if segment_total else 0
    synctoon_names = [name for name, record in segment_states.items()
                      if isinstance(record, dict) and (name in {"intro","outro"} or name.startswith("transition_") or name.endswith("_comments"))
                      and record.get("status") != "skipped_empty"] if isinstance(segment_states, dict) else []
    frame_cache_done = sum(1 for name in synctoon_names
                           if (_json(ep / "synctoon" / name / "segment_checklist.json", {}) or {})
                           .get("frame_cache", {}).get("verified") is True)
    effects_cache_done = sum(1 for name in synctoon_names
                             if (_json(ep / "synctoon" / name / f"{name}_final_remotion_effects.mp4.effects.json", {}) or {}).get("verified") is True
                             and (_json(ep / "synctoon" / name / f"{name}_final_remotion_effects.mp4.effects.json", {}) or {}).get("backend") == "ffmpeg_cached_loop")

    auth_tts = list(ep.glob("story_[0-9][0-9]_authoritative.wav"))
    tts_done = story_count > 0 and len(auth_tts) >= story_count and \
        (ep / "intro_authoritative.wav").is_file() and (ep / "outro_authoritative.wav").is_file()
    style_path = ep / "tts_style_manifest.json"
    style_data = _json(style_path, {}) if style_path.is_file() else {}
    style_count = len(style_data.get("sentences") or style_data.get("styles") or []) \
        if isinstance(style_data, dict) else 0
    comments_maps = list((ep / "comments_raw").rglob("comments_audio_map.json")) if (ep / "comments_raw").is_dir() else []
    comment_audio_required = sum(1 for r in selected_rows if r.get("selected_comments") or r.get("selected_threads"))
    transitions_tts = list((ep / "transitions").glob("transition_*_authoritative.wav"))
    sound_result = _json(ep / "sound_stage_result.json", {}) or {}
    sound_generated = int(sound_result.get("generated", 0) or 0)
    sound_cache_hits = int(sound_result.get("cache_hits", 0) or 0)
    critical = _json(ep / "critical_checklist.json", {}) or {}
    checks = critical.get("checks") or {}
    qc_total = len(checks)
    qc_pass = sum(bool(v) for v in checks.values())
    upload_result = _json(ep / "youtube_upload_result.json", {}) or {}
    playlist_result = upload_result.get("playlist") or {}
    playlist_done = bool(playlist_result.get("added") or playlist_result.get("reason") == "already in playlist")
    discord_result = _json(ep / "discord_announcement_result.json", {}) or {}
    uploaded = bool(upload_result.get("video_id") or upload_result.get("id"))
    announced = bool(discord_result.get("success") or discord_result.get("sent") or
                     discord_result.get("message_ids"))
    description_meta = _json(ep / "description_meta.json", {}) or {}
    pinned_ready = uploaded or bool(description_meta.get("growth_packaging"))
    if story_count > 0 and len(selected_rows) < story_count:
        comment_label = f"Comments pending ({len(selected_rows)}/{story_count} stories checked)"
    elif story_count > 0 and comments_count == 0 and selected_thread_count == 0:
        comment_label = f"No comments found ({len(selected_rows)}/{story_count} stories checked)"
    else:
        comment_label = f"Comments selected ({comments_count} comments / {selected_thread_count} threads / {len(selected_rows)}/{story_count} stories)"
    prep = [
        (f"Scrape ({story_count} stories)", story_count > 0),
        (f"Stories grabbed ({transcript_count}/{story_count})", story_count > 0 and transcript_count == story_count),
        (comment_label, story_count > 0 and len(selected_rows) == story_count),
        (f"Story package / metadata ({len(sources)}/{story_count})", bool(sources) and len(sources) >= story_count > 0),
        (f"SFX selected ({sfx_count} cues)", sound_sfx),
        (f"Ambience selected ({ambience_count} beds)", sound_ambience),
        (f"Music selected ({music_tracks} tracks / {len(music_cues)} cues)", bool(music_cues)),
        (f"Backgrounds planned ({1 if (ep / 'background_plan.json').is_file() else 0}/1)", (ep / "background_plan.json").is_file()),
        (f"Thumbnail generated ({1 if (ep / 'thumbnail_youtube.jpg').is_file() or (ep / 'thumbnail_codex.png').is_file() else 0}/1)", (ep / "thumbnail_youtube.jpg").is_file() or (ep / "thumbnail_codex.png").is_file()),
    ]
    gpu = [
        (f"Higgs TTS calls ({tts_accounting['completed']}/{tts_accounting['total']} | {tts_accounting['remaining']} remaining)", tts_accounting['remaining'] == 0 and tts_accounting['total'] > 0),
        (f"TTS style plan ({style_count} sentences)", style_path.is_file()),
        (f"Narration / intro / outro TTS ({len(auth_tts) + int((ep / 'intro_authoritative.wav').is_file()) + int((ep / 'outro_authoritative.wav').is_file())}/{story_count + 2} clips)", bool(tts_done)),
        (f"Title audio ({len(list(ep.glob('title_*_authoritative.wav')))} clips)", bool(list(ep.glob("title_*_authoritative.wav")))),
        (f"Transition audio ({len(transitions_tts)} clips)", len(transitions_tts) >= max(0, story_count - 1)),
        (f"Comment audio maps ({len(comments_maps)} / {comment_audio_required} needed)", len(comments_maps) >= comment_audio_required),
        (f"Synctoon segments ({segment_done}/{segment_total})", segment_total > 0 and segment_done == segment_total),
        (f"Synctoon adaptive frame cache ({frame_cache_done}/{len(synctoon_names)} segments)", bool(synctoon_names) and frame_cache_done == len(synctoon_names)),
        (f"Synctoon FFmpeg effect cache ({effects_cache_done}/{len(synctoon_names)} segments)", bool(synctoon_names) and effects_cache_done == len(synctoon_names)),
        (f"Dialogue FX ({dialogue_fx_count} planned)", bool(sound_values) and all("dialogue_fx" in r for r in sound_values)),
        (f"Meta spans ({meta_count} planned)", bool(sound_values) and all("meta_spans" in r for r in sound_values)),
        (f"Sound assets ({sound_generated} generated / {sound_cache_hits} cache hits / {int(sound_result.get('failed', 0) or 0)} failed)", bool(sound_result) and int(sound_result.get("failed", 0) or 0) == 0),
        (f"Music bed ({1 if (ep / 'music_timeline.m4a').is_file() else 0}/1 render)", (ep / "music_timeline.m4a").is_file()),
        (f"Sound mix ({1 if (ep / 'sound_stage_result.json').is_file() else 0}/1 stage result)", (ep / "sfx_timeline.wav").is_file() or (ep / "sound_stage_result.json").is_file()),
        (f"Final video render ({len(list(ep.glob('episode_*_final.mp4')))} files)", bool(list(ep.glob("episode_*_final.mp4")))),
        (f"Full decode / QC ({qc_pass}/{qc_total} checks)", qc_total > 0 and qc_pass == qc_total),
    ]
    upload = [
        (f"Description / metadata ({1 if (ep / 'description.txt').is_file() else 0}/1)", (ep / "description.txt").is_file()),
        (f"YouTube thumbnail ({1 if upload_result.get('thumbnail_set') else 0}/1 attached)", bool(upload_result.get("thumbnail_set"))),
        (f"Captions ({1 if (ep / 'captions.srt').is_file() else 0}/1)", (ep / "captions.srt").is_file()),
        (f"Uploaded to YouTube ({1 if uploaded else 0}/1)", uploaded),
        (f"Playlist ({1 if playlist_done else 0}/1)", playlist_done),
        (f"Pinned comment ({1 if pinned_ready else 0}/1)", pinned_ready),
        (f"Discord announcement ({1 if announced else 0}/1)", announced),
    ]
    return [("Prep", prep), ("GPU + TTS + Render", gpu), ("Upload / Discord", upload)]


_CHECKLIST_CACHE: dict[str, tuple[float, list[tuple[str, list[tuple[str, bool]]]]]] = {}
_CHECKLIST_CACHE_TTL = 0.75

def _episode_checklist(ep: Path) -> list[tuple[str, list[tuple[str, bool]]]]:
    """Reuse expensive file/hash scans across rapid live-dashboard redraws."""
    key = str(Path(ep).resolve()).casefold()
    now = time.monotonic()
    cached = _CHECKLIST_CACHE.get(key)
    if cached and now - cached[0] < _CHECKLIST_CACHE_TTL:
        return cached[1]
    result = _build_episode_checklist(Path(ep))
    _CHECKLIST_CACHE[key] = (now, result)
    # Bound memory if the dashboard visits many episodes in one session.
    if len(_CHECKLIST_CACHE) > 16:
        oldest = sorted(_CHECKLIST_CACHE.items(), key=lambda item: item[1][0])[:8]
        for old_key, _ in oldest:
            _CHECKLIST_CACHE.pop(old_key, None)
    return result


def _compute_tts_call_accounting(ep: Path) -> dict:
    """Count planned sentence requests from the current style manifest and verified cache receipts."""
    manifest = _json(ep / "tts_style_manifest.json", {}) or {}
    records = manifest.get("records") if isinstance(manifest, dict) else None
    if not isinstance(records, list):
        return {"known": False, "total": 0, "completed": 0, "remaining": 0,
                "detail": "Waiting for authoritative sentence-style manifest"}
    ledger = _json(ep / "tts_call_ledger.json", {}) or {}
    outputs = {str(Path(r.get("output", "")).resolve()).casefold(): bool(r.get("ok"))
               for r in ledger.get("outputs", []) if isinstance(r, dict)}
    total = completed = 0
    for record in records:
        if not isinstance(record, dict):
            continue
        merged = record.get("merged_paragraph_audio") or {}
        merged_ok = (merged.get("status") == "verified" and
                     Path(str(merged.get("path", ""))).is_file())
        for row in record.get("sentences", []) or []:
            if not isinstance(row, dict):
                continue
            total += 1
            cache = Path(str(row.get("tts_cache_path") or ""))
            cache_ok = bool(cache.is_file() and row.get("tts_cache_sha256") and
                            hashlib.sha256(cache.read_bytes()).hexdigest() == row.get("tts_cache_sha256"))
            if cache_ok or (merged_ok and record.get("status") in {"sentence_audio_rendered", "paragraph_merged"}):
                completed += 1
    # Requests attempted are actual Higgs calls; completion is verified cache coverage.
    attempted = int(ledger.get("calls_started", 0) or 0)
    succeeded = int(ledger.get("calls_succeeded", 0) or 0)
    inflight = ledger.get("in_flight")
    return {"known": True, "total": total, "completed": completed,
            "remaining": max(0, total - completed), "attempted": attempted,
            "succeeded": succeeded, "failed": int(ledger.get("calls_failed", 0) or 0),
            "in_flight": inflight, "detail": "sentence-manifest calls; excludes non-sentence title/narrative assets"}


_TTS_ACCOUNTING_CACHE: dict[str, tuple[float, dict]] = {}
_TTS_ACCOUNTING_TTL = 3.0

def tts_call_accounting(ep: Path) -> dict:
    key = str(Path(ep).resolve()).casefold()
    now = time.monotonic()
    cached = _TTS_ACCOUNTING_CACHE.get(key)
    if cached and now - cached[0] < _TTS_ACCOUNTING_TTL:
        return cached[1]
    result = _compute_tts_call_accounting(Path(ep))
    _TTS_ACCOUNTING_CACHE[key] = (now, result)
    return result


_PROGRESS_METRIC_CACHE: dict[str, tuple[float, float | None, list[dict]]] = {}
_PROGRESS_METRIC_TTL = 0.75


def _make_metric(label: str, done: float, total: float, color: str, detail: str | None = None) -> dict:
    total = max(1.0, float(total))
    done = max(0.0, min(float(done), total))
    return {"label": label, "done": done, "total": total,
            "percent": 100.0 * done / total, "color": color,
            "detail": detail or f"{done:g}/{total:g}"}


def _canonical_episode_video(ep: Path) -> Path | None:
    ep = Path(ep)
    candidates = [ep / f"{ep.name}_final.mp4", ep / "final.mp4"] + sorted(ep.glob("*_final.mp4"))
    return next((p for p in candidates if p.is_file() and p.stat().st_size > 100_000), None)


def _story_card_progress(ep: Path) -> tuple[int, int]:
    manifest=_json(ep/"tts_manifest.json",{}) or {}
    parts=manifest.get("parts") or []
    if not parts:
        return 0,1
    try:
        from generate_reddit_cards import paragraph_parts
        stories=sorted({int(row.get("story") or 0) for row in parts
                        if row.get("kind")=="story" and int(row.get("story") or 0)>0})
        done=total=0
        for story in stories:
            rows=[row for row in parts if row.get("kind")=="story" and int(row.get("story") or 0)==story]
            groups=paragraph_parts(rows)
            total+=len(groups)
            card_dir=ep/"cards"/f"story_{story:02d}"
            for index in range(1,len(groups)+1):
                card=card_dir/f"group_{index:04d}.png"
                if card.is_file() and card.stat().st_size>1000:
                    done+=1
        return done,max(1,total)
    except Exception:
        cards=[p for p in (ep/"cards").glob("story_*/group_*.png") if p.is_file() and p.stat().st_size>1000]
        return len(cards),max(len(cards),len(parts),1)


def _episode_progress_metrics(ep: Path, upload_pct: float | None = None) -> list[dict]:
    """Fifteen artifact/receipt-backed phase meters; active stages add fractional progress."""
    ep = Path(ep).resolve()
    key = str(ep).casefold()
    now = time.monotonic()
    cached = _PROGRESS_METRIC_CACHE.get(key)
    if cached and now - cached[0] < _PROGRESS_METRIC_TTL and cached[1] == upload_pct:
        return cached[2]
    state = _json(ep / "master_pipeline_state.json", {}) or {}
    progress_state = _json(ep / "master_pipeline_progress.json", {}) or {}
    story_json = [p for p in ep.glob("story_[0-9][0-9].json") if p.is_file()]
    metadata = _json(ep / "description_meta.json", {}) or {}
    try:
        declared_story_count = int(metadata.get("story_count") or metadata.get("num_stories") or 0)
    except (TypeError, ValueError):
        declared_story_count = 0
    story_sources = state.get("story_sources") or []
    story_count = max(len(story_json), len(story_sources), declared_story_count, 1)
    transcripts = [p for p in ep.glob("story_[0-9][0-9]_transcript.txt") if p.is_file() and p.stat().st_size > 0]
    source_done = min(len(story_sources) or len(story_json), story_count)
    transcript_done = min(len(transcripts), story_count)
    package_files = ("titles.json", "narrative_config.json", "description_meta.json")
    package_done = sum(1 for name in package_files if (ep / name).is_file() and (ep / name).stat().st_size > 0)
    llm_files = ("sound_design.json", "tts_style_manifest.json", "background_plan.json")
    llm_done = sum(1 for name in llm_files if (ep / name).is_file() and (ep / name).stat().st_size > 0)

    tts = tts_call_accounting(ep)
    if tts.get("known") and tts.get("total", 0) > 0:
        tts_done, tts_total = float(tts.get("completed", 0)), float(tts.get("total", 1))
    else:
        audio_files = list(ep.glob("story_[0-9][0-9]_authoritative.wav"))
        tts_done = len(audio_files) + int((ep / "intro_authoritative.wav").is_file()) + int((ep / "outro_authoritative.wav").is_file())
        tts_total = story_count + 2

    selected_rows = [r for r in story_sources if isinstance(r, dict) and
                     ("selected_comments" in r or "selected_threads" in r)]
    comment_required = [r for r in selected_rows if r.get("selected_comments") or r.get("selected_threads")]
    if not comment_required:
        comments_done, comments_total = 1, 1
    else:
        comments_total = len(comment_required)
        comments_done = 0
        for row in comment_required:
            try:
                sid = int(row.get("story_number") or row.get("story_index") or row.get("story") or 0)
            except (TypeError, ValueError):
                sid = 0
            story_dir = f"story_{sid:02d}" if sid else ""
            if story_dir and list((ep / "cards" / story_dir / "comments").glob("comment_*.png")):
                comments_done += 1

    segments = state.get("segments") or {}
    synctoon_names = [name for name, record in segments.items() if isinstance(record, dict)
                      and (name in {"intro", "outro"} or name.startswith("transition_") or name.endswith("_comments"))
                      and record.get("status") != "skipped_empty"]
    if not synctoon_names:
        synctoon_names = [name for name in ("intro", "outro") if (ep / "synctoon" / name).is_dir()]
        synctoon_names += sorted(p.name for p in (ep / "synctoon").glob("transition_*") if p.is_dir())
        synctoon_names += sorted(p.name for p in (ep / "synctoon").glob("story_*_comments") if p.is_dir())
    synctoon_total = max(1, len(synctoon_names))
    synctoon_done = sum(1 for name in synctoon_names
                        if (segments.get(name, {}).get("status") == "verified"
                            and Path(segments.get(name, {}).get("final") or segments.get(name, {}).get("video") or "").is_file()))
    frame_done = sum(1 for name in synctoon_names
                     if (_json(ep / "synctoon" / name / "segment_checklist.json", {}) or {})
                     .get("frame_cache", {}).get("verified") is True)
    effect_done = 0
    for name in synctoon_names:
        effect_path = ep / "synctoon" / name / f"{name}_final_remotion_effects.mp4"
        receipt = _json(Path(str(effect_path) + ".effects.json"), {}) or {}
        if (effect_path.is_file() and receipt.get("verified") is True
                and receipt.get("backend") == "ffmpeg_cached_loop"
                and receipt.get("output_sha256")
                and Path(str(receipt.get("output", ""))).resolve() == effect_path.resolve()):
            effect_done += 1

    audio_markers = [ep / "sfx_timeline.wav", ep / "sfx_timeline.json", ep / "sound_stage_result.json"]
    audio_done = sum(1 for p in audio_markers if p.is_file() and p.stat().st_size > 0)
    music_done = int((ep / "music_timeline.m4a").is_file() and (ep / "music_timeline.m4a").stat().st_size > 0)
    final_video = _canonical_episode_video(ep)
    render_done = int(final_video is not None)
    qc = _json(ep / "critical_checklist.json", {}) or {}
    qc_checks = qc.get("checks") or qc.get("gates") or {}
    if isinstance(qc_checks, dict) and qc_checks:
        qc_total = len(qc_checks)
        qc_done = sum(1 for v in qc_checks.values() if v is True or (isinstance(v, dict) and v.get("passed") is True))
    else:
        qc_total = 1
        qc_done = int(bool(qc.get("publishable") is True and not qc.get("failed_gates")))

    upload_result = _json(ep / "youtube_upload_result.json", {}) or {}
    upload_progress = _json(ep / "youtube_upload_progress.json", {}) or {}
    video_path = final_video
    upload_total = int(upload_progress.get("total_bytes") or 0)
    upload_bytes = int(upload_progress.get("uploaded_bytes") or 0)
    receipt_video_path = str(upload_progress.get("video_path") or "")
    if video_path and receipt_video_path and Path(receipt_video_path).resolve() != video_path.resolve():
        upload_total = upload_bytes = 0
    if video_path and upload_total and upload_total != video_path.stat().st_size:
        upload_total = upload_bytes = 0
    if upload_result.get("video_id"):
        upload_total = max(upload_total, video_path.stat().st_size if video_path else upload_total)
        upload_bytes = upload_total
    if upload_total > 0:
        upload_percent = 100.0 * min(upload_bytes, upload_total) / upload_total
    else:
        upload_percent = max(0.0, min(100.0, float(upload_pct or 0.0)))

    checklist = _episode_checklist(ep)
    upload_items = next((items for category, items in checklist if category == "Upload / Discord"), [])
    post_items = [done for label, done in upload_items if not label.startswith("Uploaded to YouTube")]
    post_done, post_total = sum(1 for x in post_items if x), max(1, len(post_items))

    card_done, card_total = _story_card_progress(ep)
    metrics = [
        _make_metric("Source + text", source_done + transcript_done, story_count * 2, "bright_cyan",
                     f"{source_done}/{story_count} src · {transcript_done}/{story_count} text"),
        _make_metric("Metadata", package_done, len(package_files), "yellow"),
        _make_metric("LLM plans", llm_done, len(llm_files), "blue"),
        _make_metric("TTS clips", tts_done, tts_total, "magenta"),
        _make_metric("Story cards", card_done, card_total, "bright_magenta"),
        _make_metric("Comment assets", comments_done, comments_total, "bright_cyan"),
        _make_metric("Audio/SFX", audio_done, len(audio_markers), "yellow"),
        _make_metric("Synctoon", synctoon_done, synctoon_total, "bright_cyan"),
        _make_metric("Geko cache", frame_done, synctoon_total, "cyan"),
        _make_metric("FFmpeg FX", effect_done, synctoon_total, "bright_magenta"),
        _make_metric("Music bed", music_done, 1, "blue"),
        _make_metric("Final render", render_done, 1, "yellow"),
        _make_metric("Decode/QC", qc_done, qc_total, "green"),
        _make_metric("YT upload", upload_percent, 100, "bright_green",
                     f"{upload_bytes/1_000_000:.1f}/{upload_total/1_000_000:.1f} MB" if upload_total else "0.0/0.0 MB"),
        _make_metric("Post-upload", post_done, post_total, "bright_cyan"),
    ]
    stage = str(progress_state.get("stage") or "").casefold()
    try:
        stage_pct = max(0.0, min(100.0, float(progress_state.get("percent", 0))))
    except (TypeError, ValueError):
        stage_pct = 0.0
    stage_tile = None
    if stage.startswith(("scrape", "source", "transcript", "story_text")): stage_tile = 0
    elif stage.startswith(("package", "title", "warning", "description")): stage_tile = 1
    elif stage.startswith(("sound", "voice", "style", "background_plan")): stage_tile = 2
    elif stage.startswith(("tts", "segment_tts")): stage_tile = 3
    elif stage.startswith("prepare_cards"): stage_tile = 4
    elif stage.startswith("comment"): stage_tile = 5
    elif stage.startswith(("sfx", "audio_mix", "sound_mix")): stage_tile = 6
    elif stage.startswith("segment:"):
        segment_name = stage.split(":", 1)[1].split(":", 1)[0]
        if segment_name in synctoon_names:
            stage_tile = 7
            already_done = int(segments.get(segment_name, {}).get("status") == "verified")
            live_percent = 100.0 * min(synctoon_total, max(0, synctoon_done - already_done) + stage_pct / 100.0) / synctoon_total
            metrics[7]["percent"] = max(metrics[7]["percent"], live_percent)
            metrics[7]["done"] = metrics[7]["percent"] * metrics[7]["total"] / 100.0
        else:
            stage_tile = 4
    elif stage.startswith(("music", "music_bed")): stage_tile = 10
    elif stage.startswith(("assembly", "render")): stage_tile = 11
    elif stage.startswith(("verify", "qc", "final_verify")): stage_tile = 12
    elif stage.startswith(("publish", "upload")): stage_tile = 13
    if stage_tile is not None and stage_tile != 7 and str(progress_state.get("status", "")).casefold() == "running":
        metrics[stage_tile]["percent"] = max(metrics[stage_tile]["percent"], stage_pct)
        metrics[stage_tile]["done"] = metrics[stage_tile]["percent"] * metrics[stage_tile]["total"] / 100.0

    _PROGRESS_METRIC_CACHE[key] = (now, upload_pct, metrics)
    if len(_PROGRESS_METRIC_CACHE) > 16:
        for old_key, _ in sorted(_PROGRESS_METRIC_CACHE.items(), key=lambda row: row[1][0])[:8]:
            _PROGRESS_METRIC_CACHE.pop(old_key, None)
    return metrics


def _progress_tile_grid(metrics: list[dict]) -> Table:
    grid = Table.grid(expand=True, padding=(0, 1))
    for _ in range(5):
        grid.add_column(ratio=1, min_width=14)
    for row in range(3):
        cells = []
        for col in range(5):
            item = metrics[row * 5 + col]
            cell = Group(Text(item["label"], style="bold " + item["color"]),
                         _bar(item["percent"], item["color"], 8),
                         Text(str(item.get("detail", "")), style="dim"))
            cells.append(cell)
        grid.add_row(*cells)
    return grid


def _dashboard(label: str, numbers: list[int], paths: list[Path], logs: list[str],
               upload_pcts: dict[int, float], extra_pct: float | None = None,
               log_scroll: int = 0, current_episode: int | None = None,
               checklist_scroll: int = 0, telemetry: dict | None = None,
               llm_scroll: int = 0) -> Group:
    telemetry = telemetry or {}
    model_name = str(telemetry.get("model") or "")
    model_state = str(telemetry.get("model_state") or "unloaded").casefold()
    gemma_active = "gemma" in model_name.casefold() and model_state in {"starting", "loaded", "generating"}
    higgs_active = "higgs" in model_name.casefold() and model_state in {"starting", "loaded", "generating"}
    gemma_model = ("starting" if model_state == "starting" else "ready") if gemma_active else "unloaded"
    higgs_status = ("STARTING" if model_state == "starting" else "RUNNING") if higgs_active else "ON DEMAND"
    higgs_detail = "TTS runtime" if higgs_active else "not needed yet"
    status = _json(QUEUE_STATUS, {}) or {}
    statuses = status.get("episodes") or {}
    rows: list[tuple[str, dict, Path]] = []
    if numbers:
        for n in numbers:
            rows.append((f"ep{n:03d}", statuses.get(str(n), {}), episode_dir(n)))
    else:
        for i, ep in enumerate(paths, 1):
            progress = _json(ep / "master_pipeline_progress.json", {}) or {}
            rows.append((ep.name, {"prep": progress.get("status", "running"),
                                   "gpu": "pending", "upload": "pending"}, ep))

    active_number = current_episode if current_episode in {n for n in numbers} else (numbers[0] if numbers else None)
    active_ep = episode_dir(active_number) if active_number is not None else (paths[0] if paths else None)
    checklist = _episode_checklist(active_ep) if active_ep else []
    checklist_pct = {name: (100.0 * sum(done for _, done in items) / len(items) if items else 0.0)
                     for name, items in checklist}
    lane_values: dict[str, list[float]] = {k: [] for k in ("prep", "gpu", "upload")}
    overall_values = []
    details = Table(show_header=True, header_style="bold", expand=True, box=None, padding=(0, 1))
    details.add_column("Episode", style="bold cyan", no_wrap=True)
    details.add_column("Now", style="yellow", overflow="fold")
    details.add_column("Prep", no_wrap=True)
    details.add_column("GPU / TTS / Render", no_wrap=True)
    details.add_column("Upload / Discord", no_wrap=True)
    for name, row, ep in rows:
        stage = _json(ep / "master_pipeline_progress.json", {}) or {}
        current = str(stage.get("stage") or row.get("error") or "waiting")
        upload_pct = upload_pcts.get(int(name[2:])) if name.startswith("ep") and name[2:].isdigit() else None
        vals = {lane: _lane_percent(row, ep, lane, upload_pct) for lane in lane_values}
        for lane, value in vals.items():
            lane_values[lane].append(value)
        overall = vals["prep"] * 0.20 + vals["gpu"] * 0.60 + vals["upload"] * 0.20
        overall_values.append(overall)
        details.add_row(name, current[:36], _bar(vals["prep"], "yellow"),
                        _bar(vals["gpu"], "magenta"), _bar(vals["upload"], "green"))
    def avg(values):
        return sum(values) / len(values) if values else 0.0
    active_upload_pct = upload_pcts.get(active_number) if active_number is not None else None
    active_metrics = _episode_progress_metrics(active_ep, active_upload_pct) if active_ep else [
        _make_metric(name, 0, 1, color) for name, color in (
            ("Sources", "bright_cyan"), ("Transcripts", "cyan"), ("Metadata", "yellow"),
            ("LLM plans", "blue"), ("TTS clips", "magenta"), ("Comment assets", "bright_magenta"),
            ("Audio/SFX", "yellow"), ("Synctoon", "bright_cyan"), ("Geko cache", "cyan"),
            ("FFmpeg FX", "bright_magenta"), ("Music bed", "blue"), ("Final render", "yellow"),
            ("Decode/QC", "green"), ("YT upload", "bright_green"), ("Post-upload", "bright_cyan"))]
    prep_pct = avg([active_metrics[i]["percent"] for i in (0, 1, 2, 3)])
    gpu_pct = avg([active_metrics[i]["percent"] for i in (4, 5, 6, 7, 8, 9, 10, 11, 12)])
    upload_pct = avg([active_metrics[i]["percent"] for i in (13, 14)])
    batch_pct = prep_pct * 0.20 + gpu_pct * 0.60 + upload_pct * 0.20
    bars = _progress_tile_grid(active_metrics)
    calls = Table.grid(padding=(0, 1))
    calls.add_column()
    term_height = max(18, console.size.height)
    active_model = model_name or "none"
    generating = bool(telemetry.get("generating"))
    generation_progress = max(0.0, min(100.0, float(telemetry.get("generation_progress") or 0)))
    service_cards = Table.grid(padding=(0,1),expand=True)
    for _ in range(4):
        service_cards.add_column(ratio=1)
    generation_meter = (_activity_bar(20) if generating else _bar(generation_progress, "bright_cyan", 20))
    generation_detail = str(telemetry.get("generation_detail") or ("Streaming model output" if generating else "Idle"))[:54]
    service_cards.add_row(
        Panel(Text.assemble(("GEMMA SERVER ","bold cyan"),("RUNNING" if gemma_active else "OFFLINE","bold green" if gemma_active else "bold red"),("\n"+gemma_model,"white")),border_style="cyan"),
        Panel(Text.assemble(("Higgs TTS Server ","bold magenta"),(higgs_status,"bold green" if higgs_active else "dim white"),("\n"+higgs_detail,"white")),border_style="magenta"),
        Panel(Text.assemble(("ACTIVE ","bold yellow"),(str(active_model),"bold white"),("\n"+str(telemetry.get("stage") or "idle"),"dim white")),border_style="yellow"),
        Panel(Group(Text.assemble(("GENERATING ","bold bright_cyan"),("YES" if generating else "NO","bold green" if generating else "dim")),generation_meter,Text(generation_detail,style="dim")),border_style="bright_cyan"),
    )
    bottom_status = Panel(service_cards,title="SERVICE STATUS · LIVE",border_style="bright_blue")
    term_height = max(24, console.size.height)
    header_height = 11
    footer_height = 5
    lanes_height = min(max(4, len(rows) + 3), max(4, term_height // 6))
    output_height = max(8, term_height - header_height - lanes_height - footer_height - 2)
    visible_lines = max(1, output_height - 3)
    end = max(0, len(logs) - max(0, log_scroll))
    start = max(0, end - visible_lines)
    llm_lines = _log_tail(LOG_DIR / "llm_stdout.log", visible_lines + max(0, llm_scroll))
    if llm_scroll:
        llm_lines = llm_lines[:max(0, len(llm_lines) - llm_scroll)]
    if telemetry.get("llm_stream_active"):
        live_text = str(telemetry.get("llm_stream_text") or "")
        live_stamp = str(telemetry.get("llm_stream_started_at") or "")
        llm_lines = [f"[{live_stamp}] {live_text}"] if live_stamp else [live_text]
    for line in logs[start:end]:
        style = "red" if "[FAIL]" in line or "Traceback" in line else (
            "green" if "[OK]" in line or "[DONE]" in line else (
                "magenta" if "[UPLOAD]" in line else "white"))
        calls.add_row(Text(line[:240], style=style, no_wrap=True, overflow="ellipsis"))
    llm_text = Text()
    for llm_line in llm_lines:

        match = re.match(r"\[([^]]+)\]\s*(.*)", llm_line, re.S)
        if match:
            llm_text.append(match.group(1) + " ", style="dim cyan")
            llm_text.append(match.group(2) + "\n", style="white")
        else:
            llm_text.append(llm_line + "\n", style="white")
    llm_panel = Panel(llm_text if llm_lines else Text("Waiting for Gemma output…", style="dim"),
                      title="Gemma stdout | timestamped", border_style="cyan")
    checklist_rows: list[Text] = []
    for category, items in checklist:
        passed = sum(1 for _, done in items if done)
        checklist_rows.append(Text(f"{category}  {passed}/{len(items)}", style="bold cyan"))
        for item, done in items:
            mark = "[x]" if done else "[ ]"
            checklist_rows.append(Text(f"{mark} {item}", style="green" if done else "grey70", overflow="fold"))
    checklist_visible = max(1, output_height - 5)
    effective_checklist_scroll = max(0, checklist_scroll)
    checklist_start = min(effective_checklist_scroll, max(0, len(checklist_rows) - checklist_visible))
    checklist_end = min(len(checklist_rows), checklist_start + checklist_visible)
    checklist_table = Table.grid(padding=(0, 0))
    checklist_table.add_column()
    for checklist_row in checklist_rows[checklist_start:checklist_end]:
        checklist_table.add_row(checklist_row)
    active_stage = _json(active_ep / "master_pipeline_progress.json", {}) or {} if active_ep else {}
    active_name = (f"ep{current_episode:03d}" if current_episode is not None else
                   (active_ep.name if active_ep else "no episode"))
    stage_name = str(active_stage.get("stage", "waiting"))[:12]
    checklist_panel = Panel(checklist_table,
                            title=f"{active_name} CHECKLIST | {stage_name} | wheel",
                            border_style="green")
    output_panel = Panel(calls, title="Live calls and process output | Wheel / Up / PgUp / End",
                         border_style="magenta")
    side_by_side = Table.grid(expand=True, padding=(0, 1))
    side_by_side.add_column(ratio=3, min_width=30)
    side_by_side.add_column(ratio=2, min_width=24)
    side_by_side.add_column(ratio=2, min_width=24)
    side_by_side.add_row(output_panel, llm_panel, checklist_panel)
    now_line = Text.assemble(("NOW ","bold bright_cyan"),(active_name,"bold white"),("  ·  ","dim"),(stage_name,"bold yellow"))
    batch_identity = Text.assemble(("BATCH ","bold bright_cyan"),(label,"bold white"),("  ·  Episodes ","bold cyan"),(" → ".join(f"{n:03d}" for n in numbers),"bold yellow"),("  ·  Selected ","bold cyan"),(str(len(numbers) or len(paths)),"bold white"))
    sticky_header = Panel(Group(batch_identity,now_line,bars),title="DRS PRODUCTION · BATCH TRACKER",border_style="bright_blue",padding=(0,1))
    return Group(
        sticky_header,
        Panel(details, title="Batch episodes · Prep / GPU+TTS+Render / Upload+Discord", border_style="blue", height=lanes_height),
        Panel(side_by_side, border_style="white", height=output_height),
        bottom_status,
    )


_MOUSE_DRAG_LAST: tuple[int, int] | None = None

def _poll_console_scroll() -> tuple[int, str | None, str]:
    """Read wheel/drag gestures and report the dashboard column under the pointer."""
    global _MOUSE_DRAG_LAST
    if not sys.stdin.isatty():
        return 0, None, "left"
    try:
        import win32console
        handle = win32console.GetStdHandle(win32console.STD_INPUT_HANDLE)
        count = handle.GetNumberOfConsoleInputEvents()
        if not count:
            return 0, None, "left"
        records = handle.ReadConsoleInput(min(count, 64))
        delta = 0; latest = None; region = "left"
        for record in records:
            if record.EventType == win32console.MOUSE_EVENT:
                flags = int(record.EventFlags)
                try:
                    x, y = map(int, record.MousePosition)
                    first_cut = int(console.size.width * 3 / 7)
                    second_cut = int(console.size.width * 5 / 7)
                    region = "left" if x < first_cut else ("llm" if x < second_cut else "checklist")
                    left_down = bool(int(record.ButtonState) & 0x0001)
                    if left_down and _MOUSE_DRAG_LAST is not None and flags & 0x0001:
                        delta += _MOUSE_DRAG_LAST[1] - y
                    _MOUSE_DRAG_LAST = (x,y) if left_down else None
                except Exception:
                    _MOUSE_DRAG_LAST=None
                if flags & 0x0004:
                    wheel=(int(record.ButtonState)>>16)&0xffff
                    if wheel&0x8000: wheel-=0x10000
                    delta+=(1 if wheel>0 else -1)*max(1,abs(wheel)//120)*3
            elif record.EventType == win32console.KEY_EVENT and record.KeyDown:
                key=int(record.VirtualKeyCode)
                latest={0x26:"up",0x28:"down",0x21:"pageup",0x22:"pagedown",0x23:"end"}.get(key,latest)
        return delta,latest,region
    except Exception:
        return 0,None,"left"


def _enable_console_mouse() -> tuple[object | None, int | None]:
    """Enable native wheel/drag input; QuickEdit otherwise suppresses mouse events."""
    if not sys.stdin.isatty():
        return None, None
    try:
        import win32console
        handle = win32console.GetStdHandle(win32console.STD_INPUT_HANDLE)
        old_mode = handle.GetConsoleMode()
        new_mode = (old_mode | win32console.ENABLE_MOUSE_INPUT | 0x0080) & ~0x0040
        handle.SetConsoleMode(new_mode)  # mouse reporting on; QuickEdit off for wheel/drag input
        return handle, old_mode
    except Exception:
        return None, None


def _restore_console_input(handle, old_mode) -> None:
    if handle is not None and old_mode is not None:
        try:
            handle.SetConsoleMode(old_mode)
        except Exception:
            pass


def run_live(command: list[str], label: str, numbers: list[int] | None = None,
             paths: list[Path] | None = None, extra_pct: float | None = None) -> tuple[int, list[str], bool]:
    """Run a pipeline command with a colored progress dashboard and durable log."""
    numbers = numbers or []
    paths = paths or []
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / f"start_menu_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
    episode_key = paths[0].name if paths else (f"episode_{numbers[0]:03d}" if numbers else "unknown")
    _telemetry = None
    try:
        import drs_dashboard_telemetry as _telemetry
        _telemetry.set_stage(episode_key, label)
    except Exception:
        _telemetry = None
    env = os.environ.copy()
    for name in ("PYTHONHOME", "PYTHONPATH", "DRS_RUNTIME_MANAGED"):
        env.pop(name, None)
    env.update({
        "PYTHONUTF8": "1",
        "PYTHONUNBUFFERED": "1",
        "DRS_DASHBOARD_TELEMETRY": "1",
        "DRS_DASHBOARD_EPISODE": episode_key,
        "DRS_START_MENU": "1",
        "DRS_MANAGED_AUTH": "1",
        "DRS_THUMB_PHRASE_AUTOREVIEW": "1",
        "DRS_TTS_NORMALIZE": "1",
        "DRS_TTS_STYLE_INSTRUCTIONS": "1",
        "DRS_SOUND_DESIGN": "1",
        "DRS_VOICE_LAYER_DB": "0",
        "DRS_ONE_SHOT_LAYER_DB": "-9",
        "DRS_AMBIENCE_LAYER_DB": "-11",
        "DRS_MUSIC_DB": "-13",
        "DRS_MUSIC_DUCKED_DB": "-14",
        "DRS_AMBIENCE_DUCKED_DB": "-12",
    })
    env.pop("DRS_SKIP_CAPTIONS", None)
    env["PYTHONUNBUFFERED"] = "1"
    command = [str(x) for x in command]
    # run_queue already writes every child line to its per-episode durable log;
    # avoid writing the same high-volume stream a second time in the Start Menu log.
    queue_child_logging = any(Path(arg).name.casefold() == "run_queue.py" for arg in command)
    console.print(f"\n[bold cyan][CALL][/] {label}: [white]{subprocess.list2cmdline(command)}[/]")
    if queue_child_logging:
        console.print(f"[dim]Per-episode stage logs: {LOG_DIR}\\epNNN_queue.log | controller log: {log_path}[/]")
    else:
        console.print(f"[dim]Durable log: {log_path}[/]")
    events: queue.Queue[str | None] = queue.Queue()
    lines: list[str] = []
    upload_pcts: dict[int, float] = {}
    log_scroll = 0
    llm_scroll = 0
    checklist_scroll = -1
    current_episode = numbers[0] if numbers else None
    active_model_process = None
    active_model_name = None
    active_started = None
    active_output_token_count = 0
    auth_failure = False
    started = time.monotonic()
    with log_path.open("a", encoding="utf-8", errors="replace") as file:
        file.write(f"\n[{datetime.now().isoformat(timespec='seconds')}] CALL {subprocess.list2cmdline(command)}\n")
        file.flush()
        proc = subprocess.Popen(command, cwd=str(ROOT), env=env, stdin=None,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, encoding="utf-8", errors="replace", bufsize=1)
        assert proc.stdout is not None
        def reader() -> None:
            try:
                for line in proc.stdout:
                    events.put(line)
            finally:
                events.put(None)
        thread = threading.Thread(target=reader, name="drs-start-menu-output", daemon=True)
        thread.start()
        ended = False
        input_handle, old_input_mode = _enable_console_mouse()
        telemetry = _telemetry.get_state() if _telemetry else {}
        with Live(_dashboard(label, numbers, paths, lines, upload_pcts, extra_pct,
                              log_scroll, current_episode, checklist_scroll, telemetry, llm_scroll),
                  console=console, refresh_per_second=20, auto_refresh=False,
                  screen=False) as live:
            last_height = console.size.height
            last_redraw = time.monotonic()
            pending_redraw = False
            while not ended or proc.poll() is None or not events.empty():
                changed = False
                wheel_delta, key, wheel_region = _poll_console_scroll()
                if wheel_delta:
                    if wheel_region == "checklist":
                        checklist_scroll = max(0, checklist_scroll - wheel_delta)
                    elif wheel_region == "llm":
                        llm_scroll = max(0, llm_scroll + wheel_delta)
                    else:
                        log_scroll = max(0, log_scroll + wheel_delta)
                    changed = True
                if key:
                    changed = True
                if key == "up":
                    log_scroll += 1
                elif key == "down":
                    log_scroll = max(0, log_scroll - 1)
                elif key == "pageup":
                    log_scroll += max(1, console.size.height // 2)
                elif key == "pagedown":
                    log_scroll = max(0, log_scroll - max(1, console.size.height // 2))
                elif key == "end":
                    log_scroll = 0
                try:
                    line = events.get(timeout=0.05)
                    if line is None:
                        ended = True
                    else:
                        clean = _safe_log(line)
                        text = clean
                        episode_set = {int(x) for x in re.findall(r"(?i)ep(?:isode)?[_ -]?(\d{1,3})", text)}
                        for number in episode_set:
                            if not numbers or number in numbers:
                                current_episode = number
                        lines.append(clean)
                        if "[STAGE DONE]" in clean and _telemetry:
                            current_state = _telemetry.get_state()
                            _telemetry.set_model(current_state.get("model_state", "loaded"),
                                                 generating=False, progress=0,
                                                 detail=clean.split("[STAGE DONE]",1)[-1].strip()[:80])
                        changed = True
                        if len(lines) > 500:
                            lines[:] = lines[-300:]
                        if not queue_child_logging:
                            file.write(clean + "\n")
                            file.flush()
                        if UPLOAD_AUTH_RE.search(clean):
                            auth_failure = True
                        byte_match = re.search(
                            r"\[UPLOAD_BYTES\]\s+(?:ep|episode[_ -]?)(\d{1,3})\b.*?percent=([\d.]+)",
                            clean, re.IGNORECASE)
                        if byte_match:
                            upload_pcts[int(byte_match.group(1))] = float(byte_match.group(2))
                        m = re.search(r"ep(\d{3}).*\[UPLOAD\]\s*(\d+(?:\.\d+)?)%|\[UPLOAD\]\s*(\d+(?:\.\d+)?)%", clean)
                        if m:
                            episode_match = m.group(1)
                            pct = m.group(2) or m.group(3)
                            if episode_match:
                                upload_pcts[int(episode_match)] = float(pct)
                            elif numbers:
                                for n in numbers:
                                    state = (_json(QUEUE_STATUS, {}) or {}).get("episodes", {}).get(str(n), {})
                                    if state.get("upload") == "running":
                                        upload_pcts[n] = float(pct)
                                        break
                except queue.Empty:
                    pass
                resized = console.size.height != last_height
                now = time.monotonic()
                pending_redraw = pending_redraw or changed or resized or (now - last_redraw >= 0.05)
                # Process output as it arrives; cap visible dashboard redraws at
                # 20 Hz. No HTTP/model health probes run in this render path.
                if pending_redraw and now - last_redraw >= 0.05:
                    telemetry = _telemetry.get_state() if _telemetry else {}
                    live.update(_dashboard(label, numbers, paths, lines, upload_pcts,
                                           extra_pct, log_scroll, current_episode,
                                           checklist_scroll, telemetry, llm_scroll), refresh=True)
                    last_height = console.size.height
                    last_redraw = now
                    pending_redraw = False
                if proc.poll() is not None:
                    ended = True
            rc = proc.wait()
            _restore_console_input(input_handle, old_input_mode)
        thread.join(timeout=2)
        elapsed = time.monotonic() - started
        file.write(f"[{datetime.now().isoformat(timespec='seconds')}] EXIT rc={rc} elapsed={elapsed:.1f}s\n")
        file.flush()
    console.print(f"[green][DONE][/] {label}: rc={rc}, elapsed {elapsed/60:.1f} min") if rc == 0 else \
        console.print(f"[red][FAIL][/] {label}: rc={rc}, log {log_path}")
    return rc, lines, auth_failure


def _reauth_retry(command: list[str], label: str, numbers: list[int] | None = None,
                  paths: list[Path] | None = None) -> int:
    rc, lines, auth_failure = run_live(command, label, numbers=numbers, paths=paths)
    if rc == 0 or not auth_failure:
        return rc
    console.print("[yellow][AUTH][/] Upload reported an authorization failure; issuing a fresh Split Node link now.")
    if not _reauth_split_node():
        return rc
    # A successful upload receipt is never uploaded a second time. Repair only
    # missing caption/announcement settlement before retrying this same work.
    for ep in paths or []:
        try:
            _repair_publication(ep)
        except Exception as exc:
            console.print(f"[red][FAIL][/] publication repair for {ep.name}: {exc}")
    rc, _, _ = run_live(command, f"{label} retry after Split Node re-auth", numbers=numbers, paths=paths)
    return rc


def _run_repair_command(command: list[str], label: str, ep: Path) -> None:
    rc, lines, auth_failure = run_live(command, label, paths=[ep])
    if rc and auth_failure:
        if _reauth_split_node():
            rc, _, _ = run_live(command, f"{label} retry after re-auth", paths=[ep])
    if rc:
        raise RuntimeError(f"{label} failed; last output: {' | '.join(lines[-4:])}")


def _repair_publication(ep: Path) -> bool:
    receipt_path = ep / "youtube_upload_result.json"
    receipt = _episode_upload_receipt(ep)
    if not receipt:
        return False
    video_id = str(receipt.get("video_id") or "")
    if not video_id:
        raise RuntimeError(f"{receipt_path.name} exists but has no video_id; refusing duplicate upload")
    if not receipt.get("caption_id"):
        if not _captions_ok(ep / "captions.srt"):
            rc, lines, auth = run_live([sys.executable, str(PY_DIR / "build_captions.py"), "--episode", str(ep)],
                                       f"Build missing captions for {ep.name}", paths=[ep])
            if rc:
                raise RuntimeError("caption build failed: " + " | ".join(lines[-4:]))
        _run_repair_command([sys.executable, str(ROOT / "tools" / "drs_attach_captions.py"),
                             "--episode", str(ep), "--video-id", video_id],
                            f"Attach missing captions for {ep.name}", ep)
        receipt = _episode_upload_receipt(ep) or {}
        if not receipt.get("caption_id"):
            raise RuntimeError("caption repair did not write caption_id into the episode receipt")
    if not receipt.get("thumbnail_set"):
        thumbnail = ep / "thumbnail_youtube.jpg"
        if not thumbnail.is_file():
            raise RuntimeError("uploaded video exists but its YouTube thumbnail file is missing")
        _run_repair_command([sys.executable, str(ROOT / "tools" / "drs_set_thumbnail.py"),
                             "--episode", str(ep), "--video-id", video_id],
                            f"Attach missing thumbnail for {ep.name}", ep)
        receipt = _episode_upload_receipt(ep) or {}
    if not _discord_receipt_ok(ep / "discord_announcement_result.json"):
        _run_repair_command([sys.executable, str(PY_DIR / "announce_discord.py"), "--episode", str(ep)],
                            f"Settle Discord announcement for {ep.name}", ep)
    ok, reason = _publication_ok(ep)
    if not ok:
        raise RuntimeError(reason)
    return True


def inspect_adhoc_episodes(root: Path = EPISODES) -> list[dict]:
    """Inspect only existing ADHOC_NN folders; never allocate a new episode.

    A public local YouTube receipt is the publication source of truth. A pending
    resumable upload is deliberately not treated as published: run_episode's
    uploader can settle that exact video ID without creating a duplicate.
    """
    rows = []
    if not root.is_dir():
        return rows
    for path in root.iterdir():
        match = re.fullmatch(r"ADHOC_(\d+)", path.name, re.I)
        if not match or not path.is_dir():
            continue
        transcripts = sorted(
            p for p in path.glob("story_*_transcript.txt")
            if re.fullmatch(r"story_\d+_transcript\.txt", p.name, re.I)
            and p.is_file() and p.stat().st_size > 0
            and p.read_text(encoding="utf-8", errors="replace").strip()
        )
        receipt = _episode_upload_receipt(path)
        published = bool(receipt and receipt.get("video_id")
                         and str(receipt.get("privacy", "")).casefold() == "public"
                         and receipt.get("caption_id") and receipt.get("thumbnail_set") is True
                         and _discord_receipt_ok(path / "discord_announcement_result.json")
                         and (_json(path / "shorts_completion.json", {}) or {}).get("status")
                             in ("complete", "no_eligible_stories", "skipped_by_operator"))
        if published:
            status, reason = "published", "verified local YouTube receipt is public"
        elif transcripts:
            status, reason = "eligible", f"{len(transcripts)} non-empty story transcript(s)"
        else:
            status, reason = "blocked", "no non-empty story_NN_transcript.txt found"
        rows.append({"path": path, "number": int(match.group(1)),
                     "status": status, "reason": reason,
                     "transcripts": transcripts})
    return sorted(rows, key=lambda row: (row["number"], row["path"].name.casefold()))


def adhoc_candidates(root: Path = EPISODES) -> list[Path]:
    return [row["path"] for row in inspect_adhoc_episodes(root)
            if row["status"] == "eligible"]


def select_next_adhoc(root: Path = EPISODES) -> Path | None:
    candidates = adhoc_candidates(root)
    return candidates[0] if candidates else None


def _next_adhoc_dir() -> Path:
    EPISODES.mkdir(parents=True, exist_ok=True)
    nums = []
    for path in EPISODES.glob("ADHOC_*"):
        match = re.match(r"ADHOC_(\d+)$", path.name, re.I)
        if match:
            nums.append(int(match.group(1)))
    return EPISODES / f"ADHOC_{(max(nums, default=0) + 1):06d}"


def _adhoc_resume(value: str) -> dict | None:
    match = re.match(r"^resume\s+([A-Za-z0-9_-]+)$", value.strip(), re.I)
    if not match:
        return None
    name = match.group(1)
    if not name.upper().startswith("ADHOC_") or Path(name).name != name:
        raise ValueError("Resume accepts only an ADHOC_* episode folder name.")
    ep = (EPISODES / name).resolve()
    if ep.parent != EPISODES.resolve() or not ep.is_dir():
        raise ValueError(f"ADHOC resume folder not found: {name}")
    manifest = _json(ep / "drs_start_manifest.json")
    if not isinstance(manifest, dict) or not isinstance(manifest.get("run_args"), list):
        raise ValueError(f"{name} has no valid DRS Start Menu manifest and cannot be safely resumed.")
    return {"episode_dir": ep, "run_args": [str(x) for x in manifest["run_args"]], "resume": True}


def _adhoc_spec(value: str) -> dict:
    resumed = _adhoc_resume(value)
    if resumed:
        return resumed
    ep = _next_adhoc_dir()
    raw = value.strip().strip("\"").strip()
    urls = [x.strip() for x in raw.split(",") if x.strip()]
    run_args: list[str] = []
    source_meta: dict = {}
    if urls and all(URL_RE.match(url) for url in urls):
        confession_modes = {"/r/confessions/" in url.casefold() for url in urls}
        if len(confession_modes) > 1:
            raise ValueError("Do not mix confession and standard Reddit post URLs in one ADHOC episode.")
        for url in dict.fromkeys(urls):
            run_args.extend(["--url", url])
        if confession_modes == {True}:
            run_args.append("--confession")
        source_meta = {"source_kind": "reddit_urls", "urls": list(dict.fromkeys(urls))}
    else:
        source = Path(raw).expanduser()
        if not source.is_file() or source.suffix.casefold() != ".txt":
            raise ValueError("Enter Reddit post URL(s), a local .txt story path, or RESUME ADHOC_XXXXXX.")
        original = _yes_no("Is this original Split Node fiction?", False)
        run_args.extend(["--source-file", str(source.resolve())])
        if original:
            title = _prompt("Original story title")
            if not title:
                raise ValueError("An original story needs a title.")
            run_args.extend(["--story-title", title, "--story-author", "SplitNodeOriginal",
                             "--story-subreddit", "nosleep", "--original-drgekoz"])
            source_meta = {"source_kind": "original_text", "source_file": str(source.resolve()), "title": title}
        else:
            title = _prompt("Story title")
            author = _prompt("Reddit author")
            subreddit = _prompt("Subreddit (without r/)")
            if not title or not author or not subreddit:
                raise ValueError("Local Reddit-story text requires title, author, and subreddit.")
            run_args.extend(["--story-title", title, "--story-author", author, "--story-subreddit", subreddit])
            if _yes_no("Is this a confession story?", False):
                run_args.append("--confession")
            source_meta = {"source_kind": "reddit_text", "source_file": str(source.resolve()),
                           "title": title, "author": author, "subreddit": subreddit}
    ep.mkdir(parents=True, exist_ok=False)
    _write_json_atomic(ep / "drs_start_manifest.json", {
        "schema_version": 1, "created_at": datetime.now().isoformat(timespec="seconds"),
        "episode_dir": str(ep), "run_args": run_args, "source": source_meta,
        "status": "in_progress",
    })
    return {"episode_dir": ep, "run_args": run_args, "resume": False}


def _collect_adhoc(count: int) -> list[dict]:
    specs = []
    for index in range(1, count + 1):
        while True:
            try:
                value = _prompt(
                    f"ADHOC episode {index}/{count}: Reddit URL(s), local .txt path, or RESUME ADHOC_XXXXXX"
                )
                if not value:
                    raise ValueError("A source is required.")
                spec = _adhoc_spec(value)
                specs.append(spec)
                break
            except ValueError as exc:
                console.print(f"[red][FAIL][/] {exc}")
    return specs


def _shorts_cards(episode_dirs: list[Path]) -> list[dict]:
    queue_file = SHORTS / "queue.json"
    queue_data = _json(queue_file, {}) or {}
    selected = {ep.resolve() for ep in episode_dirs}
    cards = [c for c in queue_data.get("cards", [])
             if isinstance(c, dict) and c.get("episode_dir") and
             Path(c["episode_dir"]).resolve() in selected]
    registry = _json(SHORTS / "uploaded_registry.json", {}) or {}
    uploaded = {str(row.get("card_id")) for row in registry.get("uploaded", []) if isinstance(row, dict)}
    return [c for c in cards if str(c.get("card_id")) not in uploaded]


def _verify_short(card_id: str) -> tuple[bool, str]:
    work = SHORTS / "work" / card_id
    receipt = _json(work / "upload_result.json", {}) or {}
    registry = _json(SHORTS / "uploaded_registry.json", {}) or {}
    row = next((x for x in registry.get("uploaded", []) if x.get("card_id") == card_id), None)
    if not receipt.get("video_id") or not row or row.get("video_id") != receipt.get("video_id"):
        return False, "short upload receipt/registry mismatch"
    return True, str(receipt.get("url") or row.get("url") or "uploaded")


def generate_shorts(episode_dirs: list[Path]) -> bool:
    args = [sys.executable, str(SHORTS_BUILDER)]
    for ep in episode_dirs:
        args.extend(["--episode-dir", str(ep)])
    rc, lines, auth = run_live(args, "Add selected episodes to Shorts queue", paths=episode_dirs)
    if rc and auth and _reauth_split_node():
        rc, lines, _ = run_live(args, "Retry selected Shorts queue after re-auth", paths=episode_dirs)
    if rc:
        console.print("[red][FAIL][/] Shorts queue build failed: " + " | ".join(lines[-6:]))
        return False
    cards = _shorts_cards(episode_dirs)
    if not cards:
        console.print("[yellow][INFO][/] No selected story currently meets the Shorts length/source gates.")
        return True
    all_ok = True
    for index, card in enumerate(cards, 1):
        card_id = str(card["card_id"])
        command = [sys.executable, str(SHORTS_RUNNER), "--card-id", card_id]
        rc, lines, auth = run_live(command, f"Shorts {index}/{len(cards)}: {card_id}", paths=episode_dirs)
        if rc and auth and _reauth_split_node():
            rc, lines, _ = run_live(command, f"Retry Shorts {card_id} after re-auth", paths=episode_dirs)
        if rc:
            console.print(f"[red][FAIL][/] {card_id}: {' | '.join(lines[-5:])}")
            all_ok = False
            continue
        ok, receipt = _verify_short(card_id)
        if not ok:
            console.print(f"[red][FAIL][/] {card_id}: {receipt}")
            all_ok = False
        else:
            console.print(f"[green][OK][/] {card_id} -> {receipt}")
    return all_ok


def run_adhoc(specs: list[dict], make_shorts: bool) -> int:
    successful: list[Path] = []
    failed = False
    for index, spec in enumerate(specs, 1):
        ep = Path(spec["episode_dir"]).resolve()
        if _episode_upload_receipt(ep):
            try:
                _repair_publication(ep)
                successful.append(ep)
                continue
            except Exception as exc:
                console.print(f"[red][FAIL][/] {ep.name} publication recovery: {exc}")
                failed = True
                continue
        command = [sys.executable, str(PY_DIR / "run_episode.py"), "--episode", str(ep),
                   *spec["run_args"], "--through", "shorts" if make_shorts else "publish"]
        if not make_shorts:
            command.append("--skip-shorts")
        rc, lines, auth = run_live(command, f"ADHOC episode {index}/{len(specs)}: {ep.name}", paths=[ep])
        if rc and auth and _reauth_split_node():
            # A generated/uploaded receipt is handled as settlement-only; the
            # episode pipeline is never replayed past a successful upload.
            if _episode_upload_receipt(ep):
                try:
                    _repair_publication(ep)
                    rc = 0
                except Exception as exc:
                    console.print(f"[red][FAIL][/] {ep.name} settlement: {exc}")
            else:
                rc, lines, _ = run_live(command, f"Retry {ep.name} after Split Node re-auth", paths=[ep])
        ok, message = _publication_ok(ep)
        if rc == 0 and ok:
            successful.append(ep)
            _write_json_atomic(ep / "drs_start_manifest.json", {
                **(_json(ep / "drs_start_manifest.json", {}) or {}), "status": "published",
                "verified_at": datetime.now().isoformat(timespec="seconds"),
            })
            console.print(f"[green][OK][/] {ep.name}: {message}")
        else:
            failed = True
            console.print(f"[red][FAIL][/] {ep.name}: {message if not ok else 'pipeline rc=' + str(rc)}")
            console.print(f"[dim]Resume with: RESUME {ep.name}[/]")
    if make_shorts:
        pending_shorts = []
        for ep in successful:
            try:
                settled = json.loads((ep / "shorts_completion.json").read_text(encoding="utf-8")).get("status") in ("complete", "no_eligible_stories")
            except Exception:
                settled = False
            if not settled:
                pending_shorts.append(ep)
        if pending_shorts and not generate_shorts(pending_shorts):
            failed = True
    return 1 if failed else 0


def run_adhoc_existing(ep: Path, make_shorts: bool, publish: bool = True) -> int:
    """Resume/generate exactly one existing ADHOC_NN transcript episode."""
    ep = ep.resolve()
    if ep.parent != EPISODES.resolve() or not re.fullmatch(r"ADHOC_\d+", ep.name, re.I):
        raise ValueError(f"Refusing non-ADHOC episode path: {ep}")
    if (ep / "youtube_upload_result.json").exists():
        if not publish:
            console.print(f"[yellow][SKIP][/] {ep.name} has an upload receipt; local review will not touch it.")
            return 0
        if not _repair_publication(ep):
            raise RuntimeError(f"{ep.name}: unreadable YouTube receipt; refusing a duplicate upload")
        if make_shorts:
            rc = _reauth_retry([sys.executable, str(PY_DIR / "run_episode.py"),
                                  "--episode", str(ep), "--only", "shorts"],
                                 f"Resume Shorts for {ep.name}", paths=[ep])
            return rc
        if not (ep / "shorts_completion.json").exists():
            _write_json_atomic(ep / "shorts_completion.json", {"episode": ep.name, "status": "skipped_by_operator"})
        return 0
    transcripts = [p for p in sorted(ep.glob("story_*_transcript.txt"))
                   if re.fullmatch(r"story_\d+_transcript\.txt", p.name, re.I)
                   and p.is_file() and p.read_text(encoding="utf-8", errors="replace").strip()]
    if not transcripts:
        raise RuntimeError(f"{ep.name} has no non-empty story_NN_transcript.txt; not starting a blank episode.")
    console.print(Panel(
        f"[bold]Existing ADHOC folder:[/] {ep}\n"
        f"[bold]Source script(s):[/] {', '.join(p.name for p in transcripts)}\n"
        "[dim]Resuming the canonical run_episode pipeline; no new source prompt or folder allocation.[/]",
        title="ADHOC source selected", border_style="cyan"))
    through = ("shorts" if make_shorts else "publish") if publish else "thumbnail"
    command = [sys.executable, str(PY_DIR / "run_episode.py"),
               "--episode", str(ep), "--through", through]
    if not make_shorts:
        command.append("--skip-shorts")
    rc, lines, auth = run_live(command, f"ADHOC resume/generation: {ep.name}", paths=[ep])
    if not publish:
        return rc
    if rc and auth and _reauth_split_node():
        if _episode_upload_receipt(ep):
            try:
                _repair_publication(ep)
                rc = 0
                if make_shorts:
                    rc = _reauth_retry([sys.executable, str(PY_DIR / "run_episode.py"),
                                        "--episode", str(ep), "--only", "shorts"],
                                       f"Resume Shorts for {ep.name}", paths=[ep])
            except Exception as exc:
                rc = 1
                console.print(Text(f"[FAIL] {ep.name} post-upload settlement: {exc}", style="red"))
        else:
            rc, lines, _ = run_live(command, f"Retry {ep.name} after Split Node re-auth", paths=[ep])
    if rc == 0 and _episode_all_stories_deleted(ep):
        console.print(f"[yellow][SKIP][/] {ep.name}: all Reddit stories were confirmed deleted; no upload or Shorts expected")
        return 0
    ok, message = _publication_ok(ep) if rc == 0 else (False, "pipeline returned " + str(rc))
    if not ok:
        console.print(f"[red][FAIL][/] {ep.name}: {message}")
        if lines:
            console.print("[dim]Last output: " + " | ".join(lines[-5:]) + "[/]")
        console.print(f"[dim]The episode folder and artifacts remain resumable: {ep}[/]")
        return 1
    console.print(f"[green][OK][/] {ep.name}: {message}")
    if not make_shorts and not (ep / "shorts_completion.json").exists():
        _write_json_atomic(ep / "shorts_completion.json", {"episode": ep.name, "status": "skipped_by_operator"})
    if make_shorts:
        try:
            shorts_done = json.loads((ep / "shorts_completion.json").read_text(encoding="utf-8")).get("status") in ("complete", "no_eligible_stories")
        except Exception:
            shorts_done = False
        if not shorts_done:
            raise RuntimeError(f"{ep.name}: Shorts stage returned but no completion receipt was written")
    return 0


def run_queue_mode(numbers: list[int], make_shorts: bool, publish: bool = True) -> int:
    if not publish:
        for number in numbers:
            ep = episode_dir(number)
            if (ep / "youtube_upload_result.json").exists():
                console.print(f"[yellow][SKIP][/] {ep.name} has an upload receipt; local review will not touch it.")
                continue
            rc, _, _ = run_live([sys.executable, str(PY_DIR / "run_queue.py"),
                                 "--episodes", str(number), "--through", "gpu"],
                                f"Render-only ep{number:03d}", numbers=[number])
            if rc:
                return rc
        return 0
    failed: list[tuple[int, str]] = []
    for index, number in enumerate(numbers, 1):
        ep = episode_dir(number)
        receipt_path = ep / "youtube_upload_result.json"
        receipt = _episode_upload_receipt(ep)
        if receipt_path.exists() and not receipt:
            raise RuntimeError(f"{ep.name}: unreadable YouTube receipt; refusing a duplicate upload")
        if receipt:
            # Settlement repair only; never upload an existing video again.
            try:
                _repair_publication(ep)
            except Exception as exc:
                failed.append((number, f"publication repair failed: {exc}"))
                console.print(f"[red][FAIL][/] ep{number:03d} publication repair: {exc}")
                break
            ok, message = _publication_ok(ep)
            if not ok:
                failed.append((number, message))
                console.print(f"[red][FAIL][/] ep{number:03d}: {message}")
                break
            console.print(f"[green][OK][/] ep{number:03d}: already published and verified")
        elif _episode_all_stories_deleted(ep):
            console.print(f"[yellow][SKIP][/] ep{number:03d}: all Reddit stories were confirmed deleted; no upload or Shorts expected")
            continue
        else:
            command = [sys.executable, str(PY_DIR / "run_queue.py"), "--episodes", str(number),
                       "--through", "upload"]
            if not make_shorts:
                command.append("--skip-shorts")
            plan = subprocess.run(command + ["--plan"], cwd=str(ROOT), capture_output=True,
                                  text=True, encoding="utf-8", errors="replace", timeout=60)
            if plan.returncode != 0:
                raise RuntimeError(f"Queue plan rejected for ep{number:03d}: {(plan.stderr or plan.stdout)[-1500:]}")
            console.print(Panel((plan.stdout or "Plan accepted.").strip(),
                                title=f"Episode {index}/{len(numbers)} execution plan", border_style="blue"))
            # The queue owns Shorts render and upload. Do not start a second
            # writer against the same Shorts queue and NVENC outputs.
            rc, runner_output, auth = run_live(
                command,
                f"Episode {index}/{len(numbers)}: ep{number:03d} production -> upload -> Discord",
                numbers=[number])
            if rc and auth and not (ep / "youtube_upload_result.json").exists() and _reauth_split_node():
                rc, runner_output, _ = run_live(
                    command, f"Resume ep{number:03d} after Split Node re-auth", numbers=[number])
            receipt = _episode_upload_receipt(ep)
            if receipt:
                try:
                    _repair_publication(ep)
                except Exception as exc:
                    failed.append((number, f"publication repair failed: {exc}"))
                    console.print(f"[red][FAIL][/] ep{number:03d} publication repair: {exc}")
                    break
                ok, message = _publication_ok(ep)
            elif _episode_all_stories_deleted(ep):
                console.print(f"[yellow][SKIP][/] ep{number:03d}: all Reddit stories were confirmed deleted; no upload or Shorts expected")
                continue
            elif rc:
                from drs_self_repair import redact
                fatal = next((line.strip() for line in reversed(runner_output)
                              if "[BLOCKED]" in line or "[QUEUE] FATAL:" in line), "")
                cause = next((line.strip() for line in reversed(runner_output)
                              if re.match(r"^[A-Za-z_.]*(?:Error|Exception|Expired):", line.strip())), "")
                evidence = " | ".join(redact(line)[:500] for line in (fatal, cause) if line)
                detail = f"; {evidence}" if evidence else ""
                ok, message = False, f"Pipeline blocked (rc={rc}); saved work is resumable{detail}"
            else:
                ok, message = _publication_ok(ep)
            if not ok:
                failed.append((number, message))
                console.print(f"[red][FAIL][/] ep{number:03d}: {message}")
                break
            console.print(f"[green][OK][/] ep{number:03d}: {message}")

        # If we entered with a parent receipt or repaired an interrupted
        # upload, use the queue's own resume path for Shorts and settlement.
        # It never re-uploads the parent when a valid receipt exists.
        import episode_queue
        if number in episode_queue.episodes_available():
            command = [sys.executable, str(PY_DIR / "run_queue.py"), "--episodes", str(number),
                       "--through", "upload"]
            if not make_shorts:
                command.append("--skip-shorts")
            rc, _, auth = run_live(command, f"Settle ep{number:03d} publication", numbers=[number])
            if rc and auth and _reauth_split_node():
                rc, _, _ = run_live(command, f"Retry ep{number:03d} settlement", numbers=[number])
            if rc:
                failed.append((number, "publication settlement or Shorts failed"))
                break

    if failed:
        console.print(Panel("\n".join(f"ep{n:03d}: {reason}" for n, reason in failed),
                            title="Incomplete; work remains resumable", border_style="red"))
        return 1
    return 0


def main() -> int:
    console.print(Panel.fit(
        "[bold cyan]DELETED REDDIT STORIES[/]\n[white]One resumable production controller | queue + ADHOC + upload + Discord + optional Shorts[/]",
        border_style="cyan"))
    try:
        total, available, states, orphans = queue_snapshot()
        console.print(f"[bold]Queue:[/] {len(total)} listed | [bold green]{len(available)} eligible/resumable[/]")
        if orphans:
            console.print("[yellow]Excluded orphaned in-progress folder(s): " + ", ".join(f"ep{n:03d}" for n in orphans) +
                          " (missing episode folder; not recreated).[/]")
        auto_queue = os.environ.get("DRS_AUTO_QUEUE", "0").strip().casefold() in {"1", "true", "yes"}
        if auto_queue:
            mode = "queue"
            console.print("[dim]Automatic mode: QUEUE[/]")
        else:
            mode = ""
            while not mode:
                try:
                    mode = parse_mode(_prompt("Episode mode: QUEUE (Enter) or ADHOC (A)?", "QUEUE"))
                except ValueError as exc:
                    console.print(f"[red][FAIL][/] {exc}")
        count = _ask_count(len(available) if mode == "queue" else 1)
        selected_numbers: list[int] = []
        selected_adhoc: Path | None = None
        if mode == "queue":
            selected_numbers = select_queue_count(available, count)
            console.print("[bold]Queue order:[/] " + " -> ".join(f"ep{n:03d} ({states[n]})" for n in selected_numbers))
        else:
            if count != 1:
                raise ValueError("ADHOC mode processes one episode per launch.")
            scan = inspect_adhoc_episodes()
            if not scan:
                raise RuntimeError("No existing ADHOC_(nn) episode folders were found.")
            for row in scan:
                if row["status"] == "published":
                    console.print(f"[dim][SKIP][/] {row['path'].name}: already public on YouTube ({row['reason']}).[/]")
                elif row["status"] == "blocked":
                    console.print(f"[yellow][SKIP][/] {row['path'].name}: {row['reason']}.")
                else:
                    console.print(f"[green][READY][/] {row['path'].name}: {row['reason']}.")
            selected_adhoc = select_next_adhoc()
            if selected_adhoc is None:
                raise RuntimeError("No unpublished ADHOC_(nn) folder has a non-empty story_NN_transcript.txt to resume.")
            console.print(f"[bold cyan]Selected the earliest eligible ADHOC episode:[/] {selected_adhoc.name}")
        publish = os.environ.get("DRS_ALLOW_UPLOAD", "").strip().casefold() in {"1", "true", "yes", "on"}
        if not auto_queue:
            publish = _yes_no("Publish to YouTube and announce on Discord? (No = local render only)")
        os.environ["DRS_ALLOW_UPLOAD"] = "1" if publish else "0"
        make_shorts = publish and _yes_no("Generate Shorts after the full episode?", True)
        if make_shorts and os.environ.get("DRS_SHORTS_RELATED_VIDEO", "1").casefold() not in {"0", "false", "no", "off"}:
            import importlib.util
            if not os.environ.get("DRS_HERMES_PYTHON") and importlib.util.find_spec("winpty") is None:
                console.print(Text(f'[WARN] New Shorts require pywinpty for Studio linking: "{sys.executable}" -m pip install pywinpty', style="yellow"))
        selected_episode_paths = ([episode_dir(number) for number in selected_numbers]
                                  if mode == "queue" else [selected_adhoc])
        preflight([p for p in selected_episode_paths if p is not None])
        if mode == "queue":
            return run_queue_mode(selected_numbers, make_shorts, publish=publish)
        assert selected_adhoc is not None
        return run_adhoc_existing(selected_adhoc, make_shorts, publish=publish)
    except KeyboardInterrupt:
        console.print("\n[yellow]Interrupted. Existing per-episode state/artifacts are retained for resume.[/]")
        return 130
    except Exception as exc:
        # Exception text may contain Rich-looking bracketed data. Keep it plain
        # so reporting the original error cannot itself raise MarkupError.
        detail = Text(f"{type(exc).__name__}: {exc}", style="bold red")
        console.print(Panel(detail, title="DRS launcher stopped safely", border_style="red"))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
