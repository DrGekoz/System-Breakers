"""Run the Deleted Reddit Stories queue sequentially, one episode task at a time.

Each episode completes its enabled prep, GPU/TTS/render, and upload stages before
work begins on the next episode. This prevents cross-episode Gemma/Higgs
contention and duplicate work across queue lanes while retaining resumable stages.

    python python/run_queue.py                     # every episode in the queue
    python python/run_queue.py --from 16 --to 33   # a window inside the queue
    python python/run_queue.py --episodes 16,17,18 --through gpu

`cache/Episode Queue.txt` decides WHICH episodes exist; with no --from/--to/--episodes
the runner takes the whole queue, so no launcher, task or watchdog needs to hardcode an
episode range that can go stale.

Exit code is non-zero if any lane reports a failure, so the caller can decide
whether to re-run (every stage is resumable).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
PY = ROOT / "python"
LOGS = ROOT / "logs"
STATUS = LOGS / "queue_status.json"
LOCK = LOGS / "queue.lock"
_PROCESS_LOCK = LOGS / "queue.guard"
_lock_handle = None
PYTHON = sys.executable


def _pid_alive(pid: int) -> bool:
    """True when `pid` is a live process (Windows, no psutil needed)."""
    if pid <= 0:
        return False
    import ctypes
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    STILL_ACTIVE = 259
    k = ctypes.windll.kernel32
    h = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return False
    try:
        code = ctypes.c_ulong()
        if not k.GetExitCodeProcess(h, ctypes.byref(code)):
            return False
        return code.value == STILL_ACTIVE
    finally:
        k.CloseHandle(h)


def _heal_episode_audio(number: int) -> None:
    """Drop truncated narration WAVs before a GPU lane starts.

    A hard kill (reboot, OOM, the watchdog twice in a row) leaves a partial WAV
    behind, and the resume path trusts whatever is on disk. ffprobe-verifying
    every per-paragraph clip and unlinking the ones that cannot be decoded means
    the batch simply regenerates them, instead of muxing a truncated clip into a
    60-minute episode. Stray `tmp*.txt` files (the text bodies curl uploads to
    the TTS server) are cleared for the same reason - a leftover body can be
    mistaken for real state.
    """
    ep = ROOT / "episodes" / f"episode_{number:03d}"
    para_root = ep / "tts_paragraphs"
    if not para_root.exists():
        return
    checked = removed = 0
    for wav in para_root.glob("*/*.wav"):
        checked += 1
        proc = subprocess.run([FFPROBE, "-v", "error", "-show_entries",
                               "format=duration", "-of", "csv=p=0", str(wav)],
                              capture_output=True, text=True)
        try:
            dur = float((proc.stdout or "").strip())
        except Exception:
            dur = 0.0
        if proc.returncode != 0 or dur <= 0.2:
            print(f"[QUEUE] ep{number:03d}: dropping unreadable narration clip {wav.name} ({dur}s)")
            wav.unlink(missing_ok=True)
            removed += 1
    for tmp in para_root.glob("*/tmp*.txt"):
        tmp.unlink(missing_ok=True)
    if removed:
        print(f"[QUEUE] ep{number:03d}: {removed}/{checked} narration clips will be regenerated")


def _preflight_sources() -> None:
    """Refuse to start a run when a pipeline module has an undefined name.

    `python -m py_compile` only catches syntax errors, and these pipelines are
    long-running: a NameError such as a missing `import hashlib` inside a
    rarely-hit helper used to surface ~10 minutes into a GPU lane, after the
    episode had already been marked failed. pyflakes spots an undefined name
    statically, so the whole run is rejected up front instead.

    Only `undefined name` findings are fatal. Anything else (unused imports,
    f-strings without placeholders) is reported but does not block.
    """
    try:
        import pyflakes  # noqa: F401
    except Exception:
        print("[QUEUE] pyflakes not installed; skipping the undefined-name preflight")
        return
    # Relative names keep the Windows command line short. Test fixtures are
    # not production dependencies and must not block a real episode launch.
    targets = sorted(p.name for p in PY.glob("*.py") if not p.name.startswith("test_"))
    if not targets:
        return
    proc = subprocess.run([sys.executable, "-m", "pyflakes", *targets], cwd=str(PY),
                          capture_output=True, text=True, encoding="utf-8", errors="replace")
    problems = [ln for ln in (proc.stdout or "").splitlines() if "undefined name" in ln]
    if problems:
        print("[QUEUE] FATAL: undefined names in the pipeline sources:")
        for ln in problems[:40]:
            print("   " + ln)
        raise SystemExit(2)
    other = len((proc.stdout or "").splitlines())
    print(f"[QUEUE] source preflight clean ({len(targets)} modules, {other} advisory notes)")


def _propagate_drs_llm() -> None:
    """Pin every child process to the selected DRS LLM and requested audio contract."""
    import drs_llm_config
    drs_llm_config.configure_drs_llm()
    # Standing hard gate for every current and future queue run: every synthesized
    # clip must be peak-normalized to 0 dBFS before it reaches the renderer.
    os.environ["DRS_TTS_NORMALIZE"] = "1"
    # The queue lane has no human in the loop, so the thumbnail phrase gate
    # accepts the deterministic `thumbnail_phrase_rules.coherent()` guard as
    # its review (the analysis rejects every phrase that fails that same rule
    # before it is written). Without this the whole prep lane fails closed on
    # "thumbnail phrase not reviewed" and no episode can be produced headlessly.
    os.environ.setdefault("DRS_THUMB_PHRASE_AUTOREVIEW", "1")


def acquire_lock() -> bool:
    """Serialize runner launches; write the existing watchdog PID receipt."""
    global _lock_handle
    LOGS.mkdir(parents=True, exist_ok=True)
    guard = _PROCESS_LOCK.open("a+b")
    try:
        guard.seek(0)
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(guard.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        guard.close()
        print(f"[QUEUE] could not acquire runner guard: {exc}", flush=True)
        return False
    try:
        # Honor live processes from an older launcher that predates the guard.
        try:
            pid = int(json.loads(LOCK.read_text(encoding="utf-8")).get("pid") or 0)
        except (OSError, ValueError, AttributeError, TypeError):
            pid = 0
        if pid and pid != os.getpid() and _pid_alive(pid):
            import psutil
            try:
                args = psutil.Process(pid).cmdline()
            except psutil.NoSuchProcess:
                args = []
            except psutil.AccessDenied:
                args = ["run_queue.py"]  # cannot safely classify the owner
            if any(Path(arg).name.casefold() == "run_queue.py" for arg in args):
                guard.close()
                print(f"[QUEUE] another runner is still live (PID {pid})", flush=True)
                return False
        tmp = LOCK.with_name(f"queue.{os.getpid()}.tmp")
        tmp.write_text(json.dumps({"pid": os.getpid(), "started": time.strftime("%Y-%m-%d %H:%M:%S")}),
                       encoding="utf-8")
        tmp.replace(LOCK)
    except BaseException:
        guard.close()
        raise
    _lock_handle = guard
    return True


def release_lock() -> None:
    global _lock_handle
    if _lock_handle is None:
        return
    try:
        data = json.loads(LOCK.read_text(encoding="utf-8"))
        if int(data.get("pid") or 0) == os.getpid():
            LOCK.unlink()
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    finally:
        _lock_handle.close()
        _lock_handle = None

sys.path.insert(0, str(PY))
from ffmpeg_tools import FFPROBE  # noqa: E402
import episode_queue  # noqa: E402
import episode_state  # noqa: E402

try:
    import ffmpeg_tools as _ft
except ImportError:  # script lives outside python/ (e.g. tools/)
    import os as _os, sys as _sys
    _sys.path.insert(0, _os.path.join(
        _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))), "python"))
    import ffmpeg_tools as _ft
from ffmpeg_tools import FFMPEG, FFPROBE

# Per-episode overrides that the queue file itself cannot express.
OVERRIDES_FILE = ROOT / "docs" / "queue_episode_overrides.json"


def overrides() -> dict:
    try:
        return json.loads(OVERRIDES_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def episode_dir(number: int) -> Path:
    return ROOT / "episodes" / f"episode_{number:03d}"


def run_episode_cmd(number: int, stages: list[str], force_package: bool = False) -> list[str]:
    """Build a `run_episode.py` invocation for one episode and stage list."""
    ep = episode_dir(number)
    ov = overrides().get(str(number), {})
    items = episode_queue.episode(number)
    cmd = [PYTHON, str(PY / "run_episode.py"), "--episode", str(ep)]
    # Confessions are scraped from r/confessions and need compassionate
    # packaging; regular community/submission stories keep the standard tone.
    if episode_queue.episode_type(number) == "confessions_scraped":
        cmd.append("--confession")
    fandom_items = [item for item in items
                    if item.get("source") == "creepypasta_fandom_wiki"
                    or item.get("video_type") == "creepypasta_fandom_wiki"]
    local = episode_queue.local_source(number)
    if fandom_items:
        # Fandom pages are not Reddit submissions: route them through the
        # dedicated MediaWiki ingestion path instead of passing them to the
        # Reddit post-ID extractor (which aborts on this queue item).
        if local or len(fandom_items) != 1 or len(items) != 1:
            raise RuntimeError(f"EP{number:03d}: Fandom source must be the episode's sole source")
        cmd += ["--fandom-url", fandom_items[0]["url"]]
    elif local:
        cmd += ["--source-file", local["local"],
                "--story-title", ov.get("story_title") or local["title"],
                "--story-author", ov.get("story_author") or local["author"],
                "--story-subreddit", ov.get("story_subreddit") or "TalesFromTheCreeps"]
        if ov.get("extended_outro"):
            cmd += ["--extended-outro"]
    else:
        for item in items:
            if item.get("url"):
                cmd += ["--url", item["url"]]
    if "publish" in stages and os.environ.get("DRS_ALLOW_UPLOAD", "0").casefold() not in {"1", "true", "yes", "on"}:
        raise RuntimeError("upload stage blocked: user explicitly stopped uploads; requires fresh explicit authorization")
    if force_package and "package" in stages:
        cmd.append("--force-package")
    # DRS_TTS_FORCE_REGEN is inherited by run_episode.py. Do not pass the
    # prepare_narrative_assets.py-only --force-tts flag to run_episode.py.
    for stage in stages:
        cmd += ["--only", stage]
    if "publish" in stages and "shorts" not in stages:
        cmd.append("--skip-shorts")
    return cmd



def run_cmd(cmd: list[str], log_path: Path) -> int:
    """Run one stage while teeing every child line to disk and the live console.

    The old stdout=fh redirection made the lane status visible but hid the real
    scraper/TTS/render/upload calls until someone opened an episode log.  Keeping
    the child's actual exit code and teeing its output gives the Start Menu
    dashboard a single truthful event stream without discarding the durable log.
    """
    log_path.parent.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    with log_path.open("a", encoding="utf-8", errors="replace") as fh:
        fh.write(f"\n===== [{time.strftime('%Y-%m-%d %H:%M:%S')}] {' '.join(map(str, cmd))}\n")
        fh.flush()
        started = time.monotonic()
        try:
            proc = subprocess.Popen(
                [str(x) for x in cmd], cwd=str(ROOT), env=env,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", bufsize=1)
            assert proc.stdout is not None
            for line in proc.stdout:
                fh.write(line)
                fh.flush()
                print(line, end="" if line.endswith("\n") else "\n", flush=True)
            rc = proc.wait()
        except Exception as exc:
            rc = 127
            message = f"[QUEUE CHILD ERROR] {type(exc).__name__}: {exc}\n"
            fh.write(message)
            fh.flush()
            print(message, end="", flush=True)
        elapsed = time.monotonic() - started
        fh.write(f"\n[QUEUE TIMING] rc={rc} elapsed_seconds={elapsed:.3f}\n")
        fh.flush()
        print(f"[QUEUE] {Path(str(cmd[1])).name if len(cmd) > 1 else cmd[0]} "
              f"rc={rc} elapsed={elapsed/60:.1f}m", flush=True)
    return rc


def run_cmd_retry(cmd: list[str], log_path: Path, attempts: int = 2,
                  delay_seconds: int = 20) -> int:
    """Retry only transient child-process failures; preserve final evidence."""
    rc = 1
    for attempt in range(1, attempts + 1):
        rc = run_cmd(cmd, log_path)
        if rc == 0:
            return 0
        if attempt < attempts:
            print(f"[QUEUE] transient failure rc={rc}; retry {attempt + 1}/{attempts} "
                  f"in {delay_seconds * attempt}s", flush=True)
            time.sleep(delay_seconds * attempt)
    return rc


def _all_deleted_record(number: int) -> dict | None:
    try:
        record = json.loads((episode_dir(number) / "episode_skip.json").read_text(encoding="utf-8"))
        if record.get("status") != "skipped_all_stories_deleted":
            return None
        previous_urls = sorted(str(x.get("url") or "") for x in record.get("deleted_sources", []))
        current_urls = sorted(str(url) for url in episode_queue.urls(number))
        if not current_urls or previous_urls != current_urls:
            return None
        return record
    except Exception:
        return None


def _has_youtube_receipt(number: int) -> bool:
    # A malformed receipt must still protect the episode from re-generation or
    # re-upload. Refuse it explicitly in the upload lane, not by file size.
    return (episode_dir(number) / "youtube_upload_result.json").is_file()


def _shorts_settled(number: int) -> bool:
    try:
        data = json.loads((episode_dir(number) / "shorts_completion.json").read_text(encoding="utf-8"))
        return data.get("status") in ("complete", "no_eligible_stories")
    except Exception:
        return False


SKIPPED_DELETED = "skipped_all_stories_deleted"


class QueueRunner:
    def __init__(self, numbers: list[int], prep_ahead: int, poll: float = 15.0,
                 force_package: bool = False, shorts_required: bool = True,
                 publish_enabled: bool = True):
        self.shorts_required = shorts_required
        self.publish_enabled = publish_enabled
        self.numbers = numbers
        self.prep_ahead = max(1, prep_ahead)
        self.poll = poll
        self.force_package = force_package
        self.lock = threading.Lock()
        self._website_lock = threading.Lock()
        self.state = {n: {"prep": "pending", "gpu": "pending", "upload": "pending",
                          "error": ""} for n in numbers}
        self.events: list[str] = []
        self.failures: list[str] = []
        self._website_status_dirty = threading.Event()
        self._prep_index = 0
        self._gpu_index = 0
        self._upload_index = 0
        self._restore()

    def _restore(self) -> None:
        """Resume lane positions and per-episode status from the previous run.

        Without this, every restart re-walks the queue from episode 13. The
        segments stage is genuinely resumable, so nothing is regenerated - but
        the assembled episode is re-normalised and re-concatenated (about 25
        minutes of ffmpeg for a 13-story timeline) purely because the runner had
        forgotten it was already finished. Lanes resume at the first episode
        that still has work, and completed episodes are skipped outright.
        """
        if not STATUS.exists():
            return
        try:
            prev = (json.loads(STATUS.read_text(encoding="utf-8")).get("episodes") or {})
        except Exception:
            return
        restored = 0
        for n in self.numbers:
            row = prev.get(str(n))
            if not isinstance(row, dict):
                continue
            for lane in ("prep", "gpu", "upload"):
                value = str(row.get(lane) or "")
                if value:
                    self.state[n][lane] = value
            if row.get("error"):
                self.state[n]["error"] = str(row["error"])
            restored += 1

        # Recover stale lane flags and missing local work instead of trusting a
        # persisted "running/done" status after its artifacts were removed or a
        # process died. Existing final renders/upload receipts remain untouched.
        for n in self.numbers:
            row = self.state[n]
            ep = ROOT / "episodes" / f"episode_{n:03d}"
            final = ep / f"{ep.name}_final.mp4"
            if row["prep"] == "running":
                row["prep"] = "pending"
            if row["gpu"] == "running":
                row["gpu"] = "pending"
            if row["upload"] in ("running", "held", "done"):
                row["upload"] = "pending"
            if not _has_youtube_receipt(n) and (row["gpu"] == "done" or final.is_file()):
                from resume_cache_audit import stage_current
                render_ok, _ = stage_current("segments", ep)
                sfx_ok, _ = stage_current("sfx-timeline", ep) if render_ok else (False, "")
                row["gpu"] = "done" if render_ok and sfx_ok else "pending"
            has_story_inputs = ep.is_dir() and any(ep.glob("story_*.json"))
            if row["prep"] == "done" and not has_story_inputs and not final.exists():
                row["prep"] = "pending"
                if row["upload"] != "done":
                    row["gpu"] = "pending"
                    row["upload"] = "pending"
                row["error"] = "prep status stale: episode artifacts absent"

        for n in self.numbers:
            deleted_record = _all_deleted_record(n)
            if not deleted_record and any(self.state[n].get(lane) == SKIPPED_DELETED
                                          for lane in ("prep", "gpu", "upload")):
                for lane in ("prep", "gpu", "upload"):
                    if self.state[n].get(lane) == SKIPPED_DELETED:
                        self.state[n][lane] = "pending"
                self.state[n]["error"] = "deleted-source skip expired because the queue sources changed"
            if _has_youtube_receipt(n):
                self.state[n].update(prep="done", gpu="done", upload="pending", error="")
            elif deleted_record:
                for lane in ("prep", "gpu", "upload"):
                    self.state[n][lane] = SKIPPED_DELETED
                self.state[n]["error"] = ""
                self.failures = [failure for failure in self.failures
                                 if not failure.startswith(f"ep{n:03d}/")]

        def first_open(lane: str) -> int:
            for i, n in enumerate(self.numbers):
                if self.state[n][lane] not in ("done", SKIPPED_DELETED):
                    return i
            return len(self.numbers)

        self._prep_index = first_open("prep")
        self._gpu_index = first_open("gpu")
        self._upload_index = first_open("upload")
        if restored:
            print(f"[QUEUE] resumed from {STATUS.name}: {restored} episode records, "
                  f"prep@{self._prep_index} gpu@{self._gpu_index} "
                  f"upload@{self._upload_index}", flush=True)

    # ------------------------------------------------------------------ state
    def set_state(self, number: int, lane: str, value: str, error: str = "") -> None:
        with self.lock:
            self.state[number][lane] = value
            if error:
                self.state[number]["error"] = error
                self.failures.append(f"ep{number:03d}/{lane}: {error}")
        self._write_status()
        # Keep the live Netlify queue's production status fresh without making
        # GitHub network calls for every lane transition. A daemon sync loop
        # publishes the latest snapshot on its next interval.
        self._website_status_dirty.set()
        stamp = time.strftime("%H:%M:%S")
        line = f"[{stamp}] ep{number:03d} {lane}: {value}" + (f" - {error}" if error else "")
        self.events.append(line)
        print(line, flush=True)

    def clear_failures(self, number: int) -> None:
        prefix = f"ep{number:03d}/"
        with self.lock:
            self.failures = [failure for failure in self.failures if not failure.startswith(prefix)]
            if number in self.state:
                self.state[number]["error"] = ""
        self._write_status()

    def _write_status(self) -> None:
        try:
            LOGS.mkdir(parents=True, exist_ok=True)
            STATUS.write_text(json.dumps(
                {"updated": time.strftime("%Y-%m-%d %H:%M:%S"), "episodes": self.state,
                 "indices": {"prep": self._prep_index, "gpu": self._gpu_index,
                             "upload": self._upload_index},
                 "events": self.events[-60:], "failures": self.failures},
                indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass

    def status(self, number: int, lane: str) -> str:
        with self.lock:
            return self.state[number][lane]

    # ------------------------------------------------------------------ lanes
    def prep_lane(self, stages: list[str], gated: bool = True,
                  start_position: int = 0, end_position: int | None = None) -> None:
        """Source -> packaging -> assets -> thumbnail (network/LM/remote Codex).

        A prep that fails is retried rather than abandoned. The failure
        that motivated this (ep024, 2026-10-06) was a GPU-card wait
        timeout: its scrape+package queued behind the previous episode's
        long `segments` render and hit the old 4h DEFAULT_WAIT_S. The
        card arbitration is correct (Gemma 4 + Higgs must not share the
        8 GB card), so the right response is to wait it out and retry,
        not to mark the episode permanently failed. Each attempt gets a
        cooldown so a hard failure (bad URL, missing source) still
        surfaces quickly instead of spinning.
        """
        max_attempts = 1  # typed retries live inside run_episode, not the whole prep lane
        end_position = len(self.numbers) if end_position is None else min(end_position, len(self.numbers))
        for position in range(start_position, end_position):
            number = self.numbers[position]
            if _has_youtube_receipt(number):
                for lane in ("prep", "gpu", "upload"):
                    if self.status(number, lane) != "done":
                        self.set_state(number, lane, "done")
                with self.lock:
                    self._prep_index = max(self._prep_index, position + 1)
                continue
            if _all_deleted_record(number):
                self.clear_failures(number)
                for lane in ("prep", "gpu", "upload"):
                    self.set_state(number, lane, SKIPPED_DELETED)
                with self.lock:
                    self._prep_index = max(self._prep_index, position + 1)
                continue
            if self.status(number, "prep") in ("done", SKIPPED_DELETED):
                with self.lock:
                    self._prep_index = max(self._prep_index, position + 1)
                continue
            attempt = 0
            while attempt < max_attempts:
                # Stay at most `prep_ahead` episodes ahead of the GPU lane
                # so the Gemma 4 calls do not fight the TTS for the GPU.
                while gated:
                    with self.lock:
                        gpu_pos = self._gpu_index
                    if position - gpu_pos <= self.prep_ahead:
                        break
                    time.sleep(self.poll)
                self.set_state(number, "prep", "running")
                # BUILD-STATE HARD RULE (Joe, 2026-10-11): the very
                # first thing that works on an episode stamps it
                # `building` in the registry - before any command
                # runs - so a repack can never rewrite an episode
                # that is mid-build.
                if episode_state.state(number) == episode_state.QUEUED:
                    episode_state.stamp_building(number, who=f"prep_lane")
                # Keep source/package work separate from thumbnail
                # generation. The former is network/CPU work; the latter
                # can invoke Gemma 4/Codex and must not be bundled.
                prep_cpu = [s for s in stages if s != "thumbnail"]
                prep_gpu = [s for s in stages if s == "thumbnail"]
                rc = 0
                if prep_cpu:
                    rc = run_cmd((run_episode_cmd(number, prep_cpu, True) if self.force_package else run_episode_cmd(number, prep_cpu)),
                                 LOGS / f"ep{number:03d}_queue.log")
                if rc == 0 and _all_deleted_record(number):
                    self.clear_failures(number)
                    for lane in ("prep", "gpu", "upload"):
                        self.set_state(number, lane, SKIPPED_DELETED)
                    print(f"[QUEUE] ep{number:03d} skipped: every scraped Reddit story was deleted", flush=True)
                    break
                if rc == 0 and prep_gpu:
                    rc = run_cmd((run_episode_cmd(number, prep_gpu, True) if self.force_package else run_episode_cmd(number, prep_gpu)),
                                 LOGS / f"ep{number:03d}_queue.log")
                if rc == 0:
                    if _all_deleted_record(number):
                        for lane in ("prep", "gpu", "upload"):
                            self.set_state(number, lane, SKIPPED_DELETED)
                        print(f"[QUEUE] ep{number:03d} skipped: every scraped Reddit story was deleted", flush=True)
                    else:
                        self.set_state(number, "prep", "done")
                    break
                attempt += 1
                if attempt < max_attempts:
                    # GPU-card timeouts clear once the holder finishes;
                    # back off and let the card free up before retrying.
                    self.set_state(number, "prep", "retry",
                                   f"attempt {attempt}/{max_attempts} exit {rc}")
                    time.sleep(60)
                else:
                    self.set_state(number, "prep", "failed",
                                   f"exit {rc} after {max_attempts} attempts")
            with self.lock:
                self._prep_index = max(self._prep_index, position + 1)

    def gpu_lane(self, stages: list[str], start_position: int = 0,
                 end_position: int | None = None) -> None:
        start = max(self._gpu_index, start_position)
        end_position = len(self.numbers) if end_position is None else min(end_position, len(self.numbers))
        for position in range(start, end_position):
            number = self.numbers[position]
            if position < start or self.status(number, "gpu") == "done":
                with self.lock:
                    self._gpu_index = max(self._gpu_index, position + 1)
                continue
            while self.status(number, "prep") not in ("done", "failed", SKIPPED_DELETED):
                time.sleep(self.poll)
            if self.status(number, "prep") == SKIPPED_DELETED or (
                    _all_deleted_record(number) and not _has_youtube_receipt(number)):
                self.set_state(number, "gpu", SKIPPED_DELETED)
                self.set_state(number, "upload", SKIPPED_DELETED)
            elif self.status(number, "prep") == "failed":
                self.set_state(number, "gpu", "skipped_prep_failed")
            else:
                self.set_state(number, "gpu", "running")
                # BUILD-STATE HARD RULE (Joe, 2026-10-11): stamp
                # `building` before the render starts, even when
                # the prep lane did not run (direct gpu invocation).
                if episode_state.state(number) == episode_state.QUEUED:
                    episode_state.stamp_building(number, who="gpu_lane")
                _heal_episode_audio(number)
                rc = run_cmd_retry((run_episode_cmd(number, stages, True) if self.force_package else run_episode_cmd(number, stages)),
                                   LOGS / f"ep{number:03d}_queue.log", attempts=1)
                if rc != 0:
                    self.set_state(number, "gpu", "failed", f"exit {rc} after stage-local recovery; see episode log")
                else:
                    self.set_state(number, "gpu", "done")
            with self.lock:
                self._gpu_index = min(position + 1, len(self.numbers) - 1)

    def upload_lane(self, stages: list[str], upload_from: int = 0,
                    start_position: int = 0, end_position: int | None = None) -> None:
        """Publish finished episodes, and keep checking until the queue settles.

        This used to be a SINGLE pass that read each episode's gpu status once.
        Two failures followed, and together they silently dropped a finished
        episode:

          * A stale `failed` left on disk from an earlier run made the lane skip
            an episode its gpu lane was retrying at that very second. Ep 15 was
            marked `skipped_gpu_not_done` at 17:54:51 - the same second its gpu
            lane set that episode to `running`.
          * The pass never repeated, so when ep 15's render genuinely completed
            at 18:59:08 there was nothing left to notice it. Rendered, never
            published.

        Now the lane loops until every episode holds a settled upload state, and
        it reconsiders an episode whose gpu status has since become `done`.
        """
        settled = ("done", "held", SKIPPED_DELETED)
        end_position = len(self.numbers) if end_position is None else min(end_position, len(self.numbers))
        selected_numbers = self.numbers[start_position:end_position]
        attempts: dict[int, int] = {}
        while True:
            waiting = 0
            for number in selected_numbers:
                if self.status(number, "upload") in settled:
                    continue
                # Idempotency guard: a publish command can return non-zero after
                # YouTube/Discord already accepted the work. Never retry a known
                # successful upload and create duplicate announcements.
                ep = episode_dir(number)
                upload_result = ep / "youtube_upload_result.json"
                if upload_result.is_file():
                    try:
                        receipt = json.loads(upload_result.read_text(encoding="utf-8"))
                    except (OSError, ValueError):
                        receipt = None
                    if not isinstance(receipt, dict) or not receipt.get("video_id"):
                        self.set_state(number, "upload", "failed", "invalid existing YouTube receipt; refusing duplicate upload")
                        continue
                    remaining_stages = [s for s in stages if s != "publish" and
                                        not (s == "shorts" and _shorts_settled(number))]
                    if remaining_stages:
                        self.set_state(number, "upload", "running", "resuming post-publish stages")
                        rc = run_cmd_retry((run_episode_cmd(number, remaining_stages, True) if self.force_package else run_episode_cmd(number, remaining_stages)),
                                           LOGS / f"ep{number:03d}_queue.log", attempts=2,
                                           delay_seconds=30)
                        if rc != 0:
                            self.set_state(number, "upload", "failed", f"post-publish stages exit {rc}")
                            continue
                    if self._settle_publication(number):
                        self.set_state(number, "upload", "done", "upload receipt + post-publish stages settled")
                    continue
                gpu = self.status(number, "gpu")
                if gpu in ("", "pending", "running"):
                    waiting += 1
                    continue
                if gpu != "done":
                    if self.status(number, "upload") != "skipped_gpu_not_done":
                        self.set_state(number, "upload", "skipped_gpu_not_done")
                    continue
                if upload_from and number < upload_from:
                    # First-run safety: render everything, publish nothing until
                    # the first episode of a new format has been looked at.
                    self.set_state(number, "upload", "held")
                    continue
                if attempts.get(number, 0) >= 2:
                    self.set_state(number, "upload", "failed", "retries exhausted")
                    continue
                attempts[number] = attempts.get(number, 0) + 1
                self.clear_failures(number)
                self.set_state(number, "upload", "running")
                rc = run_cmd_retry((run_episode_cmd(number, stages, True) if self.force_package else run_episode_cmd(number, stages)),
                                   LOGS / f"ep{number:03d}_queue.log", attempts=2,
                                   delay_seconds=30)
                if rc != 0:
                    self.set_state(number, "upload", "failed", f"exit {rc}")
                elif self._settle_publication(number):
                    self.set_state(number, "upload", "done")
            with self.lock:
                self._upload_index = len(self.numbers) - 1
            if not waiting:
                break
            time.sleep(self.poll)

    def _settle_publication(self, number: int) -> bool:
        try:
            self._maybe_publish(number)
        except Exception as exc:
            self.set_state(number, "upload", "failed", f"publication settlement: {exc}")
            return False
        return True

    def _maybe_publish(self, number: int) -> None:
        """Stamp `published` once upload AND announcement both settled.

        The upload receipt is the gate; the announcement result file
        (written by the announce stage inside the upload command)
        confirms the Discord side. Either missing file keeps the
        episode `building` - exactly the ep27 situation where the
        video is up but the announcement has not settled.
        """
        ep = episode_dir(number)
        try:
            upload = json.loads((ep / "youtube_upload_result.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RuntimeError("missing or unreadable YouTube upload receipt") from exc
        if not isinstance(upload, dict):
            raise RuntimeError("malformed YouTube upload receipt")
        playlist = upload.get("playlist") or {}
        if (not upload.get("video_id") or upload.get("privacy") != "public"
                or upload.get("title_verified") is not True
                or upload.get("thumbnail_set") is not True or not upload.get("caption_id")
                or not (playlist.get("added") or playlist.get("reason") == "already in playlist")):
            raise RuntimeError("YouTube receipt incomplete; settle the existing upload")
        try:
            announce_data = json.loads((ep / "discord_announcement_result.json").read_text(encoding="utf-8"))
            receipts = announce_data.get("receipts") or []
            announcement_ok = bool(receipts) and all(
                isinstance(row, dict) and row.get("ok") is True and bool(row.get("message_id"))
                for row in receipts)
        except Exception:
            announcement_ok = False
        if not announcement_ok:
            raise RuntimeError("Discord announcement receipts incomplete")
        if self.shorts_required and not _shorts_settled(number):
            raise RuntimeError("Shorts stage pending or incomplete")

        # Export a snapshot without this episode, read it back from GitHub,
        # then remove only this block from the canonical local source queue.
        # If sync fails, the local queue entry and upload receipts are intact.
        with self._website_lock:
            self._sync_publication(number, str(upload["video_id"]))

    def _sync_publication(self, number: int, video_id: str) -> None:
        sync = [PYTHON, str(ROOT / "tools" / "queue_repo_sync.py")]
        admin = [PYTHON, str(PY / "queue_admin.py")]

        def checked(label: str, command: list[str]) -> None:
            result = subprocess.run(command, cwd=str(ROOT), capture_output=True,
                                    text=True, encoding="utf-8", errors="replace", timeout=300)
            if result.returncode:
                raise RuntimeError(f"{label} exit {result.returncode}: {(result.stderr or result.stdout)[-700:]}")
            print(f"[WEB-QUEUE] {label}: {' '.join(result.stdout.split())[-250:]}", flush=True)

        checked("YouTube ledger", [PYTHON, str(PY / "published_stories.py"), "--build"])
        checked("published log", [*admin, "sync", "--apply"])
        checked("queue repo pull", [*sync, "pull"])
        checked("website export", [PYTHON, str(PY / "queue_web_export.py"),
                                   "--settling-episode", str(number), "--video-id", video_id])
        for attempt in range(1, 4):
            try:
                checked("GitHub push", [*sync, "push", f"episode {number:03d} published - queue + ledger update"])
                checked("GitHub read-back", [*sync, "verify"])
                break
            except (RuntimeError, subprocess.TimeoutExpired) as exc:
                if attempt == 3:
                    raise
                print(f"[WEB-QUEUE] settlement attempt {attempt}/3: {exc}", flush=True)
                time.sleep(10 * attempt)
        checked("queue purge", [*admin, "purge-published", "--episode", str(number), "--apply"])
        episode_state.stamp_published(number, who="upload_lane")
        print(f"[BUILD-STATE] ep{number:03d} -> published; GitHub queue and ledger read back", flush=True)

    # ------------------------------------------------- web submission ingest
    def submission_ingest_loop(self, stop: threading.Event,
                               interval: int = 900) -> None:
        """Continuously pull web submissions into the queue.

        The site's Submit Story form writes to submissions.json
        in the drs-story-queue repo (Netlify function). This loop
        pulls the repo, runs the ingest worker (which verifies
        each post against Arctic Shift and repacks the queue with
        all queue rules), then pushes the updated queue back.
        Runs in the background so submissions are picked up
        without a manual step or a service restart. Idempotent:
        ingest_web_submissions only processes `pending` records.
        """
        while not stop.wait(interval):
            try:
                with self._website_lock:
                    print("[WEB-SUBMISSIONS] checking for new submissions ...",
                          flush=True)
                    pull = subprocess.run(
                        [PYTHON, str(ROOT / "tools" / "queue_repo_sync.py"), "pull"],
                        cwd=str(ROOT), capture_output=True, text=True, timeout=300,
                        check=False)
                    if pull.stdout:
                        print("[WEB-SUBMISSIONS] " + " ".join(pull.stdout.split())[:300],
                              flush=True)
                    ing = subprocess.run(
                        [PYTHON, str(ROOT / "tools" / "ingest_web_submissions.py")],
                        cwd=str(ROOT), capture_output=True, text=True, timeout=900,
                        check=False)
                    out = " ".join((ing.stdout or "").split())
                    if out:
                        print("[WEB-SUBMISSIONS] ingest: " + out[:400], flush=True)
                    if ing.returncode != 0:
                        err = " ".join((ing.stderr or "").split())
                        print(f"[WEB-SUBMISSIONS] ingest exit {ing.returncode}: "
                              f"{err[:300]}", flush=True)
                        continue
                    subprocess.run(
                        [PYTHON, str(ROOT / "tools" / "queue_repo_sync.py"),
                         "push", "web submissions ingested - queue update"],
                        cwd=str(ROOT), capture_output=True, text=True, timeout=300,
                        check=False)
            except Exception as exc:
                print(f"[WEB-SUBMISSIONS] loop error: {str(exc)[:200]}",
                      flush=True)

    def website_status_sync_loop(self, stop: threading.Event) -> None:
        """Publish coalesced queue/lane snapshots to the site repo periodically."""
        self._website_status_dirty.set()
        while not stop.is_set():
            if not self._website_status_dirty.wait(timeout=60):
                continue
            if stop.is_set():
                break
            self._website_status_dirty.clear()
            try:
                with self._website_lock:
                    subprocess.run([PYTHON, str(PY / "queue_web_export.py")], cwd=str(ROOT),
                                   capture_output=True, text=True, timeout=180, check=True)
                    result = subprocess.run(
                        [PYTHON, str(ROOT / "tools" / "queue_repo_sync.py"), "push",
                         "live DRS production status update"], cwd=str(ROOT),
                        capture_output=True, text=True, timeout=300, check=False)
                    if result.returncode == 0:
                        print("[WEB-QUEUE] live production status synced to GitHub for Netlify", flush=True)
                    else:
                        print(f"[WEB-QUEUE] status push failed rc={result.returncode}: "
                              f"{(result.stderr or result.stdout)[-300:]}", flush=True)
            except Exception as exc:
                print(f"[WEB-QUEUE] status sync failed: {type(exc).__name__}: {str(exc)[:240]}", flush=True)

    # ------------------------------------------------------------------- main
    def start(self, gpu_stages: list[str], prep_stages: list[str],
              upload_stages: list[str], upload_from: int = 0) -> int:
        threads = []
        website_sync_stop = threading.Event()
        threads.append(threading.Thread(target=self.website_status_sync_loop,
                                        args=(website_sync_stop,),
                                        name="website-status", daemon=True))
        # Background web-submission ingest: pulls new Submit Story
        # form entries from the drs-story-queue repo into the queue
        # every 15 minutes, verified against Arctic Shift.
        ingest_stop = threading.Event()
        threads.append(threading.Thread(target=self.submission_ingest_loop,
                                        args=(ingest_stop,),
                                        name="web-submissions", daemon=True))
        # These are bookkeeping/ingest daemons only; production episode stages
        # below remain strictly sequential.
        if not self.publish_enabled:
            threads.clear()  # local review must not push status or ingest submissions
        for t in threads:
            t.start()
        # DRS is deliberately single-task: prep, GPU/TTS/render, and upload
        # must not overlap across episodes. In particular, prep may invoke Gemma
        # while the GPU lane is using Higgs, and the GPU lock cannot serialize
        # those separate child processes. Run each lane synchronously per episode
        # in numeric queue order; each stage retains its own resource lock.
        for position, number in enumerate(self.numbers):
            if prep_stages and self.status(number, "prep") not in ("done", SKIPPED_DELETED):
                self.prep_lane(prep_stages, gated=False, start_position=position, end_position=position + 1)
            if gpu_stages and self.status(number, "gpu") not in ("done", SKIPPED_DELETED):
                self.gpu_lane(gpu_stages, start_position=position, end_position=position + 1)
            if upload_stages and (self.status(number, "upload") not in ("done", SKIPPED_DELETED)
                                  or ("shorts" in upload_stages and not _shorts_settled(number))):
                self.upload_lane(upload_stages, upload_from=upload_from,
                                 start_position=position, end_position=position + 1)
        # Housekeeping workers are daemons; never join them unbounded or they
        # can retain the queue lock indefinitely after success or failure.
        ingest_stop.set()
        website_sync_stop.set()
        self._website_status_dirty.set()
        for t in threads:
            if t.name == "website-status":
                t.join(timeout=3)
        print("\n===== queue summary =====")
        for number in self.numbers:
            row = self.state[number]
            print(f"ep{number:03d}  prep={row['prep']:<18} gpu={row['gpu']:<18} "
                  f"upload={row['upload']}" + (f"  {row['error']}" if row["error"] else ""))
        if self.failures:
            print("\nFAILURES:")
            for f in self.failures:
                print("  " + f)
            return 1
        return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="start", type=int, default=None,
                    help="first episode (default: the first episode in the queue)")
    ap.add_argument("--to", dest="end", type=int, default=None,
                    help="last episode (default: the last episode in the queue)")
    ap.add_argument("--episodes", type=str, default="",
                    help="explicit comma-separated episode numbers (overrides --from/--to)")
    ap.add_argument("--through", default="upload", choices=["prep", "gpu", "upload"])
    ap.add_argument("--prep-ahead", type=int, default=2,
                    help="how many episodes the prep lane may run ahead of the GPU lane")
    ap.add_argument("--upload-from", type=int, default=0,
                    help="do not publish episodes below this number (render only). "
                         "Use while the first episode of a new format is being reviewed.")
    ap.add_argument("--skip-shorts", action="store_true",
                    help="publish the full episode but omit the Shorts stage")
    ap.add_argument("--force-package", action="store_true",
                    help="regenerate packaging and title even when cached outputs exist")
    ap.add_argument("--status", action="store_true", help="print the last status and exit")
    ap.add_argument("--plan", action="store_true",
                    help="print the episode set the queue resolves to and exit")
    args = ap.parse_args()

    if args.status:
        print(STATUS.read_text(encoding="utf-8") if STATUS.exists() else "no status yet")
        return 0

    available = set(episode_queue.episodes_available())
    if args.episodes:
        numbers = [int(x) for x in args.episodes.split(",") if x.strip()]
    elif args.start is None and args.end is None:
        # no window given - the queue defines the set
        numbers = sorted(available)
    else:
        lo = args.start if args.start is not None else min(available, default=0)
        hi = args.end if args.end is not None else max(available, default=0)
        numbers = [n for n in range(lo, hi + 1) if n in available]
    missing = [n for n in numbers if n not in available]
    if missing:
        raise SystemExit(f"episode(s) not present in the queue: {missing}")
    if not numbers:
        raise SystemExit("no episodes selected - cache/Episode Queue.txt is empty")

    if args.plan:
        print(f"queue resolves to {len(numbers)} episode(s): "
              + ", ".join(f"EP{n}" for n in numbers))
        for n in numbers:
            items = episode_queue.episode(n)
            words = sum(i.get("words", 0) for i in items)
            print(f"  EP{n:03d}  {len(items)} stories  {words:>7,} words  "
                  f"~{words * 0.4 / 60:.1f} min narration")
        return 0

    if not acquire_lock():
        return 3
    try:
        print("[QUEUE] launch accepted; checking DRS model config and Python sources", flush=True)
        _propagate_drs_llm()
        _preflight_sources()
        print("[QUEUE] preflight complete; starting selected episode stages", flush=True)
        return _run(args, numbers)
    finally:
        release_lock()


def _run(args, numbers) -> int:
    lanes = {
        # prep is deliberately GPU-free: source ingest, packaging and the
        # thumbnail (remote Codex). It must NOT include `prepare` - that
        # synthesises intro/outro/transition audio and therefore needs the card.
        # Everything the GPU lane needs is sequenced inside `segments`:
        # narrative TTS -> story/comment TTS -> story manifest + cards ->
        # Synctoon segments -> titles -> assembly.
        # `sfx-timeline` is ffmpeg-only (no card, no LLM, no TTS) but runs
        # in the gpu lane's thread so it lands after `segments` and before
        # `publish` - the standalone SFX-timeline artifact + receipt
        # (Joe, 2026-10-11).
        "prep": ["scrape", "package", "thumbnail"],
        "gpu": ["sound", "segments", "sfx-timeline"],
        # `shorts` runs only after publish has verified the full-video upload
        # and both Discord receipts. Existing upload receipts still resume
        # this post-publish stage without re-uploading the long-form video.
        "upload": ["publish"] if args.skip_shorts else ["publish", "shorts"],
    }
    print(f"queue: {numbers[0]}..{numbers[-1]} ({len(numbers)} episodes), "
          f"through={args.through}, prep_ahead={args.prep_ahead}")
    publish_enabled = args.through == "upload" and os.environ.get("DRS_ALLOW_UPLOAD", "0").strip().casefold() in {"1", "true", "yes", "on"}
    if args.through == "upload" and not publish_enabled:
        print("[QUEUE] Upload is not authorized. Select local render or explicitly authorize publication.", flush=True)
        return 2
    runner = QueueRunner(numbers, args.prep_ahead, force_package=args.force_package,
                         shorts_required=not args.skip_shorts, publish_enabled=publish_enabled)
    return runner.start(
        gpu_stages=lanes["gpu"] if args.through in ("gpu", "upload") else [],
        prep_stages=lanes["prep"],
        upload_stages=lanes["upload"] if args.through == "upload" else [],
        upload_from=args.upload_from)


if __name__ == "__main__":
    raise SystemExit(main())
