"""Managed local Bonsai runtime for System Breakers pipelines.

Bonsai is ONE llama-server on port 8081 with a single slot (-np 1), shared with
the Pi coding agent, the emotion tagger and cron jobs. It used to be
start/replace/stop per caller - pipeline jobs swapped the interactive 75K server
for a 12K instance and restored it on exit - which meant two users destroyed
each other's server mid-request.

It is now a shared resource:

* `activate()` REUSES whatever is already listening, whatever its context. It
  never stops a server to make room for a different context.
* users are refcounted as leases (bonsai_queue.py); the process that started the
  server stops it only when every other lease is gone.
* `chat()` queues for the single slot, fairly and in arrival order, so
  concurrent pipelines serialise the way Pi's subagents do instead of racing.

All pipeline requests explicitly send reasoning_effort=none.
"""
from __future__ import annotations

import atexit
import json
import os
import re
import signal
import subprocess
import time
import urllib.request
from pathlib import Path
from threading import RLock

ROOT = Path(__file__).resolve().parent
SERVER_EXE = Path(r"F:\bonsai-3070\bin\llama-server.exe")
MODEL_PATH = Path(r"F:\LM Studio Models\models\lmstudio-community\Bonsai-27B-GGUF\Bonsai-27B-Q1_0.gguf")
# Vision projector, shipped beside the model. Without --mmproj the server is
# TEXT ONLY - no image analysis - which is why vision used to require LM Studio.
MMPROJ_PATH = Path(r"F:\LM Studio Models\models\lmstudio-community\Bonsai-27B-GGUF\mmproj-Bonsai-27B-BF16.gguf")
WEB_LAUNCHER = Path(r"F:\bonsai-3070\start-bonsai.bat")
PORT = int(os.environ.get("Bonsai_PIPELINE_PORT", "8081"))
# One shared context for every user - Pi, the pipelines, the emotion tagger and
# cron all take the same server, so nothing ever needs a restart to change the
# window. 75000 is proven on this box (Pi has run at 75k with the q4_0 KV cache).
CONTEXT = int(os.environ.get("Bonsai_PIPELINE_CONTEXT", "75000"))
MODEL = os.environ.get("Bonsai_PIPELINE_MODEL", "bonsai-27b-q1_0")
BASE_URL = f"http://127.0.0.1:{PORT}/v1"
CHAT_URL = f"{BASE_URL}/chat/completions"
LOG_FILE = ROOT / "bonsai-pipeline-server.log"
_LOCK = RLock()
_STATE: dict = {"active": False, "owned_pid": None, "restore_web": False, "reused": False}
_ATEXIT_REGISTERED = False


