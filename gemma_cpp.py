"""The one local Gemma 4 uncensored llama.cpp (cpp) server.

Every local-LLM caller in the System Breakers pipelines now targets THIS server
instead of LM Studio. One llama.cpp process, one model, one endpoint:

    http://127.0.0.1:8083/v1      model alias: gemma4-uncensored-drs
    <Gemma-4-E4B-Uncensored-HauhauCS-Aggressive-Q4_K_M.gguf> + its mmproj

The DRS stage controller (Deleted Reddit Stories/python/drs_runtime.py) starts
and stops the same process for its GPU-exclusive stages; this module lets every
other caller reuse a server that is already healthy, or start one when none is
listed (``GEMMA_CPP_AUTOSTART=0`` disables that).

Nothing here ever stops a process it did not start.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HOST = "127.0.0.1"
PORT = int(os.environ.get("GEMMA_CPP_PORT", "8083"))
ALIAS = os.environ.get("GEMMA_CPP_ALIAS", "gemma4-uncensored-drs")
BASE_URL = f"http://{HOST}:{PORT}/v1"
CHAT_URL = f"{BASE_URL}/chat/completions"
MODELS_URL = f"{BASE_URL}/models"
HEALTH_URL = f"http://{HOST}:{PORT}/health"


def loaded_models(timeout: float = 6.0) -> list[str]:
    """Model ids the server reports. Empty list when it is not running."""
    try:
        req = urllib.request.Request(MODELS_URL, headers={"User-Agent": "gekz/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode())
        return [str(m.get("id")) for m in data.get("data", []) if m.get("id")]
    except Exception:  # noqa: BLE001 - a dead server is a normal state here
        return []


def healthy(timeout: float = 3.0) -> bool:
    """True when something is answering on the Gemma cpp port."""
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=timeout) as r:
            return r.status == 200
    except Exception:  # noqa: BLE001
        return False
MODEL_PATH = Path(os.environ.get(
    "GEMMA_CPP_MODEL",
    r"F:\LM Studio Models\models\HauhauCS\Gemma-4-E4B-Uncensored-HauhauCS-Aggressive"
    r"\Gemma-4-E4B-Uncensored-HauhauCS-Aggressive-Q4_K_M.gguf"))
MMPROJ_PATH = Path(os.environ.get(
    "GEMMA_CPP_MMPROJ",
    r"F:\LM Studio Models\models\HauhauCS\Gemma-4-E4B-Uncensored-HauhauCS-Aggressive"
    r"\mmproj-Gemma-4-E4B-Uncensored-HauhauCS-Aggressive-f16.gguf"))
CONTEXT = int(os.environ.get("GEMMA_CPP_CONTEXT", "16384"))
START_TIMEOUT_S = float(os.environ.get("GEMMA_CPP_START_TIMEOUT_S", "900"))

_SYSTEM_ROOT = Path(__file__).resolve().parent
_EXE_CANDIDATES = (
    Path(os.environ.get("GEMMA_CPP_SERVER_EXE", "")) if os.environ.get("GEMMA_CPP_SERVER_EXE") else None,
    _SYSTEM_ROOT / "Deleted Reddit Stories" / "runtime" / "llama.cpp" / "llama-server.exe",
    Path(r"F:\bonsai-3070\bin\llama-server.exe"),
    Path(r"F:\LFM-Omni-2B\bench\llama-server.exe"),
)


def server_exe() -> Path:
    for candidate in _EXE_CANDIDATES:
        if candidate and Path(candidate).is_file():
            return Path(candidate)
    raise FileNotFoundError(
        "llama-server.exe not found; set GEMMA_CPP_SERVER_EXE to the llama.cpp build")


def server_args() -> list[str]:
    args = [str(server_exe()), "-m", str(MODEL_PATH),
            "--alias", ALIAS, "--host", HOST, "--port", str(PORT),
            "-c", str(CONTEXT), "-ngl", "999", "-fa", "1", "--jinja",
            "--cache-type-k", "q4_0", "--cache-type-v", "q4_0",
            "-np", "1", "-t", "8", "-b", "2048", "-ub", "512",
            "--reasoning-budget", "0"]
    # The projector makes the same server usable by the vision callers
    # (cast_likeness); it costs ~1 GB of VRAM and nothing when unused.
    if MMPROJ_PATH.is_file():
        args += ["--mmproj", str(MMPROJ_PATH)]
    return args


def _get(path: str, timeout: float = 5.0):
    req = urllib.request.Request(f"http://{HOST}:{PORT}{path}",
                                 headers={"User-Agent": "gemma-cpp/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return response.status, response.read().decode("utf-8", "replace")


def health(timeout: float = 5.0) -> dict:
    """{'ready': bool, 'loading': bool, 'detail': str} without raising."""
    try:
        status, body = _get("/health", timeout=timeout)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace") if hasattr(exc, "read") else ""
        return {"ready": False, "loading": exc.code == 503, "detail": detail[:300]}
    except Exception as exc:
        return {"ready": False, "loading": False, "detail": f"{type(exc).__name__}: {exc}"}
    # llama.cpp: 200 + {"status":"ok"} when ready, 503 while the model loads.
    ready = status == 200
    return {"ready": ready, "loading": not ready, "detail": body[:300]}


def models(timeout: float = 5.0) -> list[str]:
    try:
        _, body = _get("/v1/models", timeout=timeout)
        return [str(m.get("id") or "") for m in json.loads(body).get("data", [])]
    except Exception:
        return []


def model_id() -> str:
    ids = models()
    return ids[0] if ids else ""


def running(timeout: float = 5.0) -> bool:
    """True when the endpoint answers AND serves the Gemma alias."""
    if not health(timeout=timeout)["ready"]:
        return False
    served = model_id()
    return not served or served == ALIAS


def _port_busy() -> bool:
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(1.0)
        return sock.connect_ex((HOST, PORT)) == 0


def ensure(timeout: float = START_TIMEOUT_S, verbose: bool = False) -> dict:
    """Make sure the cpp server is up. Reuses a healthy instance; never kills one.

    Returns {'started': bool, 'url': BASE_URL, 'model': ALIAS, 'waited_s': float}.
    Raises RuntimeError when the port is held by something that is not this model,
    or when the server fails to become ready inside ``timeout``.
    """
    started_at = time.monotonic()
    state = health()
    if state["ready"] and running():
        return {"started": False, "url": BASE_URL, "model": ALIAS,
                "waited_s": round(time.monotonic() - started_at, 1)}
    if _port_busy() or state["loading"]:
        # Something is on the port: it is either ours mid-load or a stranger.
        deadline = started_at + timeout
        while time.monotonic() < deadline:
            if running():
                return {"started": False, "url": BASE_URL, "model": ALIAS,
                        "waited_s": round(time.monotonic() - started_at, 1)}
            served = model_id()
            if served and served != ALIAS:
                raise RuntimeError(
                    f"port {PORT} serves {served!r}, not {ALIAS!r}; refusing to share it")
            time.sleep(3)
        raise RuntimeError(
            f"port {PORT} never became the {ALIAS} server within {int(timeout)}s "
            f"(health={health()['detail']})")
    if os.environ.get("GEMMA_CPP_AUTOSTART", "1").strip().lower() in {"0", "false", "no", "off"}:
        raise RuntimeError(f"Gemma cpp server is not running on {BASE_URL} and autostart is disabled")
    exe = server_exe()
    if not MODEL_PATH.is_file():
        raise FileNotFoundError(f"Gemma GGUF missing: {MODEL_PATH}")
    logs = _SYSTEM_ROOT / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    log_path = logs / "gemma_cpp_server.log"
    args = server_args()
    env = os.environ.copy()
    env["PATH"] = str(exe.parent) + os.pathsep + env.get("PATH", "")
    flags = getattr(subprocess, "DETACHED_PROCESS", 0x8) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
    if verbose:
        print(f"[GEMMA-CPP] starting {' '.join(args[:6])} ...", flush=True)
    with log_path.open("a", encoding="utf-8") as log:
        subprocess.Popen(args, cwd=str(exe.parent), stdin=subprocess.DEVNULL,
                         stdout=log, stderr=subprocess.STDOUT, env=env,
                         creationflags=flags)
    deadline = started_at + timeout
    while time.monotonic() < deadline:
        if running():
            return {"started": True, "url": BASE_URL, "model": ALIAS,
                    "waited_s": round(time.monotonic() - started_at, 1)}
        time.sleep(3)
    raise RuntimeError(
        f"Gemma cpp server did not become ready within {int(timeout)}s; see {log_path}")


def chat(messages: list[dict], *, max_tokens: int = 2000, temperature: float = 0.7,
         timeout: float = 420.0, ensure_ready: bool = True) -> str:
    """OpenAI-compatible completion against the cpp server."""
    if ensure_ready:
        ensure(verbose=True)
    body = {"model": ALIAS, "messages": messages,
            "max_tokens": max_tokens, "temperature": temperature, "stream": False}
    req = urllib.request.Request(CHAT_URL, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        data = json.loads(response.read().decode("utf-8", "replace"))
    return str((data.get("choices") or [{}])[0].get("message", {}).get("content") or "").strip()


def main() -> int:
    import argparse

    ap = argparse.ArgumentParser(description="Gemma 4 uncensored llama.cpp server control")
    ap.add_argument("action", choices=["status", "start", "probe", "args"])
    args = ap.parse_args()
    if args.action == "args":
        print(json.dumps(server_args(), indent=2))
        return 0
    if args.action == "status":
        state = health()
        print(json.dumps({"url": BASE_URL, "alias": ALIAS, **state,
                          "model": model_id()}, indent=2))
        return 0 if state["ready"] else 1
    if args.action == "start":
        print(json.dumps(ensure(verbose=True), indent=2))
        return 0
    reply = chat([{"role": "user", "content": "Reply with the single word: READY"}],
                 max_tokens=8, temperature=0.1)
    print(f"[GEMMA-CPP] probe reply: {reply!r}")
    return 0 if reply else 1


if __name__ == "__main__":
    raise SystemExit(main())
