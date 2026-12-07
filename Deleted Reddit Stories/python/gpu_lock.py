"""Serialized GPU inference/render arbitration for Deleted Reddit Stories.

DRS dynamically starts its private llama.cpp Gemma 4 instance for local text
inference and its DRS Higgs stack for TTS. Only one DRS GPU consumer is loaded
at a time. The episode runtime switches and unloads exact DRS-owned PIDs at
stage boundaries; it never force-stops unrelated shared services.

The lock context is still required for queue/episode serialization and stale-
holder recovery, but it is complemented by explicit process lifecycle control.
"""
from __future__ import annotations

import contextlib
import json
import os
import subprocess
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_local = threading.local()
LOCK_DIR = ROOT / "cache" / "gpu"
LOCK_FILE = LOCK_DIR / "holder.json"
STALE_AFTER_S = 6 * 3600          # a holder with no heartbeat for 6h is dead
HEARTBEAT_EVERY_S = 20
# Give up waiting after 12h. A 66-minute episode's `segments` stage
# legitimately holds the card for ~30-40 min of Synctoon/Remotion
# rendering; the prep-ahead lane for the NEXT episode must be able to
# wait that out instead of timing out at 4h (ep024 died this way
# 2026-10-06: its scrape+package waited behind ep022's segments and
# hit the 4h DEFAULT_WAIT_S). 12h covers even a multi-episode backlog
# while reap_stale() still clears genuinely-dead (no-heartbeat) holders
# after 6h, so a crashed holder cannot wedge the card for 12h.
DEFAULT_WAIT_S = 12 * 3600

# Which stages call local Gemma via DRS llama.cpp (:8083) and which use Higgs (:8769).
# Sound planning and voice-action selection are LLM-only; approved SFX resolution
# is source-only and does not invoke AudioGen.
_LM_STAGES = {"scrape", "package", "thumbnail", "sound"}
# `prepare` and `segments` synthesize with Higgs; the runtime unloads Gemma before starting it.
_BREEZE_STAGES = {"prepare", "segments"}
# Shorts encode with HEVC NVENC. Serialize them against all other DRS GPU users.
_RENDER_STAGES = {"short_bg_clip", "short_render"}


def kind_for(stage: str) -> str | None:
    """Which consumer a stage needs, or None when it needs no card at all.

    publish runs neither (template-driven description, no LLM, no TTS) - it must
    return None so run_episode skips the lock instead of inventing a consumer.
    """
    if stage in _LM_STAGES and stage in _BREEZE_STAGES:
        return "mixed"          # prepare: LLM copy first, TTS batch after
    if stage in _LM_STAGES:
        return "lm"
    if stage in _BREEZE_STAGES:
        return "breeze"
    return None


def stages_needing(kind: str) -> set[str]:
    if kind in ("lm", "lmstudio", "llm"):
        return set(_LM_STAGES)
    if kind in ("breeze", "tts"):
        return set(_BREEZE_STAGES)
    if kind in ("nvenc", "render", "encoder"):
        return set(_RENDER_STAGES)
    raise ValueError(f"unknown GPU consumer kind: {kind!r}")


def _mine(held: dict | None) -> bool:
    """True when this exact (pid, thread) is the recorded holder."""
    if not held:
        return False
    if int(held.get("pid") or 0) != os.getpid():
        return False
    tid = held.get("tid")
    return tid is None or int(tid) == threading.get_ident()


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        # tasklist is present on every Windows box and needs no admin.
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH", "/FO", "CSV"],
                             capture_output=True, text=True, timeout=60)
        return "No tasks" not in (out.stdout or "")
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def read_holder() -> dict | None:
    try:
        data = json.loads(LOCK_FILE.read_text(encoding="utf-8"))
    except Exception:
        return None
    return data or None


def reap_stale() -> dict | None:
    """Clear a lock whose holder is gone or whose heartbeat went cold.

    Without this, a pipeline killed mid-stage (OOM, reboot, manual stop) leaves
    a lock file that blocks every later run forever.
    """
    h = read_holder()
    if not h:
        return None
    pid = int(h.get("pid") or 0)
    age = time.time() - float(h.get("heartbeat") or 0)
    if _mine(h):
        return h
    if _pid_alive(pid) and age < STALE_AFTER_S:
        return h
    with contextlib.suppress(Exception):
        LOCK_FILE.unlink()
    print(f"[GPU] reaped stale lock: pid={pid} alive={_pid_alive(pid)} age={age:.0f}s",
          flush=True)
    return None


