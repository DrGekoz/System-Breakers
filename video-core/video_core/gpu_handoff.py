"""Give the 8 GB card to the voice backend, then give it back to the local LLM.

The three GEKZ shows interleave two GPU residents: the local Gemma cpp server (~6.2 GB
loaded) for editorial/shot planning, and the Higgs TTS backend (~5.1 GB) for narration.
Both cannot be resident at once on an RTX 3070, and the stage order needs the LLM before
AND after the voice stage - so a run either dies at editorial, or (the 2026-12-07 shape)
starts the voice backend into ~1.8 GB of headroom and gets its CUDA backend killed at
clip 10 of 68.

Joe's standing rule is LLM first, then TTS, then render, never overlapping. This module
makes that explicit at the one seam where the pipeline itself causes the overlap.
"""
from __future__ import annotations

import json
import re
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import config

GEMMA_PORT = int(__import__("os").environ.get("GEMMA_CPP_PORT", "8083"))
GEMMA_ALIAS = __import__("os").environ.get("GEMMA_CPP_ALIAS", "gemma4-uncensored-drs")
GEMMA_HEALTH = f"http://127.0.0.1:{GEMMA_PORT}/health"
GEMMA_SCRIPT = config.SYSTEM_BREAKERS / "gemma_cpp.py"


def llm_is_up(timeout: float = 3.0) -> bool:
    try:
        with urllib.request.urlopen(GEMMA_HEALTH, timeout=timeout) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError, socket.timeout):
        return False


def _pids_on_port(port: int) -> set[int]:
    try:
        out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True,
                             text=True, timeout=30).stdout
    except (OSError, subprocess.SubprocessError):
        return set()
    pids: set[int] = set()
    pattern = re.compile(rf":{port}\s+\S+\s+LISTENING\s+(\d+)")
    for line in out.splitlines():
        match = pattern.search(line)
        if match:
            pids.add(int(match.group(1)))
    return pids


def pause_local_llm(wait_s: float = 30.0) -> dict:
    """Stop the Gemma cpp server so the voice stage can own the card.

    Returns an audit record; never raises. Killing by the PID that owns the port (never by
    image name) keeps this from touching any other python process - Joe's explicit rule.
    """
    record = {"was_up": llm_is_up(), "pids": [], "stopped": False, "free_vram_mib": None}
    if not record["was_up"]:
        return record
    pids = _pids_on_port(GEMMA_PORT)
    record["pids"] = sorted(pids)
    for pid in sorted(pids):
        try:
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True,
                           timeout=30)
        except (OSError, subprocess.SubprocessError):
            continue
    deadline = time.time() + wait_s
    while time.time() < deadline:
        if not llm_is_up(timeout=2.0):
            record["stopped"] = True
            break
        time.sleep(2)
    try:
        from .voice import free_vram_mib
        record["free_vram_mib"] = free_vram_mib()
    except Exception:  # noqa: BLE001 - auditing must never break the stage
        pass
    return record


def stop_higgs(wait_s: float = 90.0) -> bool:
    """Stop the Higgs stack so the local LLM can have the card back.

    Without this the resumed Gemma server has nowhere to allocate, serves empty responses,
    and the shot planner degrades to fallback briefs while the run still reports success -
    the shape of failure Joe explicitly rejects.
    """
    if not higgs_backend_ok(timeout=2.0):
        return True
    try:
        subprocess.run([sys.executable, str(config.HIGGS_SERVICE_PY), "stop"],
                       capture_output=True, timeout=wait_s)
    except (OSError, subprocess.SubprocessError):
        return False
    deadline = time.time() + wait_s
    while time.time() < deadline:
        if not higgs_backend_ok(timeout=2.0):
            return True
        time.sleep(3)
    return False


def llm_ready(timeout_s: float = 10.0) -> bool:
    """True only when the LLM actually answers a completion.

    /health returns 200 the moment llama-server binds the port, while the weights are still
    loading and completions come back empty or 503. The sauce ep001 run on 2026-12-09 hit
    exactly that: the voice stage resumed the server, the shot planner asked for briefs
    immediately, and got empty responses it had to fall back from. A one-token completion is
    the only honest readiness test.
    """
    body = json.dumps({
        "model": GEMMA_ALIAS,
        "messages": [{"role": "user", "content": "ok"}],
        "max_tokens": 1,
        "temperature": 0,
    }).encode("utf-8")
    request = urllib.request.Request(
        f"http://127.0.0.1:{GEMMA_PORT}/v1/chat/completions",
        data=body, headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as r:
            data = json.loads(r.read().decode("utf-8", "replace") or "{}")
    except (urllib.error.URLError, OSError, socket.timeout, json.JSONDecodeError):
        return False
    choices = data.get("choices") or [{}]
    message = choices[0].get("message") or {}
    return bool(message.get("content"))


def resume_local_llm(wait_s: float = 900.0) -> bool:
    """Bring the Gemma cpp server back for the stages that follow the voice stage.

    Readiness is a real completion, not /health - the port binds long before the weights
    are usable, and a caller that trusts the port gets empty responses it silently falls
    back from.
    """
    if llm_ready():
        return True
    if not GEMMA_SCRIPT.is_file():
        return False
    try:
        subprocess.run([sys.executable, str(GEMMA_SCRIPT), "start"],
                       capture_output=True, timeout=wait_s)
    except (OSError, subprocess.SubprocessError):
        return False
    deadline = time.time() + wait_s
    while time.time() < deadline:
        if llm_ready():
            return True
        time.sleep(5)
    return False


def handoff_report(record: dict) -> str:
    return json.dumps(record, sort_keys=True)


HIGGS_HEALTH = f"http://{config.HIGGS_HOST}:{config.HIGGS_PORT}/health"


def higgs_backend_ok(timeout: float = 3.0) -> bool:
    try:
        with urllib.request.urlopen(HIGGS_HEALTH, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8", "replace") or "{}")
        return bool(data.get("backend_ok"))
    except (urllib.error.URLError, OSError, socket.timeout, json.JSONDecodeError):
        return False


def ensure_higgs(wait_s: float = 600.0) -> str:
    """Start the Higgs stack for the voice stage, refusing when the card is still full."""
    if higgs_backend_ok():
        return "already healthy"
    free = None
    try:
        from .voice import free_vram_mib
        free = free_vram_mib()
    except Exception:  # noqa: BLE001
        pass
    floor = config.HIGGS_MIN_FREE_VRAM_MIB
    if floor and free is not None and free < floor:
        raise RuntimeError(
            f"only {free} MiB VRAM free after pausing the LLM (floor {floor} MiB) - "
            "refusing to start the voice backend into a full card")
    subprocess.run([sys.executable, str(config.HIGGS_SERVICE_PY), "start"],
                   capture_output=True, timeout=wait_s)
    deadline = time.time() + wait_s
    while time.time() < deadline:
        if higgs_backend_ok():
            return f"started (free VRAM before start: {free} MiB)"
        time.sleep(5)
    raise RuntimeError("Higgs did not report a healthy backend after start")