def _request(path: str, timeout: float = 5.0) -> dict:
    with urllib.request.urlopen(f"http://127.0.0.1:{PORT}{path}", timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _health() -> bool:
    try:
        return _request("/health", 3).get("status") == "ok"
    except Exception:
        return False


def _props() -> dict:
    try:
        return _request("/props", 5)
    except Exception:
        return {}


def _listener_pid() -> int | None:
    try:
        out = subprocess.check_output(["netstat", "-ano"], text=True, stderr=subprocess.DEVNULL)
    except Exception:
        return None
    needle = f":{PORT}"
    for line in out.splitlines():
        if "LISTENING" not in line or needle not in line:
            continue
        fields = line.split()
        try:
            return int(fields[-1])
        except (ValueError, IndexError):
            continue
    return None


def _cmdline(pid: int) -> str:
    try:
        out = subprocess.check_output(
            ["wmic", "process", "where", f"ProcessId={pid}", "get", "CommandLine", "/format:list"],
            text=True, stderr=subprocess.DEVNULL,
        )
        for line in out.splitlines():
            if line.startswith("CommandLine="):
                return line.split("=", 1)[1].strip()
    except Exception:
        pass
    return ""


def _is_bonsai_server(pid: int | None) -> bool:
    if not pid:
        return False
    cmd = _cmdline(pid).lower()
    return "llama-server" in cmd and "bonsai-27b" in cmd


def _stop_exact(pid: int) -> None:
    if not _is_bonsai_server(pid):
        raise RuntimeError(f"Refusing to stop non-Bonsai PID {pid}")
    subprocess.run(["taskkill", "/F", "/PID", str(pid)], check=True,
                   capture_output=True, text=True)
    deadline = time.time() + 20
    while time.time() < deadline and _listener_pid() == pid:
        time.sleep(0.25)


def _unload_lmstudio_models() -> None:
    """Unload LM Studio models without starting LM Studio or loading anything."""
    lms = Path.home() / ".lmstudio" / "bin" / "lms.exe"
    if not lms.exists():
        return
    try:
        ps = subprocess.run([str(lms), "ps"], capture_output=True, text=True, timeout=15)
        if "No models are currently loaded" in ps.stdout:
            return
        subprocess.run([str(lms), "unload", "--all"], capture_output=True, text=True,
                       timeout=60, check=False)
    except Exception as exc:
        print(f"[Bonsai] LM Studio unload skipped: {exc}", flush=True)


def _start_pipeline_server() -> int:
    """Bonsai is retired on this machine; never launch its detached server."""
    raise RuntimeError(
        "Bonsai auto-start is disabled by the user. Use an explicitly approved model service instead."
    )


def _queue():
    """bonai_queue, imported lazily so the two modules cannot form a cycle."""
    import bonsai_queue
    return bonsai_queue


def _props_ctx() -> int:
    try:
        return int(_props().get("default_generation_settings", {}).get("n_ctx") or CONTEXT)
    except Exception:
        return CONTEXT


def activate(require_context: int | None = None, allow_restart: bool = False) -> str:
    """Attach this process to the SHARED Bonsai server. Never displaces.

    Bonsai is one server with one slot. If one is already listening it is
    reused whatever context it has - it is NOT stopped to make room for a
    different context, because that is exactly what made the Pi agent (75k) and
    the video pipelines (12k) destroy each other's server mid-run. Callers that
    need a bigger window must ask explicitly with `allow_restart=True`, and even
    then only when they are the sole user.
    """
    global _ATEXIT_REGISTERED
    with _LOCK:
        if _STATE["active"]:
            return CHAT_URL
        if not MODEL_PATH.exists():
            raise FileNotFoundError(MODEL_PATH)
        # NOTE: the LM Studio unload used to happen right here, before we even
        # knew whether Bonsai was already listening. On the shared-server path
        # that was pure waste - and `lms.exe ps` has been measured taking 15s to
        # time out - so it now runs only in the branches that actually start a
        # server, which is the only time freeing that VRAM matters.
        need = int(require_context or CONTEXT)
        pid = _listener_pid()
        if pid and _is_bonsai_server(pid):
            props = _props()
            actual = int(props.get("default_generation_settings", {}).get("n_ctx") or 0)
            if actual and actual < need:
                if not allow_restart:
                    raise RuntimeError(
                        f"Bonsai on {PORT} is running with context {actual}, this caller "
                        f"needs {need}. Refusing to restart it - another user may be "
                        f"mid-request. Queue your work, or call activate(require_context="
                        f"{need}, allow_restart=True) while you are the only user."
                    )
                if _queue().lease_count() > 1:
                    raise RuntimeError(
                        f"Bonsai context {actual} < {need} but other users are attached; "
                        f"refusing to restart mid-flight"
                    )
                _unload_lmstudio_models()   # free VRAM before taking the GPU
                _stop_exact(pid)
                _STATE.update(restore_web=True)
                _STATE["owned_pid"] = _start_pipeline_server()
                _STATE["active"] = True
                _queue().note_server(_props_ctx(), MODEL, True)
            else:
                _STATE.update(active=True, reused=True, owned_pid=None, restore_web=False)
                _queue().note_server(actual, props.get("model_alias") or MODEL, False)
        elif pid:
            raise RuntimeError(f"{PORT} is occupied by non-Bonsai PID {pid}; refusing GPU takeover")
        else:
            _unload_lmstudio_models()   # free VRAM before taking the GPU
            _STATE["owned_pid"] = _start_pipeline_server()
            _STATE["active"] = True
            _queue().note_server(_props_ctx(), MODEL, True)
        holders = _queue().attach()
        if not _ATEXIT_REGISTERED:
            atexit.register(deactivate)
            _ATEXIT_REGISTERED = True
        print(f"[Bonsai] attached to shared server {MODEL} context={need} "
              f"users={holders} url={CHAT_URL}", flush=True)
        return CHAT_URL


def deactivate() -> None:
    """Detach from the shared server, and only stop it if we own it and are alone.

    The old version stopped the server on every exit, which is how a finishing
    pipeline broke an in-flight request in another process.
    """
    with _LOCK:
        if not _STATE["active"]:
            return
        remaining = _queue().detach()
        if _queue().should_stop_server():
            pid = _STATE.get("owned_pid")
            if pid and _is_bonsai_server(pid):
                _stop_exact(pid)
            if _STATE.get("restore_web") and WEB_LAUNCHER.exists():
                subprocess.Popen(["cmd.exe", "/c", "start", "Bonsai 8081", "/D", str(WEB_LAUNCHER.parent),
                                  "cmd.exe", "/K", WEB_LAUNCHER.name],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
            print("[Bonsai] last user gone - pipeline server stopped", flush=True)
        else:
            print(f"[Bonsai] detached; server left running for {remaining} other user(s)", flush=True)
        _STATE.update(active=False, owned_pid=None, restore_web=False, reused=False)


def chat(messages: list[dict], *, max_tokens: int = 2000, temperature: float = 0.7,
         timeout: float = 420.0, _skip_slot: bool = False) -> dict:
    """One completion, serialised through the shared Bonsai slot.

    Every caller queues for the single slot in arrival order, so concurrent
    pipelines and agents wait their turn instead of racing (and timing out) on a
    server that can only serve one request at a time.
    """
    activate()
    body = {"model": MODEL, "messages": messages, "max_tokens": max_tokens,
            "temperature": temperature, "reasoning_effort": "none", "stream": False}

    def _post() -> dict:
        req = urllib.request.Request(CHAT_URL, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8", "replace"))

    if _skip_slot:
        return _post()
    with _queue().slot(timeout=max(timeout, 60.0), label=f"{len(messages)} msg"):
        return _post()


def text(messages: list[dict], **kwargs) -> str:
    result = chat(messages, **kwargs)
    return str((result.get("choices") or [{}])[0].get("message", {}).get("content") or "").strip()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("start", "stop", "status", "chat"))
    args = parser.parse_args()
    if args.action == "start":
        activate()
    elif args.action == "stop":
        deactivate()
    elif args.action == "status":
        print(json.dumps({"health": _health(), "pid": _listener_pid(), "props": _props()}, indent=2))
    else:
        print(text([{"role": "user", "content": "Reply with exactly BONSAI_PIPELINE_OK."}], max_tokens=16))
        deactivate()
