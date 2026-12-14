"""Bonsai prompt queue + shared runtime lease.

Why this exists
---------------
Bonsai is ONE llama.cpp server on 127.0.0.1:8081 with a single slot (`-np 1`).
Several callers want it at once: the video pipelines, the Pi coding agent, the
emotion tagger, cron jobs. Before this module each caller did its own
start/stop dance, so they fought:

  * `activate()` killed any server whose context was LARGER than it wanted, so
    launching Pi (75k) and then a pipeline (12k) destroyed each other's server.
  * `deactivate()` stopped the server on exit even when another process was
    still using it, so a finishing pipeline could break an in-flight request.

The rule now, borrowed from how Pi's subagents behave: **everyone queues on the
one loaded model.** Nobody reloads the weights for a second copy, and nobody
tears the server down while somebody else holds it.

Two mechanisms, both cross-process and stdlib-only:

1. `slot()` - a fair FIFO mutex around a single request. A caller writes a
   ticket, waits until its ticket is the oldest, takes the file lock, runs its
   request, then releases. Requests are serialised in arrival order instead of
   racing for the one slot.

2. leases - a registry of live users. `attach()`/`detach()` refcount who is
   using the server; the process that STARTED it only stops it once every lease
   is gone. `note_server()` records the context the running server actually has,
   so a caller that needs more can be told rather than silently restarting it.

State lives in `bonsai_state/` beside this file so it survives any single
process dying.
"""
from __future__ import annotations

import json
import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path

BASE = Path(__file__).resolve().parent
STATE_DIR = BASE / "bonsai_state"
PENDING_DIR = STATE_DIR / "pending"
SLOT_LOCK = STATE_DIR / "slot.lock"
LEASES = STATE_DIR / "leases.json"
SERVER_INFO = STATE_DIR / "server.json"

# The server this queue fronts: llama.cpp on 8081 with a single slot (-np 1).
PORT = int(os.environ.get("Bonsai_PIPELINE_PORT", "8081"))

DEFAULT_TIMEOUT = float(os.environ.get("BONSAI_QUEUE_TIMEOUT", "900"))
STALE_TICKET_S = float(os.environ.get("BONSAI_TICKET_STALE_S", "1800"))
LEASE_STALE_S = float(os.environ.get("BONSAI_LEASE_STALE_S", "3600"))


def log(msg: str) -> None:
    print(f"[bonsai-queue] {msg}", flush=True)


def _ensure_dirs() -> None:
    PENDING_DIR.mkdir(parents=True, exist_ok=True)


# ---------------------------------------------------------------- file locks
def _lock(fh, blocking: bool = True):
    """Cross-process exclusive lock on an open file handle."""
    if os.name == "nt":
        import msvcrt
        mode = msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK
        try:
            msvcrt.locking(fh.fileno(), mode, 1)
            return True
        except OSError:
            return False
    import fcntl
    flags = fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB
    try:
        fcntl.flock(fh.fileno(), flags)
        return True
    except OSError:
        return False


def _unlock(fh) -> None:
    try:
        if os.name == "nt":
            import msvcrt
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    except Exception:
        pass


@contextmanager
def _state_lock(timeout: float = 30.0):
    """Guard the small JSON state files against concurrent writers."""
    _ensure_dirs()
    lock_path = STATE_DIR / "state.lock"
    fh = open(lock_path, "a+b")
    deadline = time.time() + timeout
    try:
        fh.seek(0)
        while not _lock(fh, blocking=False):
            if time.time() > deadline:
                raise TimeoutError("bonsai state lock busy")
            time.sleep(0.05)
        yield
    finally:
        _unlock(fh)
        fh.close()


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write_json(path: Path, data) -> None:
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
    tmp.replace(path)


