"""Compact durable status model used by the DRS dashboard.

All episode progress is derived from real artifacts; no placeholder percent is
written while processing. The dashboard refreshes this file on every redraw.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
LOG_DIR = ROOT / "logs"
STATE_FILE = LOG_DIR / "runtime_telemetry.json"
LLM_STDOUT = LOG_DIR / "llm_stdout.log"


def _stamp() -> str:
    # Compact local wall-clock time for the live Gemma transcript.
    return datetime.now().astimezone().strftime("%I:%M:%S %p").lstrip("0")


def _read() -> dict[str, Any]:
    try:
        data = json.loads(STATE_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save(data: dict[str, Any]) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    # Every process/thread gets its own temp path. A shared .tmp name caused
    # competing queue, pipeline and dashboard writers to replace each other's
    # open file on Windows (WinError 5), which could abort an otherwise valid
    # Gemma request. Telemetry is best-effort and must never block production.
    temp = STATE_FILE.with_name(
        f"{STATE_FILE.stem}.{os.getpid()}.{threading.get_ident()}.{time.time_ns()}.tmp"
    )
    try:
        temp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        for attempt in range(6):
            try:
                os.replace(temp, STATE_FILE)
                return
            except PermissionError:
                if attempt == 5:
                    return
                time.sleep(0.02 * (attempt + 1))
    finally:
        try:
            temp.unlink(missing_ok=True)
        except OSError:
            pass


def set_stage(episode: str | None, stage: str) -> None:
    data = _read()
    data.update({"episode": episode, "stage": stage, "stage_at": _stamp(),
                 "generating": False, "generation_progress": 0})
    s = stage.casefold()
    if any(k in s for k in ("sound", "plan", "voice", "thumbnail-analysis")):
        data.update({"model": "gemma4-uncensored-drs", "model_state": "starting"})
    elif any(k in s for k in ("prepare", "segments", "tts")):
        data.update({"model": "Higgs TTS", "model_state": "starting"})
    elif "thumbnail" in s or "image" in s:
        data.update({"model": "GPT Image 2.5 Sunburst", "model_state": "remote", "generating": True})
    else:
        data.update({"model": None, "model_state": "unloaded"})
    _save(data)


def set_model(state: str, generating: bool | None = None,
              progress: float | None = None, detail: str | None = None,
              *, model: str | None = None) -> None:
    data = _read()
    data["model_state"] = state
    if state == "unloaded":
        data["model"] = None
    elif model is not None:
        data["model"] = model
    if generating is not None:
        data["generating"] = bool(generating)
    if progress is not None:
        data["generation_progress"] = max(0.0, min(100.0, float(progress)))
    if detail is not None:
        data["generation_detail"] = str(detail)[:240]
    data["updated_at"] = _stamp()
    _save(data)


def _redact(text: str) -> str:
    return re.sub(r"(?i)(api[_-]?key|token|password|secret)(\s*[:=]\s*)\S+",
                  r"\1\2[REDACTED]", str(text))


def begin_llm_stream() -> None:
    data = _read()
    data.update({"llm_stream_active": True, "llm_stream_started_at": _stamp(), "llm_stream_text": ""})
    _save(data)


def update_llm_stream(text: str) -> None:
    data = _read()
    data.update({"llm_stream_active": True, "llm_stream_text": _redact(text)[-20000:]})
    _save(data)


def finish_llm_stream() -> None:
    data = _read()
    data.update({"llm_stream_active": False, "llm_stream_text": ""})
    _save(data)


def log_llm(line: str) -> None:
    text = str(line).rstrip("\r\n")
    if not text:
        return
    text = re.sub(r"(?i)(api[_-]?key|token|password|secret)(\s*[:=]\s*)\S+",
                  r"\1\2[REDACTED]", text)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = _stamp()
    with LLM_STDOUT.open("a", encoding="utf-8", errors="replace") as stream:
        # Split multiline responses for readable chat-like wrapping, retaining
        # the single timestamp attached to the complete LLM response.
        display_text = text.replace("\r", "")
        for response_line in display_text.split("\n"):
            stream.write(f"[{stamp}] {response_line}\n")
    data = _read()
    data.update({"last_llm_output_at": stamp, "last_llm_output": text[:500],
                 "model": "gemma4-uncensored-drs", "model_state": "generating",
                 "generating": True})
    _save(data)


def get_state() -> dict[str, Any]:
    return _read()


def scan_runtime() -> dict[str, Any]:
    data = _read()
    try:
        import psutil
        processes = []
        for proc in psutil.process_iter(["pid", "name", "cmdline", "create_time"]):
            try:
                name = (proc.info.get("name") or "").casefold()
                cmd = " ".join(proc.info.get("cmdline") or []).casefold()
                if name == "llama-server.exe" or name == "audiocpp_server.exe" or "higgs_service.py" in cmd:
                    processes.append(proc)
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                continue
        llm_listener = bool(data.get("llm") and any(
            p.pid == int(data["llm"].get("pid", -1)) for p in processes))
        higgs_listener = bool(data.get("breeze") and any(
            p.pid == int(x.get("pid", -1)) for x in data.get("breeze", []) for p in processes))
        # Managed child processes can outlive the run_episode parent; infer from
        # their DRS owner records and live listeners only.
        data.update({"llm_running": llm_listener, "higgs_running": higgs_listener,
                     "services_checked_at": _stamp()})
    except Exception as exc:
        data["service_scan_error"] = type(exc).__name__
    return data