def _write(holder: dict) -> None:
    LOCK_DIR.mkdir(parents=True, exist_ok=True)
    tmp = LOCK_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(holder, indent=2), encoding="utf-8")
    tmp.replace(LOCK_FILE)          # atomic: a reader never sees a half file


@contextlib.contextmanager
def hold(kind: str, note: str = "", wait_s: int = DEFAULT_WAIT_S, poll_s: float = 5.0):
    """Reserve the GPU for `kind` ("lm", "breeze", or "nvenc") for the block's duration.

    Blocks (does not fail) while another DRS stage holds the card. The runtime
        starts only the needed DRS-owned model after acquiring this lock and unloads
        it at the next consumer boundary.
    """
    want = stages_needing(kind)
    deadline = time.time() + wait_s
    announced = False

    # Re-entrancy is counted per THREAD, not per process: nesting hold() inside
    # hold() in one thread is legitimate and must not deadlock against itself,
    # but a second thread in the same process is a real second consumer and has
    # to wait like any other. Keying on os.getpid() alone let both through.
    depth = getattr(_local, "depth", 0)
    if depth == 0:
        while True:
            reap_stale()
            held = read_holder()
            # Ownership is (pid, thread): two threads in ONE process are two
            # consumers and must queue. PID-only matching let both through.
            if held is None or _mine(held):
                break
            if time.time() > deadline:
                raise TimeoutError(
                    f"[GPU] timed out after {wait_s}s waiting for {held.get('kind')!r} "
                    f"(pid {held.get('pid')}, note={held.get('note')!r}). "
                    f"Clear cache/gpu/holder.json or re-run once that run finishes."
                )
            if not announced:
                print(f"[GPU] waiting for {held.get('kind')!r} "
                      f"(pid {held.get('pid')}, note={held.get('note')!r}) - it holds "
                      f"the card until it finishes {sorted(held.get('stages') or [])}",
                      flush=True)
                announced = True
            time.sleep(poll_s)
    else:
        _local.depth = depth + 1
    holder = {"kind": kind, "pid": os.getpid(), "tid": threading.get_ident(),
              "note": note,
              "stages": sorted(want), "acquired": time.time(),
              "heartbeat": time.time()}
    _write(holder)
    if depth == 0:
        print(f"[GPU] acquired by {kind} (pid {os.getpid()}) for {note or 'stage'} "
              f"stages={sorted(want)}", flush=True)
    # Keepalive: the heartbeat was written once at acquire and never refreshed,
    # so any hold longer than STALE_AFTER_S looked abandoned and another lane
    # would reap the lock out from under a job that was still running. Measured
    # on ep20: a 55s TTS regeneration sat "held" with a frozen heartbeat for
    # 14 minutes while Higgs was at 89% GPU. A daemon thread re-touches the
    # holder record so a long generation keeps the card legitimately.
    stop_keepalive = threading.Event()

    def _keepalive():
        while not stop_keepalive.wait(HEARTBEAT_EVERY_S):
            try:
                if depth == 0:
                    _touch()
            except Exception:
                pass

    ka = None
    if depth == 0:
        ka = threading.Thread(target=_keepalive, daemon=True, name="gpu-lock-keepalive")
        ka.start()
    try:
        yield holder
    finally:
        stop_keepalive.set()
        if ka is not None:
            ka.join(timeout=2.0)
        if depth == 0:
            cur = read_holder() or {}
            if _mine(cur):
                with contextlib.suppress(Exception):
                    LOCK_FILE.unlink()
            print(f"[GPU] released by {kind} (pid {os.getpid()})", flush=True)
        else:
            _local.depth = depth


def _touch() -> None:
    h = read_holder()
    if h and int(h.get("pid") or 0) == os.getpid():
        h["heartbeat"] = time.time()
        _write(h)


def status() -> str:
    h = reap_stale()
    if not h:
        return f"[GPU] free (last check {time.strftime('%H:%M:%S')})"
    age = time.time() - float(h.get("heartbeat") or 0)
    return (f"[GPU] HELD by {h.get('kind')} pid={h.get('pid')} "
            f"stages={h.get('stages')} age={age:.0f}s note={h.get('note')!r}")


def gpu_free_mib() -> int | None:
    """Free VRAM in MiB, or None if nvidia-smi is unavailable."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=30)
        return int(out.stdout.strip().splitlines()[0])
    except Exception:
        return None


if __name__ == "__main__":
    print(status())
    free = gpu_free_mib()
    print(f"[GPU] free VRAM: {free} MiB" if free is not None else "[GPU] nvidia-smi unavailable")