# ---------------------------------------------------------------- leases
def _pid_alive(pid: int) -> bool:
    if not pid:
        return False
    try:
        if os.name == "nt":
            import ctypes
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            handle = ctypes.windll.kernel32.OpenProcess(
                PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if handle:
                ctypes.windll.kernel32.CloseHandle(handle)
                return True
            return False
        os.kill(int(pid), 0)
        return True
    except Exception:
        return False


def _prune(holders: dict) -> dict:
    now = time.time()
    out = {}
    for pid_s, info in (holders or {}).items():
        try:
            pid = int(pid_s)
        except Exception:
            continue
        ts = float((info or {}).get("ts") or 0)
        if _pid_alive(pid) and (now - ts) < LEASE_STALE_S:
            out[pid_s] = info
    return out


def attach() -> int:
    """Register this process as a user of the shared Bonsai server."""
    with _state_lock():
        data = _read_json(LEASES, {})
        holders = _prune(data.get("holders") or {})
        holders[str(os.getpid())] = {"ts": time.time(), "script": _script_name()}
        data["holders"] = holders
        _write_json(LEASES, data)
        return len(holders)


def detach() -> int:
    """Deregister this process; returns how many holders remain."""
    with _state_lock():
        data = _read_json(LEASES, {})
        holders = _prune(data.get("holders") or {})
        holders.pop(str(os.getpid()), None)
        data["holders"] = holders
        _write_json(LEASES, data)
        return len(holders)


def lease_count() -> int:
    with _state_lock():
        data = _read_json(LEASES, {})
        return len(_prune(data.get("holders") or {}))


def _script_name() -> str:
    try:
        return Path(sys.argv[0]).name or "?"
    except Exception:
        return "?"


# ---------------------------------------------------------------- server info
def note_server(context: int, model: str, started_by_us: bool) -> None:
    """Record what is actually running, so callers stop guessing."""
    with _state_lock():
        _write_json(SERVER_INFO, {
            "context": int(context or 0),
            "model": model,
            "started_by_us": bool(started_by_us),
            "owner_pid": os.getpid() if started_by_us else 0,
            "ts": time.time(),
        })


def server_info() -> dict:
    return _read_json(SERVER_INFO, {})


def should_stop_server() -> bool:
    """Only the process that started it may stop it, and only when alone."""
    info = server_info()
    if not info.get("started_by_us"):
        return False
    if int(info.get("owner_pid") or 0) != os.getpid():
        return False
    return lease_count() == 0


# ---------------------------------------------------------------- fair slot
def _ticket_path() -> Path:
    return PENDING_DIR / f"{time.time_ns():020d}-{os.getpid()}.json"


def _my_ticket() -> Path:
    _ensure_dirs()
    existing = sorted(PENDING_DIR.glob(f"*-{os.getpid()}.json"))
    if existing:
        return existing[0]
    p = _ticket_path()
    p.write_text(json.dumps({"pid": os.getpid(), "script": _script_name(),
                             "ts": time.time()}), encoding="utf-8")
    return p


def _prune_tickets() -> None:
    """Drop tickets left behind by dead or hung callers."""
    now = time.time()
    for f in PENDING_DIR.glob("*.json"):
        try:
            info = json.loads(f.read_text(encoding="utf-8"))
            pid = int(info.get("pid") or 0)
            ts = float(info.get("ts") or 0)
        except Exception:
            pid, ts = 0, 0.0
        if not pid or not _pid_alive(pid) or (now - ts) > STALE_TICKET_S:
            try:
                f.unlink()
            except Exception:
                pass


@contextmanager
def slot(timeout: float = DEFAULT_TIMEOUT, label: str = ""):
    """Hold the single Bonsai slot, fairly, in arrival order.

    Everyone writes a ticket; a caller proceeds only once its ticket is the
    oldest AND it holds the file lock. That is what makes concurrent pipelines
    queue instead of stampeding the one slot.
    """
    _ensure_dirs()
    ticket = _my_ticket()
    fh = open(SLOT_LOCK, "a+b")
    deadline = time.time() + timeout
    waited = 0.0
    try:
        while True:
            _prune_tickets()
            waiting = sorted(PENDING_DIR.glob("*.json"))
            first = waiting[0] if waiting else None
            if first is None or first.name == ticket.name:
                fh.seek(0)
                if _lock(fh, blocking=False):
                    break
            if time.time() > deadline:
                raise TimeoutError(
                    f"bonsai slot not free after {timeout:.0f}s ({label or 'request'})")
            if waited == 0.0:
                queued = max(0, len(waiting) - 1)
                if queued:
                    log(f"queued behind {queued} request(s) ({label or 'request'})")
            time.sleep(0.1)
            waited += 0.1
        if waited >= 1.0:
            log(f"slot acquired after {waited:.1f}s ({label or 'request'})")
        yield
    finally:
        try:
            ticket.unlink()
        except Exception:
            pass
        _unlock(fh)
        fh.close()


def queue_depth() -> int:
    _ensure_dirs()
    return len(list(PENDING_DIR.glob("*.json")))


# ---------------------------------------------------------------- convenience
def queued_chat(messages: list[dict], **kwargs) -> dict:
    """local_bonsai_runtime.chat() but through the shared slot."""
    import local_bonsai_runtime as runtime  # local import: avoid a cycle

    label = f"{len(messages)} msg"
    with slot(label=label):
        return runtime.chat(messages, _skip_slot=True, **kwargs)


@contextmanager
def queued_urlopen(request, timeout: float = 420.0, label: str = ""):
    """urlopen(), but serialised for anything pointed at :8081.

    Drop-in for the pattern every pipeline already uses:

        req = urllib.request.Request(LM_STUDIO_URL, data=data, ...)
        with queued_urlopen(req, timeout=420) as response:
            ...

    Requests to any OTHER host are passed straight through untouched, so this is
    safe to apply to any urlopen call site regardless of where its URL points -
    a stray application to a non-Bonsai URL costs nothing.
    """
    import urllib.request

    url = getattr(request, "full_url", None) or str(request)
    # Short timeouts are liveness probes (a /models or /health check), not
    # generation: queueing those behind a two-minute synthesis would hang the
    # very thing that is supposed to prove the server is alive.
    if str(PORT) not in url or timeout < 30:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            yield response
        return
    with slot(timeout=max(timeout, 60.0), label=label or url.rstrip("/").rsplit("/", 1)[-1]):
        with urllib.request.urlopen(request, timeout=timeout) as response:
            yield response


def message_text(payload: dict) -> str:
    """Assistant text from a chat completion, with a reasoning fallback.

    Bonsai is a REASONING model: it thinks into `reasoning_content` first. When
    its thinking budget is not tiny - or max_tokens is small - the visible answer
    can land in `reasoning_content` with `content` left empty. Callers that read
    only `content` silently get "" and wrongly conclude the model saw nothing
    (this really happened: a correct image description sat in reasoning_content
    while content was '').
    """
    try:
        msg = (payload.get("choices") or [{}])[0].get("message") or {}
        text = str(msg.get("content") or "").strip()
        if text:
            return text
        return str(msg.get("reasoning_content") or "").strip()
    except Exception:
        return ""
