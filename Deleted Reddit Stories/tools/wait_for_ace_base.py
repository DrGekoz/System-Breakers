"""Wait until the ACE-Step base DiT weight file is completely downloaded."""
from __future__ import annotations

import socket
import time
from pathlib import Path

WEIGHTS = Path(r"F:\aaaaaVIBECODING\ACE-Step-1.5\checkpoints\acestep-v15-base\model.safetensors")
MIN_BYTES = 4_700_000_000
PARTIAL_DIR = WEIGHTS.parent / ".cache" / "huggingface" / "download"
LEGACY_API_PORT = 8321


def legacy_api_is_listening() -> bool:
    with socket.socket() as sock:
        sock.settimeout(0.5)
        try:
            sock.connect(("127.0.0.1", LEGACY_API_PORT))
            return True
        except OSError:
            return False


while True:
    size = WEIGHTS.stat().st_size if WEIGHTS.exists() else 0
    if legacy_api_is_listening():
        print(
            "[ACE] Legacy API is still running on :8321. Stop it before starting "
            "the unified UI+API server to avoid loading two models on the GPU.",
            flush=True,
        )
    elif size >= MIN_BYTES:
        print(f"[ACE] Full 2B base weights ready: {WEIGHTS} ({size:,} bytes)", flush=True)
        break
    else:
        partial = sum(p.stat().st_size for p in PARTIAL_DIR.glob("*.incomplete")) if PARTIAL_DIR.exists() else 0
        print(
            f"[ACE] Waiting for the Full 2B download: {partial:,} bytes received; "
            "start ACE-Step after the download completes. Press Ctrl+C to cancel.",
            flush=True,
        )
    time.sleep(30)

