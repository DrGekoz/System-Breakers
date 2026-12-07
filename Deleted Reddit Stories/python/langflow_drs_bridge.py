"""Langflow control bridge for the existing, resumable DRS production runner.

This module deliberately does not reimplement episode production. Read-only
requests inspect the canonical queue/state; explicit confirmed run requests
launch the existing drs_start_menu.py controller, which delegates to the
canonical queue/episode runners and their artifact/receipt gates.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
PY_DIR = ROOT / "python"
SYSTEM_ROOT = ROOT.parent
EPISODES_DIR = ROOT / "episodes"
LOG_DIR = ROOT / "logs" / "langflow"
JOB_FILE = LOG_DIR / "current_run.json"
LOCK_FILE = LOG_DIR / "controller.lock"
LOG_FILE = LOG_DIR / "current_run.log"
QUEUE_STATUS_FILE = ROOT / "logs" / "queue_status.json"
OAUTH_URL_FILE = SYSTEM_ROOT / "drs_langflow_oauth_url.txt"
OAUTH_CODE_FILE = SYSTEM_ROOT / "drs_langflow_oauth_code.txt"
RUNNER_PYTHON = Path("C:/Users/josep/AppData/Local/Programs/Python/Python311/python.exe")
_ALLOWED_ACTIONS = {"status", "plan", "progress", "resume_current", "resume_queue"}
_AUTH_MARKER = re.compile(r"authorization required|invalid_grant|\[auth_required\]", re.I)
_SECRET_RE = re.compile(
    r"(?i)(access_token|refresh_token|client_secret|bot_token|api_key)([=: ]+)\S+"
)


def parse_request(value: Any) -> dict[str, Any]:
    """Parse a strict JSON control request; never interpret arbitrary text as code."""
    if isinstance(value, dict):
        payload = dict(value)
    else:
        raw = getattr(value, "text", value)
        if not isinstance(raw, str):
            raise ValueError("Request must be a JSON object or JSON text.")
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise ValueError('Send JSON such as {"action":"status"}.') from exc
    if not isinstance(payload, dict):
        raise ValueError("Request must be a JSON object.")
    unknown = set(payload) - {"action", "confirm"}
    if unknown:
        raise ValueError("Unsupported request fields: " + ", ".join(sorted(unknown)))
    action = str(payload.get("action", "status")).strip().casefold()
    if action not in _ALLOWED_ACTIONS:
        raise ValueError(f"Unsupported action {action!r}; allowed: {', '.join(sorted(_ALLOWED_ACTIONS))}.")
    confirm = payload.get("confirm", False)
    if not isinstance(confirm, bool):
        raise ValueError("confirm must be a JSON boolean.")
    return {"action": action, "confirm": confirm}


def eligible_queue_numbers(
    numbers: list[int],
    states: dict[int, str],
    episode_dirs: dict[int, bool],
    upload_receipts: dict[int, bool],
) -> list[int]:
    """Mirror the DRS Start Menu candidate rules without its stale-state writes."""
    eligible: list[int] = []
    for number in sorted({int(n) for n in numbers}):
        status = str(states.get(number, "queued") or "queued").strip().casefold()
        uploaded = bool(upload_receipts.get(number, False))
        if status in {"published", "uploaded"}:
            continue
        if status in {"building", "in_progress", "in progress"} and not episode_dirs.get(number, False):
            continue
        if uploaded and status not in {"building", "in_progress", "in progress"}:
            continue
        eligible.append(number)
    return eligible


def build_runner_environment(base_env: dict[str, str], episode_count: int) -> dict[str, str]:
    """Return the canonical unattended Start Menu settings for an explicit run."""
    count = int(episode_count)
    if count < 1:
        raise ValueError("episode_count must be a positive integer.")
    env = dict(base_env)
    env.update({
        "DRS_AUTO_QUEUE": "1",
        "DRS_AUTO_COUNT": str(count),
        "DRS_AUTO_SHORTS": "1",
        "DRS_ALLOW_UPLOAD": "1",
        "DRS_SYNCTOON_EFFECT_BACKEND": "ffmpeg_cache",
        "DRS_PROGRAMMATIC_RESUME_CACHE": "1",
        "DRS_VERBOSE_NARRATIVE_JSON": "0",
        "DRS_DISABLE_THUMBNAIL_STORY_HOOK": "1",
        "DRS_MUSIC_ALLOW_VALID_RESUME": "0",
        "YOUTUBE_REAUTH_WAIT_FOR_FILE": "1",
        "YOUTUBE_REAUTH_CODE_FILE": str(OAUTH_CODE_FILE),
        "YOUTUBE_REAUTH_URL_FILE": str(OAUTH_URL_FILE),
    })
    return env


def _read_json(path: Path, default: Any) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default


def _write_json_atomic(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + f".{os.getpid()}.tmp")
    temp.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(temp, path)


def _queue_snapshot() -> dict[str, Any]:
    if str(PY_DIR) not in sys.path:
        sys.path.insert(0, str(PY_DIR))
    import episode_queue
    import episode_state

    queue = episode_queue.load()
    numbers = sorted(int(n) for n in queue)
    states = {n: str(episode_state.state(n) or "queued") for n in numbers}
    dirs = {n: (EPISODES_DIR / f"episode_{n:03d}").is_dir() for n in numbers}
    receipts = {n: (EPISODES_DIR / f"episode_{n:03d}" / "youtube_upload_result.json").is_file()
                for n in numbers}
    eligible = eligible_queue_numbers(numbers, states, dirs, receipts)
    rows = []
    for n in numbers:
        episode_dir = EPISODES_DIR / f"episode_{n:03d}"
        progress = _read_json(episode_dir / "master_pipeline_progress.json", {})
        upload = _read_json(episode_dir / "youtube_upload_result.json", {})
        rows.append({
            "episode": n,
            "state": states[n],
            "episode_folder_exists": dirs[n],
            "upload_receipt_exists": receipts[n],
            "video_url": upload.get("url") or (f"https://youtu.be/{upload['video_id']}" if upload.get("video_id") else None),
            "stage": progress.get("stage"),
            "progress_percent": progress.get("percent"),
        })
    return {"queue_count": len(numbers), "eligible_episode_numbers": eligible, "episodes": rows}


def _active_drs_processes() -> list[dict[str, Any]]:
    try:
        import psutil
    except ImportError:
        return []
    targets = {"run_queue.py", "run_episode.py", "drs_start_menu.py", "upload_episode_canonical.py",
               "master_episode_pipeline.py"}
    active = []
    this_pid = os.getpid()
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            pid = int(proc.info.get("pid") or 0)
            if pid == this_pid:
                continue
            argv = proc.info.get("cmdline") or []
            matched = [Path(str(arg).replace("\\", "/")).name for arg in argv]
            if not targets.intersection(matched):
                continue
            joined = " ".join(str(arg) for arg in argv).replace("\\", "/")
            if str(ROOT).replace("\\", "/").casefold() not in joined.casefold():
                continue
            active.append({"pid": pid, "name": proc.info.get("name"), "command": " ".join(argv)[:300]})
        except (psutil.NoSuchProcess, psutil.AccessDenied, TypeError, ValueError):
            continue
    return active


def _job_state() -> dict[str, Any] | None:
    job = _read_json(JOB_FILE, None)
    if not isinstance(job, dict):
        return None
    pid = int(job.get("pid") or 0)
    alive_pids = {int(item["pid"]) for item in _active_drs_processes()}
    alive = bool(pid and pid in alive_pids)
    job["process_alive"] = alive
    if not alive and job.get("status") == "running":
        job["status"] = "process_exited_check_receipts"
        job["checked_at"] = datetime.now(timezone.utc).isoformat()
        _write_json_atomic(JOB_FILE, job)
        try:
            LOCK_FILE.unlink(missing_ok=True)
        except OSError:
            pass
    return job


def _log_tail(path: Path, limit: int = 30) -> list[str]:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-limit:]
    except OSError:
        return []
    return [_SECRET_RE.sub(r"\1\2[REDACTED]", line)[:500] for line in lines]


def _authorization_status(job: dict[str, Any] | None) -> dict[str, Any] | None:
    if not job:
        return None
    log_path = Path(job.get("log_file") or LOG_FILE)
    if not log_path.is_file():
        return None
    tail = "\n".join(_log_tail(log_path, 300))
    auth_match = _AUTH_MARKER.search(tail)
    if not auth_match:
        return None
    lower_tail = tail.casefold()
    auth_at = lower_tail.rfind("authorization required")
    success_at = lower_tail.rfind("oauth credentials saved and exchanged successfully")
    if success_at > auth_at:
        return None
    try:
        auth_url = OAUTH_URL_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        auth_url = ""
    return {
        "required": True,
        "authorization_url": auth_url or None,
        "callback_file": str(OAUTH_CODE_FILE),
        "instruction": (
            "Complete YouTube consent in the browser. Save the full localhost redirect URL "
            "to the callback_file shown here; do not paste the OAuth code into chat. "
            "The existing controller is waiting and will continue automatically."
        ),
    }


def status() -> dict[str, Any]:
    snapshot = _queue_snapshot()
    job = _job_state()
    active = _active_drs_processes()
    queue_state = _read_json(QUEUE_STATUS_FILE, {})
    all_rows = snapshot["episodes"]
    state_counts: dict[str, int] = {}
    for row in all_rows:
        name = str(row["state"])
        state_counts[name] = state_counts.get(name, 0) + 1
    current_episode = next(
        (row for row in all_rows if row["episode"] in snapshot["eligible_episode_numbers"]), None
    )
    snapshot["episodes"] = all_rows[:10]
    snapshot["state_counts"] = state_counts
    snapshot["current_episode"] = current_episode
    eligible = snapshot["eligible_episode_numbers"]
    snapshot["eligible_episode_numbers"] = eligible[:20]
    snapshot["eligible_count"] = len(eligible)
    snapshot["eligible_numbers_truncated"] = len(eligible) > 20
    if job:
        links = []
        for number in job.get("selected_episode_numbers", []):
            receipt = _read_json(EPISODES_DIR / f"episode_{int(number):03d}" / "youtube_upload_result.json", {})
            if receipt.get("privacy") != "public":
                continue
            url = receipt.get("url") or (f"https://youtu.be/{receipt['video_id']}" if receipt.get("video_id") else None)
            if url:
                links.append({"episode": int(number), "youtube_url": url})
        job["public_youtube_links"] = links[-10:]
        job["public_youtube_link_count"] = len(links)
    return {
        "ok": True,
        "action": "status",
        **snapshot,
        "active_drs_processes": active,
        "current_job": job,
        "queue_runner_status": queue_state,
        "youtube_reauth": _authorization_status(job),
    }


def plan() -> dict[str, Any]:
    env = os.environ.copy()
    env["DRS_ALLOW_UPLOAD"] = "1"
    env["DRS_AUTO_SHORTS"] = "1"
    result = subprocess.run(
        [str(RUNNER_PYTHON), str(PY_DIR / "run_queue.py"), "--plan"],
        cwd=str(ROOT), env=env, capture_output=True, text=True,
        encoding="utf-8", errors="replace", timeout=120, check=False,
    )
    return {
        "ok": result.returncode == 0,
        "action": "plan",
        "exit_code": result.returncode,
        "stdout": result.stdout[-12000:],
        "stderr": result.stderr[-3000:],
        "read_only": True,
    }


def _acquire_controller_lock(run_id: str) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(str(LOCK_FILE), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        old = _read_json(LOCK_FILE, {})
        pid = int(old.get("pid") or 0)
        alive = pid in {int(item["pid"]) for item in _active_drs_processes()}
        created = old.get("created_at")
        if pid <= 0 and created:
            try:
                age = (datetime.now(timezone.utc) - datetime.fromisoformat(created)).total_seconds()
                alive = age < 120
            except (TypeError, ValueError):
                pass
        if alive:
            raise RuntimeError(f"A Langflow DRS controller is already active (pid {pid}).")
        LOCK_FILE.unlink(missing_ok=True)
        fd = os.open(str(LOCK_FILE), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump({"run_id": run_id, "pid": 0, "created_at": datetime.now(timezone.utc).isoformat()}, handle)


def start_run(action: str, confirm: bool) -> dict[str, Any]:
    if not confirm:
        return {
            "ok": False,
            "action": action,
            "status": "confirmation_required",
            "required_input": {"action": action, "confirm": True},
            "warning": "This starts real DRS work, including generation, YouTube publication, Discord announcements, Shorts, and queue/ledger updates.",
        }
    active = _active_drs_processes()
    if active:
        return {"ok": False, "action": action, "status": "already_running", "active_drs_processes": active}
    snapshot = _queue_snapshot()
    eligible = snapshot["eligible_episode_numbers"]
    count = 1 if action == "resume_current" else len(eligible)
    if count < 1:
        return {"ok": False, "action": action, "status": "queue_empty", "queue_count": snapshot["queue_count"]}
    run_id = uuid.uuid4().hex
    _acquire_controller_lock(run_id)
    try:
        if not RUNNER_PYTHON.is_file():
            raise FileNotFoundError(f"DRS production Python not found: {RUNNER_PYTHON}")
        env = build_runner_environment(os.environ.copy(), count)
        env["DRS_LANGFLOW_RUN_ID"] = run_id
        run_log = LOG_DIR / f"{run_id}.log"
        log_handle = run_log.open("ab", buffering=0)
        flags = 0
        if os.name == "nt":
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        process = subprocess.Popen(
            [str(RUNNER_PYTHON), "-u", str(PY_DIR / "drs_start_menu.py")],
            cwd=str(ROOT), env=env, stdin=subprocess.DEVNULL,
            stdout=log_handle, stderr=subprocess.STDOUT,
            creationflags=flags, close_fds=True,
        )
        log_handle.close()
        job = {
            "run_id": run_id,
            "action": action,
            "status": "running",
            "pid": process.pid,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "selected_episode_numbers": eligible[:count],
            "shorts_enabled": True,
            "uploads_enabled": True,
            "log_file": str(run_log),
        }
        _write_json_atomic(JOB_FILE, job)
        _write_json_atomic(LOCK_FILE, {"run_id": run_id, "pid": process.pid, "created_at": job["started_at"]})
        time.sleep(1.5)
        if process.poll() is not None:
            job["status"] = "startup_failed"
            job["exit_code"] = process.returncode
            job["recent_output"] = _log_tail(run_log, 20)
            _write_json_atomic(JOB_FILE, job)
            LOCK_FILE.unlink(missing_ok=True)
            return {"ok": False, "action": action, **job}
        return {"ok": True, "action": action, **job}
    except Exception as exc:
        try:
            LOCK_FILE.unlink(missing_ok=True)
        except OSError:
            pass
        return {"ok": False, "action": action, "status": "start_failed", "error": f"{type(exc).__name__}: {exc}"}


def handle_request(value: Any) -> dict[str, Any]:
    request = parse_request(value)
    action = request["action"]
    if action == "status" or action == "progress":
        result = status()
        result["action"] = action
        job = result.get("current_job") or {}
        result["recent_log"] = _log_tail(Path(job.get("log_file") or LOG_FILE), 40)
        return result
    if action == "plan":
        return plan()
    return start_run(action, request["confirm"])


def main(argv: list[str] | None = None) -> int:
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", required=True, help="JSON control request")
    args = parser.parse_args(argv)
    try:
        result = handle_request(args.request)
    except (ValueError, RuntimeError) as exc:
        result = {"ok": False, "error": str(exc)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok") or result.get("status") == "confirmation_required" else 1


if __name__ == "__main__":
    raise SystemExit(main())
