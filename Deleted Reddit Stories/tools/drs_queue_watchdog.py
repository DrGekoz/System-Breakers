"""Keep the EP25-EP27 Deleted Reddit Stories production run alive.

The queue runner is a long job (hours per episode: TTS, Synctoon, Remotion,
upload). This watchdog makes it survive the agent session that started it:

* it is launched DETACHED, so it is not a child of any chat session;
* every POLL seconds it checks `logs/queue_status.json` and exits once every
  watched episode reports `upload: done`;
* if no `run_queue.py` process is alive it relaunches the queue for the watched
  episodes. `run_episode.py` starts/stops Gemma and Higgs TTS at their stage
  boundaries; this watchdog must never prestart either model.

Usage (detached from the caller):
    python tools/drs_queue_watchdog.py --episodes 25,26,27
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PY = Path(r"C:/Users/josep/AppData/Local/Programs/Python/Python311/python.exe")
if not PY.exists():
    PY = Path(sys.executable)
STATUS = ROOT / "logs" / "queue_status.json"
LOGS = ROOT / "logs"
POLL = 120
MAX_RELAUNCH = 20


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def _detached(cmd: list[str], logfile: Path) -> None:
    flags = getattr(subprocess, "DETACHED_PROCESS", 0x00000008) | getattr(
        subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
    with logfile.open("a", encoding="utf-8") as fh:
        fh.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} {' '.join(map(str, cmd))}\n")
        fh.flush()
        subprocess.Popen([str(c) for c in cmd], cwd=str(ROOT), stdin=subprocess.DEVNULL,
                         stdout=fh, stderr=subprocess.STDOUT, creationflags=flags)


def _queue_alive() -> bool:
    try:
        out = subprocess.check_output(
            ["wmic", "process", "where", "name='python.exe'", "get", "CommandLine"],
            text=True, stderr=subprocess.DEVNULL)
    except Exception:
        return False
    return any("run_queue.py" in line for line in out.splitlines())


def _status() -> dict:
    try:
        return json.loads(STATUS.read_text(encoding="utf-8"))
    except Exception:
        return {}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episodes", default="25,26,27")
    args = ap.parse_args()
    watched = [x.strip() for x in args.episodes.split(",") if x.strip()]
    log(f"watchdog up; watching EP{', EP'.join(watched)}")

    relaunches = 0
    while True:
        st = _status()
        eps = st.get("episodes") or {}
        done = [e for e in watched if (eps.get(e) or {}).get("upload") == "done"]
        if len(done) == len(watched):
            log(f"all watched episodes published: {done}; watchdog exiting")
            return 0
        # Runtime ownership belongs to run_episode.py. The watchdog only relaunches
        # the pipeline; it never starts a model or touches a live service.
        if not _queue_alive():
            if relaunches >= MAX_RELAUNCH:
                log(f"relaunch cap ({MAX_RELAUNCH}) reached; exiting")
                return 1
            relaunches += 1
            log(f"no queue runner alive - relaunch {relaunches}/{MAX_RELAUNCH}")
            _detached([str(PY), "-u", "python/run_queue.py", "--episodes", args.episodes],
                      LOGS / "queue_watchdog_run.log")
            time.sleep(30)
        else:
            log("queue runner alive" + (f"; published so far: {done}" if done else ""))
        time.sleep(POLL)


if __name__ == "__main__":
    raise SystemExit(main())
