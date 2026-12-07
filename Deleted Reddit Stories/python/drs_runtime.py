"""Own DRS Gemma/Higgs processes and switch them at stage boundaries.

The Gemma server is a dedicated llama.cpp instance on :8083. It uses the same
local CUDA-capable llama-server build, but never replaces or kills another service. Higgs is launched only when a DRS TTS stage needs it.
Only listener PIDs recorded by this controller are ever stopped.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import os
import subprocess
import sys
import time
from contextlib import contextmanager
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SYSTEM_ROOT = ROOT.parent
PY_DIR = ROOT / "python"
_LEGACY_SERVER_EXE = Path(r"F:\bonsai-3070\bin\llama-server.exe")

def _resolve_server_exe() -> Path:
    override = os.environ.get("DRS_LLAMA_SERVER_EXE", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    # Prefer a DRS-local installation or the original build. The installed
    # LFM bench bundle also ships Gemma 4, the CLI flags and CUDA DLLs we use.
    for executable in (ROOT / "runtime" / "llama.cpp" / "llama-server.exe",
                       _LEGACY_SERVER_EXE, SYSTEM_ROOT.parent.parent / "LFM-Omni-2B" / "bench" / "llama-server.exe"):
        if executable.is_file():
            return executable
    return _LEGACY_SERVER_EXE

SERVER_EXE = _resolve_server_exe()
MODEL_PATH = Path(r"F:\LM Studio Models\models\HauhauCS\Gemma-4-E4B-Uncensored-HauhauCS-Aggressive\Gemma-4-E4B-Uncensored-HauhauCS-Aggressive-Q4_K_M.gguf")
MMPROJ_PATH = Path(r"F:\LM Studio Models\models\HauhauCS\Gemma-4-E4B-Uncensored-HauhauCS-Aggressive\mmproj-Gemma-4-E4B-Uncensored-HauhauCS-Aggressive-f16.gguf")
# ---- TTS engine: Higgs Audio v3 TTS 4B (replaces Higgs TTS 2) -------------
# Constant names stay as-is so every importer and test keeps working; only the
# targets changed. HiggsTTS-Server.bat starts audiocpp_server (:8090) and the
# compatible shim (:8769) through higgs_service.py.
HIGGS_HOME = SYSTEM_ROOT.parent / "HiggsTTS"
BREEZE_LAUNCHER = HIGGS_HOME / "HiggsTTS-Server.bat"
BREEZE_BACKEND_BAT = HIGGS_HOME / "HiggsTTS-Server.bat"
BREEZE_SHIM_BAT = HIGGS_HOME / "HiggsTTS-Server.bat"
BREEZE_SHIM = HIGGS_HOME / "higgs_service.py"
BREEZE_EXE = HIGGS_HOME / "runtime" / "audiocpp_server.exe"
BREEZE_BIN_DIR = HIGGS_HOME / "runtime"
BREEZE_MODEL = HIGGS_HOME / "models" / "higgs-audio-v3-tts-4b-q8_0.gguf"
BREEZE_BACKEND_LOG = HIGGS_HOME / "logs" / "higgs_backend.log"
BREEZE_SHIM_LOG = HIGGS_HOME / "logs" / "higgs_shim.log"
PORT = 8083
HIGGS_HOST = "127.0.0.1"
HIGGS_BACKEND_PORT, HIGGS_SHIM_PORT = BREEZE_PORTS = (8090, 8769)
HIGGS_MODEL_ID = "higgs-tts"
HIGGS_MAX_TOKENS = "4096"
LOG_DIR = ROOT / "logs"
GPU_DIR = ROOT / "cache" / "gpu"
OWNER_FILE = GPU_DIR / "drs_runtime_owner.json"
SESSION_LOCK = GPU_DIR / "drs_runtime.lock"
LLM_LOG = LOG_DIR / "drs_gemma_server.log"
BREEZE_LOG = SYSTEM_ROOT / "drs_breeze_launcher.log"
LLM_CONTEXT = 16384
# The GGUF can be cold-loaded from the model volume after Higgs has used the GPU.
# A 300s cutoff killed healthy llama.cpp loads before model_loaded was logged.
LLM_START_TIMEOUT_S = 1200
LLM_START_PROGRESS_INTERVAL_S = 30
BREEZE_START_TIMEOUT_S = 420
GPU_WAIT_TIMEOUT_S = 1800
# Free VRAM must exceed the actual Q8 model footprint (~4.1 GiB). Leave a small
# margin for allocator/driver overhead, but do not require more than desktop
# workloads can leave available on this 8 GiB card.
_GPU_MIB = {"llm": 5600, "breeze": 4200}
_session_file = None
_llm_process: subprocess.Popen | None = None
_breeze_launcher_process: subprocess.Popen | None = None
_breeze_processes: list[subprocess.Popen] = []
_breeze_job_handle = None


def _create_breeze_job() -> None:
    """Own backend+shim in a kill-on-owner-exit Windows job, if supported."""
    global _breeze_job_handle
    if os.name != "nt" or _breeze_job_handle:
        return

    class IO_COUNTERS(ctypes.Structure):
        _fields_ = [(name, ctypes.c_size_t) for name in
                    ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                     "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]

    class BASIC_LIMIT(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong),
                    ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", ctypes.c_uint32),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", ctypes.c_uint32),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", ctypes.c_uint32),
                    ("SchedulingClass", ctypes.c_uint32)]

    class EXTENDED_LIMIT(ctypes.Structure):
        _fields_ = [("BasicLimitInformation", BASIC_LIMIT), ("IoInfo", IO_COUNTERS),
                    ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]

    kernel32 = ctypes.windll.kernel32
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel32.CreateJobObjectW.restype = ctypes.c_void_p
    kernel32.SetInformationJobObject.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint32]
    kernel32.SetInformationJobObject.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    job = kernel32.CreateJobObjectW(None, None)
    if not job:
        raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
    info = EXTENDED_LIMIT()
    info.BasicLimitInformation.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if not kernel32.SetInformationJobObject(job, 9, ctypes.byref(info), ctypes.sizeof(info)):
        error = ctypes.get_last_error()
        kernel32.CloseHandle(job)
        raise OSError(error, "SetInformationJobObject failed")
    _breeze_job_handle = job


def _assign_breeze_job(pid: int) -> bool:
    if not _breeze_job_handle:
        return False
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    kernel32.OpenProcess.restype = ctypes.c_void_p
    kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    kernel32.AssignProcessToJobObject.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int
    process = kernel32.OpenProcess(0x0101, False, int(pid))
    if not process:
        return False
    try:
        return bool(kernel32.AssignProcessToJobObject(_breeze_job_handle, process))
    finally:
        kernel32.CloseHandle(process)


def _close_breeze_job() -> None:
    global _breeze_job_handle
    if os.name == "nt" and _breeze_job_handle:
        kernel32=ctypes.windll.kernel32
        kernel32.CloseHandle.argtypes=[ctypes.c_void_p]
        kernel32.CloseHandle.restype=ctypes.c_int
        kernel32.CloseHandle(_breeze_job_handle)
    _breeze_job_handle = None


def preflight(kind: str | None = None) -> dict[str, str]:
    """Check required files without loading either model; stages can check separately."""
    required = {}
    if kind in (None, "llm"):
        required.update({"llama-server (override: DRS_LLAMA_SERVER_EXE)": SERVER_EXE,
                         "Gemma 4 GGUF": MODEL_PATH})
    if kind in (None, "tts"):
        required.update({"Higgs backend": BREEZE_EXE, "Higgs shim": BREEZE_SHIM,
                         "Higgs GGUF": BREEZE_MODEL,
                         "Higgs ggml-base DLL": BREEZE_BIN_DIR / "ggml-base.dll",
                         "Higgs CUDA DLL": BREEZE_BIN_DIR / "ggml-cuda.dll"})
    missing = [f"{name}: {path}" for name, path in required.items() if not path.is_file()]
    if missing:
        raise FileNotFoundError("DRS runtime preflight missing required files:\n" + "\n".join(missing))
    return {name: str(path) for name, path in required.items()}


def _load_state() -> dict:
    try:
        data = json.loads(OWNER_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_state(state: dict) -> None:
    GPU_DIR.mkdir(parents=True, exist_ok=True)
    tmp = OWNER_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(OWNER_FILE)


def _pid_alive(pid: int) -> bool:
    try:
        import psutil
        return psutil.pid_exists(int(pid))
    except Exception:
        result = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"],
                                capture_output=True, text=True, timeout=10)
        return "No tasks" not in (result.stdout or "")


def acquire_session() -> None:
    """Hold an OS file lock for the complete run_episode resource lifetime."""
    global _session_file
    if _session_file is not None:
        return
    GPU_DIR.mkdir(parents=True, exist_ok=True)
    handle = open(SESSION_LOCK, "a+b")
    handle.seek(0, os.SEEK_END)
    if handle.tell() == 0:
        handle.write(b"\0")
        handle.flush()
    handle.seek(0)
    deadline = time.monotonic() + float(os.environ.get("DRS_GPU_LOCK_WAIT_S", "120"))
    attempt = 0
    while True:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError as exc:
            attempt += 1
            if time.monotonic() >= deadline:
                owner = ""
                try:
                    st = _load_state()
                    if st.get("session_pid"):
                        owner = f" (last owner pid {st['session_pid']}, alive={_pid_alive(int(st['session_pid']))})"
                except Exception:  # noqa: BLE001
                    pass
                handle.close()
                raise RuntimeError(
                    f"another DRS episode already owns the dynamic GPU runtime{owner}")
                # Keep the original cause visible for callers that inspect it.
                # (raise ... from exc is below)
            time.sleep(min(2.0, 0.25 * attempt))
            continue
    try:
        state = _load_state()
        _save_state({"session_pid": os.getpid(), "llm": state.get("llm"),
                     "breeze": state.get("breeze") or [],
                     "breeze_launcher": state.get("breeze_launcher")})
    except BaseException:
        handle.close()  # Closing releases the lock even if owner metadata failed.
        raise
    _session_file = handle
    os.environ["DRS_RUNTIME_MANAGED"] = "1"


def release_session() -> None:
    global _session_file
    if _session_file is None:
        return
    try:
        stop_all()
    except Exception as exc:
        print(f"[DRS-RUNTIME] cleanup left a service running safely: {exc}", flush=True)
    # Delete our cleared state before unlocking, so a new session cannot race it.
    try:
        state = _load_state()
        if (int(state.get("session_pid") or 0) == os.getpid() and not state.get("llm")
                and not state.get("breeze") and not state.get("breeze_launcher")):
            OWNER_FILE.unlink(missing_ok=True)
    except OSError as exc:
        print(f"[DRS-RUNTIME] could not remove cleared owner record: {exc}", flush=True)
    handle, _session_file = _session_file, None
    if handle is not None:
        try:
            handle.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        finally:
            handle.close()
    os.environ.pop("DRS_RUNTIME_MANAGED", None)


def _gpu_free_mib() -> int:
    result = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                            capture_output=True, text=True, timeout=15)
    if result.returncode != 0:
        # Some driver/runtime states return a transient empty/non-zero response.
        # Retry once after a short delay before aborting the GPU stage.
        time.sleep(1.0)
        result = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                                capture_output=True, text=True, timeout=15)
    if result.returncode != 0:
        raise RuntimeError(f"cannot read GPU free memory (rc={result.returncode}): {(result.stderr or result.stdout)[-500:]}")
    try:
        return int((result.stdout or "").strip().splitlines()[0])
    except (ValueError, IndexError) as exc:
        raise RuntimeError(f"invalid nvidia-smi memory output: {result.stdout!r}") from exc


_KIND_LABELS = {"llm": "Gemma", "breeze": "Higgs TTS", "breeze_launcher": "Higgs TTS launcher"}


def _kind_label(kind: str) -> str:
    """Human-facing service name; internal kind keys never change."""
    return _KIND_LABELS.get(kind, kind)


def _wait_for_gpu(kind: str) -> None:
    needed = _GPU_MIB[kind]
    service = _kind_label(kind)
    deadline = time.monotonic() + GPU_WAIT_TIMEOUT_S
    last = None
    while time.monotonic() < deadline:
        last = _gpu_free_mib()
        if last >= needed:
            print(f"[DRS-RUNTIME] GPU free {last} MiB; {service} needs >= {needed} MiB", flush=True)
            return
        print(f"[DRS-RUNTIME] waiting for {service} GPU memory: {last}/{needed} MiB free", flush=True)
        time.sleep(5)
    raise RuntimeError(f"GPU remains busy after {GPU_WAIT_TIMEOUT_S}s: {last}/{needed} MiB free; no other service was stopped")


def _listeners(ports: tuple[int, ...]) -> dict[int, list[dict]]:
    import psutil
    found = {int(port): [] for port in ports}
    try:
        conns = psutil.net_connections(kind="inet")
    except (psutil.AccessDenied, OSError) as exc:
        raise RuntimeError(f"cannot safely inspect local server listeners: {exc}") from exc
    for conn in conns:
        if not conn.laddr or conn.status != psutil.CONN_LISTEN or conn.laddr.port not in found:
            continue
        pid = int(conn.pid or 0)
        row = {"pid": pid, "port": int(conn.laddr.port)}
        if pid:
            try:
                proc = psutil.Process(pid)
                row.update({"name": proc.name(), "cmdline": proc.cmdline(), "create_time": proc.create_time()})
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                row.update({"name": "unknown", "cmdline": [], "create_time": 0})
        found[int(conn.laddr.port)].append(row)
    return found


def _llm_health() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{PORT}/health", timeout=3) as response:
            body = json.loads(response.read().decode("utf-8", "replace"))
        if response.status != 200:
            return False
        from drs_llm_config import verify_loaded_model
        return verify_loaded_model(timeout=3).get("model") == "gemma4-uncensored-drs"
    except Exception:
        return False


def _breeze_health() -> bool:
    """Health gate for the Higgs TTS stack: shim :8769 + backend :8090."""
    try:
        with urllib.request.urlopen("http://127.0.0.1:8769/health", timeout=3) as response:
            shim = json.loads(response.read().decode("utf-8", "replace"))
        with urllib.request.urlopen("http://127.0.0.1:8090/health", timeout=3) as response:
            backend = json.loads(response.read().decode("utf-8", "replace"))
        return (str(shim.get("engine") or "").casefold().startswith("higgs")
                and shim.get("backend_ok") is True
                and str(backend.get("status", "")).casefold() == "ok")
    except Exception:
        return False


def _healthy_breeze_service() -> bool:
    return all(_listeners(BREEZE_PORTS).get(port) for port in BREEZE_PORTS) and _breeze_health()


def _process_matches(entry: dict, kind: str) -> bool:
    import psutil
    pid = int(entry.get("pid") or 0)
    if pid <= 0 or not psutil.pid_exists(pid):
        return False
    try:
        proc = psutil.Process(pid)
        if entry.get("create_time") and abs(proc.create_time() - float(entry["create_time"])) > 1.0:
            return False
        name = proc.name().casefold()
        cmd = " ".join(proc.cmdline()).casefold()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False
    if kind == "llm":
        try:
            recorded_args = entry.get("cmdline") or []
            executable = Path(recorded_args[0]) if recorded_args else SERVER_EXE
            return (name == executable.name.casefold() and Path(proc.exe()).resolve() == executable.resolve()
                    and MODEL_PATH.name.casefold() in cmd and f"--port {PORT}" in cmd)
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            return False
    if kind == "breeze":
        if name == BREEZE_EXE.name.casefold():
            try:
                return (str(Path(proc.exe()).resolve()).casefold() == str(BREEZE_EXE.resolve()).casefold()
                        and str(BREEZE_MODEL).casefold() in cmd)
            except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
                return False
        return (name.startswith("python") and str(BREEZE_SHIM).casefold() in cmd)
    if kind == "breeze_launcher":
        return (name in {"cmd.exe", "cmd"} and any(
            str(path).casefold() in cmd for path in (BREEZE_LAUNCHER, BREEZE_BACKEND_BAT, BREEZE_SHIM_BAT)))
    return False


def _describe_listener(row: dict) -> str:
    return (f"{row.get('name') or 'unknown'} pid {int(row.get('pid') or 0)} "
            f"on :{int(row.get('port') or 0)}")


def _listener_is_owned(row: dict, owned: set[int]) -> bool:
    """True when the listener is a PID this run tried to stop, or a child of one.

    Stopping a parent can leave a child holding the inherited listening socket, so a
    descendant still counts as DRS-owned. A process unrelated to the recorded PIDs --
    for example another launcher's Higgs stack -- does not.
    """
    pid = int(row.get("pid") or 0)
    if pid <= 0:
        return False
    if pid in owned:
        return True
    import psutil
    try:
        proc = psutil.Process(pid)
        for _ in range(6):
            parent = int(proc.ppid() or 0)
            if parent <= 1:
                return False
            if parent in owned:
                return True
            proc = psutil.Process(parent)
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False
    return False


def _terminate_exact(entries: list[dict], kind: str, ports: tuple[int, ...]) -> None:
    import psutil
    unique = {int(row.get("pid") or 0): row for row in entries if int(row.get("pid") or 0) > 0}
    for pid, entry in unique.items():
        matches = _process_matches(entry, kind)
        if not matches:
            # Process shutdown and Windows PID reuse can race the ownership check.
            # Re-read creation time briefly; never kill a PID whose identity changed.
            recorded_ct = float(entry.get("create_time") or 0.0)
            stale_or_gone = False
            for attempt in range(4):
                if not _pid_alive(pid):
                    stale_or_gone = True
                    break
                try:
                    current_ct = psutil.Process(pid).create_time()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    stale_or_gone = not _pid_alive(pid)
                    if stale_or_gone:
                        break
                    if attempt < 3:
                        time.sleep(0.5)
                        continue
                    break
                if recorded_ct and abs(current_ct - recorded_ct) > 1.0:
                    print(f"[DRS-RUNTIME] PID {pid} was reused; ignoring stale {kind} ownership record", flush=True)
                    stale_or_gone = True
                    break
                # Same creation time but a transient cmdline/exit race: recheck.
                if _process_matches(entry, kind):
                    matches = True
                    break
                if attempt < 3:
                    time.sleep(0.5)
            if not matches:
                if stale_or_gone or not _pid_alive(pid):
                    print(f"[DRS-RUNTIME] PID {pid} is gone or reused; nothing to stop", flush=True)
                    continue
                raise RuntimeError(f"PID {pid} is alive but no longer matches the recorded DRS {_kind_label(kind)} identity; refusing to clear ownership")
        try:
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, text=True,
                           timeout=20, check=False)
        except Exception as exc:
            raise RuntimeError(f"could not stop DRS-owned {_kind_label(kind)} PID {pid}: {exc}") from exc
    owned = set(unique)
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        listeners = _listeners(ports)
        if not any(listeners.values()):
            return
        if not any(_listener_is_owned(row, owned) for rows in listeners.values() for row in rows):
            # A different process holds (or took) these ports. DRS only ever stops PIDs it
            # recorded, so a foreign listener is not a failed shutdown; report and continue.
            outsiders = ", ".join(sorted({_describe_listener(row) for rows in listeners.values() for row in rows}))
            port_list = ",".join(str(port) for port in ports)
            print(f"[DRS-RUNTIME] {_kind_label(kind)} ports :{port_list} are held by process(es) this run never owned "
                  f"({outsiders}); leaving them untouched", flush=True)
            return
        time.sleep(0.5)
    remaining = _listeners(ports)
    survivors = [row for rows in remaining.values() for row in rows if _listener_is_owned(row, owned)]
    raise RuntimeError(f"DRS-owned {_kind_label(kind)} shutdown incomplete; listeners remain: {survivors or remaining}")


def stop_llm() -> None:
    state = _load_state()
    entry = state.get("llm")
    if not entry:
        return
    _terminate_exact([entry], "llm", (PORT,))
    state["llm"] = None
    _save_state(state)
    print("[DRS-RUNTIME] unloaded DRS Gemma server", flush=True)


def _assert_no_external_breeze() -> None:
    active = _listeners(BREEZE_PORTS)
    state = _load_state()
    expected = {int(x.get("pid") or 0): x for x in state.get("breeze") or []}
    for port, rows in active.items():
        if rows:
            outsiders = [row for row in rows
                         if int(row.get("pid") or 0) not in expected
                         or not _process_matches(expected.get(int(row.get("pid") or 0), {}), "breeze")]
            if outsiders:
                raise RuntimeError(f"Higgs port {port} is occupied by non-DRS process(es) {outsiders}; refusing to kill a shared service")


def _adopt_existing_llm(rows: list[dict]) -> bool:
    """Take ownership of a healthy Gemma cpp server this run did not start.

    Joe, 2026-12-05: the one Gemma 4 uncensored llama.cpp server is now shared by
    every pipeline, so DRS must reuse the launcher-started instance instead of
    failing on the port. Only a listener whose command line IS the DRS launch
    shape (same exe, same GGUF, same port) is adopted, and it is recorded in the
    owner file so the normal stage switch unloads it exactly like our own.
    """
    import psutil
    if len(rows) != 1:
        return False
    row = rows[0]
    pid = int(row.get("pid") or 0)
    if pid <= 0:
        return False
    try:
        proc = psutil.Process(pid)
        cmdline = proc.cmdline()
        command = " ".join(cmdline).casefold()
        created_at = proc.create_time()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        return False
    if not cmdline or not _process_matches(
            {"pid": pid, "cmdline": cmdline, "create_time": created_at}, "llm"):
        return False
    if MODEL_PATH.name.casefold() not in command or f"--port {PORT}" not in command:
        return False
    if not _llm_health():
        return False
    state = _load_state()
    state.update({"session_pid": os.getpid(),
                  "llm": {"pid": pid, "port": PORT, "name": SERVER_EXE.name,
                          "cmdline": cmdline, "create_time": created_at,
                          "adopted": True}})
    _save_state(state)
    try:
        os.environ.setdefault("LLM_BASE_URL", f"http://127.0.0.1:{PORT}/v1")
    except Exception:
        pass
    print(f"[DRS-RUNTIME] reusing external Gemma cpp server pid {pid} on :{PORT}", flush=True)
    return True

def start_llm() -> None:
    global _llm_process
    # Publish the endpoint we are actually about to serve. Synctoon's
    # brain_requests.llm defaults to :8081 while this runtime serves :8083, so
    # without this every visual-alignment call hit a dead port and silently
    # fell back to neutral (no eye/emotion/zoom direction) for the whole
    # episode - the failure was logged per segment as "unavailable" and the
    # render still reported success.
    os.environ.setdefault("LLM_BASE_URL", f"http://127.0.0.1:{PORT}/v1")
    preflight("llm")
    state = _load_state()
    if state.get("llm") and _process_matches(state["llm"], "llm") and _llm_health():
        print("[DRS-RUNTIME] reusing current DRS Gemma instance", flush=True)
        return
    if state.get("llm"):
        # A matching but unhealthy process is recoverable; PID reuse or a
        # mismatched command line is handled by exact-identity cleanup.
        stop_llm()
    if _listeners((PORT,))[PORT]:
        if _adopt_existing_llm(_listeners((PORT,))[PORT]):
            print("[DRS-RUNTIME] adopted the running Gemma 4 cpp server on :%d" % PORT, flush=True)
            return
        raise RuntimeError(f"DRS Gemma port {PORT} is already occupied by a process not owned by this run")
    # Reject an external Higgs GPU backend, not an unrelated shim alone.
    if _listeners((HIGGS_BACKEND_PORT,))[HIGGS_BACKEND_PORT]:
        raise RuntimeError(f"External Higgs backend on :{HIGGS_BACKEND_PORT}; close it before Gemma GPU work")
    _wait_for_gpu("llm")
    log = LOG_DIR / LLM_LOG.name
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    args = [str(SERVER_EXE), "-m", str(MODEL_PATH), "--alias", "gemma4-uncensored-drs",
            "--host", "127.0.0.1", "--port", str(PORT), "-c", str(LLM_CONTEXT),
            "-ngl", "999", "-fa", "1", "--jinja", "--cache-type-k", "q4_0",
            "--cache-type-v", "q4_0", "-np", "1", "-t", "8", "-b", "2048",
            "-ub", "512", "--reasoning-budget", "0"]
    # Same projector the shared launcher uses, so a DRS-started server also
    # serves the vision callers (cast_likeness) on the one endpoint.
    if MMPROJ_PATH.is_file():
        args += ["--mmproj", str(MMPROJ_PATH)]
    env = os.environ.copy()
    env["PATH"] = str(SERVER_EXE.parent) + os.pathsep + env.get("PATH", "")
    log_handle = log.open("a", encoding="utf-8")
    flags = getattr(subprocess, "DETACHED_PROCESS", 0x8) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x200)
    try:
        _llm_process = subprocess.Popen(args, cwd=str(SERVER_EXE.parent), stdin=subprocess.DEVNULL,
                                        stdout=log_handle, stderr=subprocess.STDOUT, env=env,
                                        creationflags=flags)
    finally:
        log_handle.close()
    pid = int(_llm_process.pid)
    import psutil
    try:
        created_at = psutil.Process(pid).create_time()
        state = _load_state()
        state.update({"session_pid": os.getpid(), "llm": {"pid": pid, "port": PORT,
                      "name": SERVER_EXE.name, "cmdline": args, "create_time": created_at},
                      "breeze": state.get("breeze") or []})
        _save_state(state)
    except BaseException:
        _stop_spawned_process(_llm_process)
        raise
    print(f"[DRS-RUNTIME] loading Gemma 4 via custom llama.cpp server (16K, PID {pid})", flush=True)
    started = time.monotonic()
    deadline = started + LLM_START_TIMEOUT_S
    next_progress = started + LLM_START_PROGRESS_INTERVAL_S
    while time.monotonic() < deadline:
        if _llm_health():
            print("[DRS-RUNTIME] Gemma 4 ready on :8083", flush=True)
            return
        if _llm_process.poll() is not None:
            break
        now = time.monotonic()
        if now >= next_progress:
            elapsed = int(now - started)
            print(f"[DRS-RUNTIME] Gemma 4 still loading ({elapsed}s elapsed; see {log})", flush=True)
            next_progress = now + LLM_START_PROGRESS_INTERVAL_S
        time.sleep(2)
    error = f"Gemma server did not become healthy (exit={_llm_process.poll()}); see {log}"
    try:
        stop_llm()
    except Exception as stop_error:
        error += f"; cleanup: {stop_error}"
    raise RuntimeError(error)


def _breeze_active_connections() -> bool:
    import psutil
    try:
        return any(conn.laddr and conn.laddr.port in BREEZE_PORTS
                   and conn.status == psutil.CONN_ESTABLISHED
                   for conn in psutil.net_connections(kind="inet"))
    except (psutil.AccessDenied, OSError) as exc:
        raise RuntimeError(f"cannot verify Higgs has no in-flight requests: {exc}") from exc


def _legacy_breeze_launcher_entries() -> list[dict]:
    import psutil
    rows = []
    for proc in psutil.process_iter(["pid", "create_time"]):
        try:
            entry = {"pid": proc.pid, "name": proc.name(), "cmdline": proc.cmdline(),
                     "create_time": proc.create_time()}
            if _process_matches(entry, "breeze_launcher"):
                rows.append(entry)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return rows


def _higgs_signature(row: dict) -> bool:
    """True when a listener was launched exactly the way DRS launches Higgs."""
    name = str(row.get("name") or "").casefold()
    cmd = " ".join(row.get("cmdline") or []).casefold()
    if not cmd:
        return False
    if name == BREEZE_EXE.name.casefold():
        return (str(BREEZE_EXE).casefold() in cmd
                and str(BREEZE_MODEL).casefold() in cmd
                and f"--port {HIGGS_BACKEND_PORT}" in cmd)
    return name.startswith("python") and str(BREEZE_SHIM).casefold() in cmd


def _force_reclaim_higgs() -> bool:
    """DRS_FORCE_RECLAIM_HIGGS=1: reap an orphan Higgs stack even when its health
    shim still shows a socket open. A crashed run can leave the shim holding a
    half-open connection forever, which otherwise blocks Gemma GPU work and
    stalls every later stage with "still have in-flight requests"."""
    return os.environ.get("DRS_FORCE_RECLAIM_HIGGS", "").strip().lower() in {"1", "true", "yes", "on"}


def _is_tts_listener(row: dict) -> bool:
    """True for any speech-backend listener shape on the DRS Higgs ports."""
    name = str(row.get("name") or "").casefold()
    cmd = " ".join(row.get("cmdline") or []).casefold()
    if not (name or cmd):
        return False
    hints = ("audiocpp_server", "breeze", "higgs")
    return any(h in name or h in cmd for h in hints)


def _reclaim_orphan_higgs(active: dict[int, list[dict]], exclude: set[int] | None = None) -> bool:
    """Stop a Higgs stack on DRS ports that no live DRS session owns.

    A crashed or interrupted run, or a standalone HiggsTTS-Server.bat launch, leaves
    the backend and shim listening forever, which then blocks every later TTS stage.
    Only processes that match the exact signature DRS starts are reaped, never a
    different service, and never one with a request in flight.
    """
    import psutil
    skip = {int(pid) for pid in (exclude or set())}
    rows = [row for rows in active.values() for row in rows
            if int(row.get("pid") or 0) not in skip]
    force = _force_reclaim_higgs()
    if not rows:
        return False
    # A standalone audible-cpp/Higgs runtime does not match the exact cmdline
    # signature DRS itself launches, so in force mode accept any TTS-shaped
    # listener on our own ports - it can only be our speech backend.
    if not all(_higgs_signature(row) or (force and _is_tts_listener(row)) for row in rows):
        return False
    if _breeze_active_connections() and not force:
        print("[DRS-RUNTIME] orphan Higgs listeners still have in-flight requests; not reclaiming them",
              flush=True)
        return False
    victims: dict[int, dict] = {}
    for row in rows:
        pid = int(row.get("pid") or 0)
        if pid <= 0:
            continue
        victims[pid] = row
        # A higgs_service.py supervisor would relaunch the shim after we stop it.
        try:
            proc = psutil.Process(pid)
            for _ in range(3):
                parent = int(proc.ppid() or 0)
                if parent <= 1:
                    break
                proc = psutil.Process(parent)
                ancestor = {"pid": int(proc.pid), "port": int(row.get("port") or 0),
                            "name": proc.name(), "cmdline": proc.cmdline()}
                if _higgs_signature(ancestor):
                    victims.setdefault(int(proc.pid), ancestor)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    stopped = []
    for pid in sorted(victims):
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, text=True,
                       timeout=20, check=False)
        stopped.append(pid)
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if not any(_listeners(BREEZE_PORTS).values()):
            print(f"[DRS-RUNTIME] reclaimed orphaned Higgs stack (PIDs {stopped}) that no DRS session owned",
                  flush=True)
            return True
        time.sleep(0.5)
    print(f"[DRS-RUNTIME] orphaned Higgs stack (PIDs {stopped}) still listening; leaving it for inspection",
          flush=True)
    return False


def stop_breeze() -> None:
    global _breeze_processes, _breeze_launcher_process, _breeze_job_handle
    state = _load_state()
    entries = state.get("breeze") or []
    if not entries and _breeze_processes:
        entries = [_breeze_process_entry(proc.pid) for proc in _breeze_processes if proc.poll() is None]
    launcher = state.get("breeze_launcher")
    _reclaim_orphan_higgs(_listeners(BREEZE_PORTS), exclude={int(row.get("pid") or 0) for row in entries})
    if not entries and not launcher:
        _breeze_processes = []
        _close_breeze_job()
        return
    if entries:
        deadline = time.monotonic() + 60
        while _breeze_active_connections() and time.monotonic() < deadline:
            print("[DRS-RUNTIME] waiting for active Higgs request(s) before unload", flush=True)
            time.sleep(2)
        if _breeze_active_connections():
            raise RuntimeError("Higgs still has active client connections after 60s; leaving it running safely")
        _terminate_exact(entries, "breeze", BREEZE_PORTS)
    if launcher:
        _terminate_exact([launcher], "breeze_launcher", ())
    state["breeze"] = []
    state["breeze_launcher"] = None
    _save_state(state)
    _breeze_processes = []
    _breeze_launcher_process = None
    _close_breeze_job()
    print("[DRS-RUNTIME] unloaded DRS Higgs stack and launcher", flush=True)


def _breeze_process_entry(pid: int) -> dict:
    import psutil
    proc = psutil.Process(pid)
    return {"pid": int(pid), "name": proc.name(), "cmdline": proc.cmdline(),
            "create_time": proc.create_time()}


def _stop_spawned_process(proc: subprocess.Popen) -> None:
    # Only use this during failed startup, for our own Popen handle.
    if proc.poll() is None:
        proc.kill()
        proc.wait(timeout=15)


def _wait_for_breeze_listener(port: int, proc: subprocess.Popen, deadline: float) -> None:
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"Higgs process {proc.pid} exited {proc.returncode} before binding :{port}")
        rows = _listeners((port,))[port]
        if any(row.get("pid") != proc.pid for row in rows):
            raise RuntimeError(f"Higgs port :{port} is in use by an unrelated PID; close it before retrying")
        if rows:
            return
        time.sleep(1)
    raise TimeoutError(f"Higgs process {proc.pid} did not bind :{port} before timeout")


def _breeze_environment() -> dict[str, str]:
    env = os.environ.copy()
    env["PATH"] = str(BREEZE_BIN_DIR) + os.pathsep + env.get("PATH", "")
    env.update(HIGGS_HOST=HIGGS_HOST, HIGGS_PORT=str(HIGGS_BACKEND_PORT),
               HIGGS_SHIM_PORT=str(HIGGS_SHIM_PORT), HIGGS_MODEL_ID=HIGGS_MODEL_ID,
               HIGGS_MAX_TOKENS=HIGGS_MAX_TOKENS, PYTHONUNBUFFERED="1")
    return env


def start_breeze() -> None:
    """Start the installed Higgs v3 CUDA backend and its compatibility shim."""
    global _breeze_processes
    preflight("tts")
    stop_llm()
    if _listeners((PORT,))[PORT]:
        raise RuntimeError(f"Gemma port :{PORT} is still occupied; close the external process before loading Higgs")
    state = _load_state()
    entries = state.get("breeze") or []
    recorded = {row.get("pid"): row for row in entries}
    # A leaked stack from an interrupted run is not an external service: reap it first.
    _reclaim_orphan_higgs(_listeners(BREEZE_PORTS), exclude={int(pid) for pid in recorded if pid})
    active = _listeners(BREEZE_PORTS)
    active_rows = [row for rows in active.values() for row in rows]
    if any(row.get("pid") not in recorded or not _process_matches(recorded[row["pid"]], "breeze")
           for row in active_rows):
        raise RuntimeError(f"Higgs requires :{HIGGS_BACKEND_PORT}/:{HIGGS_SHIM_PORT}, but an external service is listening; close it before retrying")
    if all(active.values()) and _breeze_health():
        print("[DRS-RUNTIME] reusing healthy DRS-owned Higgs listeners", flush=True)
        return
    if entries or state.get("breeze_launcher"):
        stop_breeze()
    _wait_for_gpu("breeze")
    BREEZE_BACKEND_LOG.parent.mkdir(parents=True, exist_ok=True)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    env = _breeze_environment()
    try:
        _create_breeze_job()
    except (OSError, AttributeError) as exc:
        print(f"[DRS-RUNTIME] owner-exit job unavailable; exact-PID cleanup remains active: {exc}", flush=True)

    def spawn(command: list[str], log_path: Path) -> subprocess.Popen:
        with log_path.open("ab") as log:
            proc = subprocess.Popen(command, cwd=str(HIGGS_HOME), env=env,
                                    stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                    creationflags=flags)
        _breeze_processes.append(proc)
        if _breeze_job_handle and not _assign_breeze_job(proc.pid):
            # Don't close the job here: that would kill children already in it.
            print(f"[DRS-RUNTIME] owner-exit job could not adopt PID {proc.pid}; using exact-PID cleanup", flush=True)
        row = _breeze_process_entry(proc.pid)
        entries.append(row)
        state = _load_state()
        state.update(session_pid=os.getpid(), breeze=entries, breeze_launcher=None, llm=None)
        _save_state(state)
        return proc

    _breeze_processes = []
    entries = []
    try:
        backend = spawn([str(BREEZE_EXE), "--model", str(BREEZE_MODEL), "--family", "higgs_audio_tts",
                         "--model-id", HIGGS_MODEL_ID, "--backend", "cuda", "--host", HIGGS_HOST,
                         "--port", str(HIGGS_BACKEND_PORT), "--max-loaded-models", "1",
                         "--request-option", f"max_tokens={HIGGS_MAX_TOKENS}",
                         "--request-option", "allow_incomplete_generation=1", "--log",
                         "--log-file", str(BREEZE_BACKEND_LOG)], BREEZE_BACKEND_LOG.with_name("higgs_backend_stdout.log"))
        print(f"[DRS-RUNTIME] loading Higgs on :{HIGGS_BACKEND_PORT} (PID {backend.pid})", flush=True)
        deadline = time.monotonic() + BREEZE_START_TIMEOUT_S
        _wait_for_breeze_listener(HIGGS_BACKEND_PORT, backend, deadline)
        shim = spawn([sys.executable, "-E", str(BREEZE_SHIM), "serve"], BREEZE_SHIM_LOG)
        _wait_for_breeze_listener(HIGGS_SHIM_PORT, shim, time.monotonic() + 30)
        deadline = max(deadline, time.monotonic() + 10)
        while time.monotonic() < deadline:
            if backend.poll() is not None or shim.poll() is not None:
                raise RuntimeError(f"Higgs exited during startup (backend={backend.poll()}, shim={shim.poll()})")
            if _breeze_health():
                print(f"[DRS-RUNTIME] Higgs ready on :{HIGGS_BACKEND_PORT}/:{HIGGS_SHIM_PORT}", flush=True)
                return
            time.sleep(2)
        raise TimeoutError("Higgs listeners started but the backend never became healthy")
    except BaseException as exc:
        for proc in reversed(_breeze_processes):
            try:
                _stop_spawned_process(proc)
            except (OSError, subprocess.TimeoutExpired) as stop_error:
                print(f"[DRS-RUNTIME] startup cleanup for PID {proc.pid}: {stop_error}", flush=True)
        _close_breeze_job()
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        raise RuntimeError(f"Higgs startup failed: {exc}; logs: {BREEZE_BACKEND_LOG.parent}") from exc


def switch_for_stage(stage: str, kind: str | None) -> None:
    """Make only the stage's required DRS model resident and publish status."""
    acquired_here = False
    if not os.environ.get("DRS_RUNTIME_MANAGED"):
        acquire_session()
        acquired_here = True
    telemetry = None
    try:
        if os.environ.get("DRS_DASHBOARD_TELEMETRY") == "1":
            try:
                import drs_dashboard_telemetry as telemetry
                telemetry.set_stage(os.environ.get("DRS_DASHBOARD_EPISODE"), stage)
            except Exception:
                telemetry = None
        if kind in {"lm", "llm", "llama", "llamacpp"}:
            stop_breeze()
            if telemetry: telemetry.set_model("starting", generating=False, model="gemma4-uncensored-drs")
            start_llm()
            if telemetry: telemetry.set_model("loaded", generating=False, progress=0, detail="Gemma resident", model="gemma4-uncensored-drs")
        elif kind in {"breeze", "tts"}:
            stop_llm()
            if telemetry: telemetry.set_model("starting", generating=False, model="Higgs TTS")
            start_breeze()
            if telemetry: telemetry.set_model("loaded", generating=False, progress=0, detail="Higgs TTS resident", model="Higgs TTS")
        else:
            stop_llm(); stop_breeze()
            if telemetry: telemetry.set_model("unloaded",generating=False,progress=0,detail="No local model required")
    finally:
        if acquired_here:
            release_session()


@contextmanager
def model_session(kind: str = "llm"):
    """Run a standalone DRS utility under an owned model session.

    Production children inherit DRS_RUNTIME_MANAGED=1 from run_episode and reuse
    its stage-controlled residency. A directly invoked utility gets a temporary,
    exclusive session and releases only DRS-owned PIDs on exit.
    """
    if os.environ.get("DRS_RUNTIME_MANAGED") == "1":
        yield
        return
    from drs_llm_config import configure_drs_llm
    # Validate every required runtime file before taking the GPU lock, so a
    # standalone utility fails fast instead of acquiring and then dying.
    preflight()
    configure_drs_llm()
    acquire_session()
    try:
        switch_for_stage("standalone-utility", kind)
        yield
    finally:
        release_session()


def stop_all() -> None:
    errors = []
    for stop in (stop_llm, stop_breeze):
        try:
            stop()
        except Exception as exc:
            errors.append(str(exc))
    if errors:
        raise RuntimeError("; ".join(errors))
