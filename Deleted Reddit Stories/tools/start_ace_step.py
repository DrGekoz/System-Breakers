"""Launch the official ACE-Step Gradio UI with its REST API enabled.

The shared server provides both the browser UI and the DRS generation API,
so only one ACE-Step model process occupies the GPU.
"""
from __future__ import annotations

import json
import socket
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(r"F:\aaaaaVIBECODING\System Breakers\Deleted Reddit Stories")
BAT = ROOT / "tools" / "DRS ACE-Step Music.bat"
LOG = ROOT / "logs" / "ace_step_webui.log"
PORT = 7860


def listening(port: int = PORT) -> bool:
    with socket.socket() as sock:
        sock.settimeout(1.0)
        try:
            sock.connect(("127.0.0.1", port))
        except OSError:
            return False
    try:
        with urlopen(f"http://127.0.0.1:{port}/health", timeout=2.0) as response:
            payload = json.loads(response.read().decode("utf-8"))
        data = payload.get("data", payload)
        return data.get("status") == "ok" and data.get("service") == "ACE-Step Gradio API"
    except Exception:
        return False


def main() -> int:
    if listening():
        print(f"[ACE] official UI+API already listening on :{PORT}")
        return 0
    if not BAT.is_file():
        print(f"[ACE] launcher missing: {BAT}", file=sys.stderr)
        return 1

    LOG.parent.mkdir(parents=True, exist_ok=True)
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    with LOG.open("a", encoding="utf-8", buffering=1) as log:
        proc = subprocess.Popen(
            ["cmd.exe", "/d", "/c", str(BAT)],
            cwd=str(ROOT), stdin=subprocess.DEVNULL,
            stdout=log, stderr=subprocess.STDOUT, creationflags=flags,
        )
    print(f"[ACE] started official UI+API launcher pid={proc.pid}; log={LOG}")

    # Model initialization is CPU-offloaded and may take a few minutes.
    for _ in range(120):
        time.sleep(3)
        if listening():
            print(f"[ACE] official UI+API ready on http://127.0.0.1:{PORT}")
            return 0
    print(f"[ACE] launcher is still initializing; inspect {LOG}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
