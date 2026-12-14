#!/usr/bin/env python3
"""Wait for Blender to finish, restore the voice backend, then produce all three episodes.

Runs unattended. Blender is never touched: this only watches for VRAM to come back.

    python scripts/run_all_episodes.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

VIDEO_CORE = Path(__file__).resolve().parents[1]
PY = sys.executable
HIGGS_DIR = Path("F:/aaaaaVIBECODING/HiggsTTS")

sys.path.insert(0, str(VIDEO_CORE))
from video_core.config import HIGGS_MIN_FREE_VRAM_MIB  # noqa: E402
from video_core.voice import free_vram_mib  # noqa: E402

VRAM_FREE_TARGET_MIB = 3500   # what the desktop alone sits at once Blender is gone
POLL_SECONDS = 60
MAX_WAIT_HOURS = 8.0

SHOWS = [("radio", 1), ("sauce", 1), ("iceberg", 1)]


def gpu_used_mib() -> int | None:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=30,
        )
        return int(out.stdout.strip().splitlines()[0])
    except (subprocess.SubprocessError, ValueError, IndexError):
        return None


def blender_running() -> bool:
    out = subprocess.run(
        ["wmic", "process", "where", "name='blender.exe'", "get", "ProcessId"],
        capture_output=True, text=True, timeout=30,
    ).stdout
    return any(line.strip().isdigit() for line in out.splitlines())


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def wait_for_vram() -> bool:
    """Blender is the real signal; a VRAM threshold is not.

    Once Higgs is loaded it legitimately holds ~4.2 GB of an 8 GB card, so waiting for
    "low" VRAM never resolves. What matters is whether the other heavy app has finished.
    """
    deadline = time.time() + MAX_WAIT_HOURS * 3600
    warned = False
    while time.time() < deadline:
        used = gpu_used_mib()
        busy = blender_running()
        if not busy:
            log(f"Blender has finished (vram={used} MiB) - starting")
            return True
        if not warned:
            log(f"waiting for Blender to finish (vram={used} MiB, blender={busy})")
            warned = True
        time.sleep(POLL_SECONDS)
    log("timed out waiting for Blender")
    return False


def start_higgs() -> bool:
    # The stack is shared with DRS. Reuse it if healthy, and never restart an
    # occupied service from this show scheduler.
    try:
        with urllib.request.urlopen("http://127.0.0.1:8769/health", timeout=5) as r:
            if json.load(r).get("backend_ok"):
                log("Reusing the healthy Higgs service")
                return True
    except OSError:
        pass
    import socket
    for port in (8769, 8090):
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=1):
                log(f"Higgs port {port} is occupied; not restarting a shared service")
                return False
        except OSError:
            continue
    # Card gkzdl01 (2026-12-09): the 4B Q8_0 model needs ~5.1 GB and the desktop baseline
    # holds ~1.7 GB of the 8 GB card. Launching into ~1.8 GB of headroom is what killed the
    # backend mid-clip on 2026-12-07 (WinError 10054 from the shim, "-1" from the stage), so
    # refuse up front with the number instead of discovering it at clip 10 of 68. A local LLM
    # server still holding the card is the usual cause - it must be stopped first, because
    # the GPU stages are serial by design.
    floor = HIGGS_MIN_FREE_VRAM_MIB
    free = free_vram_mib()
    if floor and free is not None and free < floor:
        log(f"refusing to start Higgs: only {free} MiB VRAM free, floor is {floor} MiB "
            f"(stop the local LLM server / GPU-heavy apps first)")
        return False
    log(f"starting Higgs TTS backend (free VRAM {free} MiB)")
    subprocess.run([PY, str(HIGGS_DIR / "higgs_service.py"), "start"],
                   capture_output=True, check=True, timeout=600)
    for _ in range(40):
        try:
            with urllib.request.urlopen("http://127.0.0.1:8769/health", timeout=5) as r:
                data = json.loads(r.read().decode("utf-8", "replace"))
            if data.get("status") == "ok" and data.get("backend_ok"):
                log("Higgs healthy")
                return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(5)
    log("Higgs did not come up healthy")
    return False


def probe_voice() -> bool:
    """One short line, timed. If this is slow the episodes cannot finish."""
    code = (
        "import sys, time; sys.path.insert(0, %r)\n"
        "from pathlib import Path\n"
        "from video_core.voice import HiggsVoice, measure_duration\n"
        "out = Path('C:/Users/josep/AppData/Local/hermes/cache/scratch/voiceprobe')\n"
        "out.mkdir(parents=True, exist_ok=True)\n"
        "v = HiggsVoice(); v.ensure_ready()\n"
        "t0 = time.time()\n"
        "v.speak('This is a speed check.', out/'p.wav', instruction='excited', seed=42)\n"
        "print(round(time.time()-t0, 1), round(measure_duration(out/'p.wav'), 2))\n"
    ) % str(VIDEO_CORE)
    r = subprocess.run([PY, "-c", code], capture_output=True, text=True, timeout=900)
    if r.returncode != 0:
        log(f"voice probe failed: {(r.stderr or '')[-300:]}")
        return False
    log(f"voice probe: {r.stdout.strip()} (seconds to synth, audio length)")
    try:
        elapsed = float(r.stdout.strip().split()[0])
    except (ValueError, IndexError):
        return True
    if elapsed > 90:
        log(f"voice still slow ({elapsed}s) - not starting episodes")
        return False
    return True


def run_episode(show: str, number: int) -> tuple[bool, str]:
    log(f"=== {show} ep{number:03d} ===")
    r = subprocess.run(
        [PY, "-m", "video_core.episode", "--show", show, "--episode", str(number)],
        capture_output=True, text=True, cwd=str(VIDEO_CORE), timeout=6 * 3600,
    )
    (VIDEO_CORE / "logs").mkdir(exist_ok=True)
    (VIDEO_CORE / "logs" / f"{show}_ep{number:03d}.log").write_text(
        (r.stdout or "") + "\n---STDERR---\n" + (r.stderr or ""), encoding="utf-8")
    if r.returncode != 0:
        tail = (r.stderr or r.stdout or "")[-500:]
        log(f"{show} FAILED: {tail}")
        return False, tail
    for line in (r.stdout or "").splitlines():
        if line.startswith(("  \"", "{", "}")):
            log(f"  {line}")
    return True, ""


def main() -> int:
    if not wait_for_vram():
        return 1
    if not start_higgs():
        return 1
    if not probe_voice():
        log("aborting: voice backend still degraded")
        return 1

    results = {}
    for show, number in SHOWS:
        ok, detail = run_episode(show, number)
        results[show] = {"ok": ok, "detail": detail}
        if not ok:
            log(f"{show}: continuing to next show")

    log("=== summary ===")
    for show, res in results.items():
        log(f"  {show}: {'OK' if res['ok'] else 'FAILED'}")
    return 0 if all(r["ok"] for r in results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
