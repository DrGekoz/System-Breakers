"""Poll the Gopeed task until it finishes; log progress every 30 s."""
from __future__ import annotations

import json
import sys
import time
import urllib.request
from pathlib import Path

API = "http://127.0.0.1:49696/api/v1"
TASK = "OFA4OpEddU51pKPEIBQJ_"
ROOT = Path(__file__).resolve().parent.parent
LOG = ROOT / "temp" / "gopeed" / "progress.log"


def get(path: str):
    with urllib.request.urlopen(f"{API}{path}", timeout=20) as r:
        return json.load(r)["data"]


def main() -> int:
    last = 0.0
    started = time.time()
    stall_since = None
    with LOG.open("a", encoding="utf-8") as log:
        while True:
            try:
                task = get(f"/tasks/{TASK}")
            except Exception as exc:  # noqa: BLE001
                log.write(f"[{time.strftime('%H:%M:%S')}] api error: {exc}\n")
                log.flush()
                time.sleep(30)
                continue

            status = task.get("status")
            p = task.get("progress") or {}
            dl = p.get("downloaded") or 0
            speed = p.get("speed") or 0
            used = p.get("used") or 0
            pct = (dl / used * 100) if used else 0
            rate = (dl - last) / 30 if last else 0
            last = dl

            line = (f"[{time.strftime('%H:%M:%S')}] {status} "
                    f"{dl/1e6:.1f}/{used/1e6:.1f} MB ({pct:.1f}%) "
                    f"speed {speed/1e6:.2f} MB/s")
            log.write(line + "\n")
            log.flush()

            if speed == 0 and status == "running":
                stall_since = stall_since or time.time()
            else:
                stall_since = None

            if status == "done":
                log.write("TASK COMPLETE\n")
                return 0
            if status in ("error",):
                log.write(f"TASK ERROR: {task.get('error')}\n")
                return 1
            if stall_since and time.time() - stall_since > 600:
                log.write("STALLED: no speed for 10 min\n")
                return 2
            if time.time() - started > 4 * 3600:
                log.write("TIMEOUT after 4h\n")
                return 3
            time.sleep(30)


if __name__ == "__main__":
    sys.exit(main())
