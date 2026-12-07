from __future__ import annotations

"""Run the DRS related-video skill in a hidden, interactive Hermes CLI session."""

import argparse
import json
import os
import queue
import re
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import urlopen

SKILL = "drs-shorts-related-episode"
CONNECTED_MARKER = "Browser connected to live Chromium-family browser via CDP"
CONNECT_FAILED_MARKERS = (
    "Browser not connected — start a Chromium-family browser",
    "Browser not connected - start a Chromium-family browser",
    "Port 9222 is not reachable",
    "Could not auto-launch a Chromium-family browser",
)


def find_hermes_cli(env: dict[str, str] | None = None) -> Path:
    env = env or os.environ
    override = env.get("DRS_HERMES_CLI", "").strip()
    if override:
        path = Path(override).expanduser()
        if path.is_file():
            return path
        raise FileNotFoundError(f"DRS_HERMES_CLI does not exist: {path}")
    appdata = Path(env.get("APPDATA", Path.home() / "AppData/Roaming"))
    path = appdata / "uv/tools/hermes-agent/Scripts/hermes.bat"
    if not path.is_file():
        raise FileNotFoundError(f"Hermes CLI launcher not found: {path}")
    return path


def build_task_message(request: dict, result_path: Path) -> str:
    """Create the skill invocation with only the exact current upload pairs."""
    pairs = {
        "episode": request["episode"],
        "parent": request["parent"],
        "shorts": request["shorts"],
    }
    return (
        f"/{SKILL} Link the newly uploaded DRS Short(s) to the correct full episode using "
        "this skill and the current pipeline upload information below. The mapping in this "
        "JSON is authoritative; process only these pairs, one Short at a time. Verify each "
        "Short's identity in Studio, select the exact listed parent episode, click the visible "
        "Save/Save changes button when it is enabled, then reload/reopen and verify the exact "
        "related-video title and ID. If the exact parent is already selected, verify it and "
        "report already_correct. Do not edit any other video, infer a different parent, or "
        "claim success from the click alone. If authentication is required, do not enter or "
        "request a password or verification code; stop and report failure. "
        f"CURRENT DRS UPLOAD PAIRS (JSON): {json.dumps(pairs, ensure_ascii=False, separators=(',', ':'))} "
        "After the browser read-back verification, write this JSON object to this exact path using "
        f"Hermes' file-writing tool: {str(result_path.resolve())}. "
        "Schema: {\"schema\":\"drs.related_video_result.v1\",\"status\":\"complete\","
        "\"parent_video_id\":<exact listed parent ID>,\"outcomes\":[{\"card_id\":<listed card ID>,"
        "\"status\":\"linked\" or \"already_correct\",\"short_video_id\":<exact listed Short ID>,"
        "\"parent_video_id\":<exact listed parent ID>,\"verified\":true,"
        "\\\"evidence\\\":<Studio read-back after reload including the exact parent title and ID>}]} . Include exactly one "
        "outcome for every listed Short. If any pair cannot be verified, write status \"failed\" "
        "and explain the failure in an error field; never mark it complete."
    )


class OutputPump:
    """Read PTY output in the background without persisting page/account contents."""

    _ansi = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07]*(?:\x07|\x1b\\\\)")

    def __init__(self, process):
        self.process = process
        self.chunks: queue.Queue[str] = queue.Queue()
        self.recent = ""
        self.thread = threading.Thread(target=self._read, daemon=True)
        self.thread.start()

    def _read(self):
        while self.process.isalive():
            try:
                chunk = self.process.read(4096)
            except Exception:
                return
            if not chunk:
                continue
            if isinstance(chunk, bytes):
                chunk = chunk.decode("utf-8", errors="replace")
            self.chunks.put(chunk)

    def drain(self) -> str:
        parts = []
        while True:
            try:
                parts.append(self.chunks.get_nowait())
            except queue.Empty:
                break
        cleaned = self._ansi.sub("", "".join(parts))
        if cleaned:
            self.recent = (self.recent + cleaned)[-50000:]
        return cleaned


def _send(process, line: str) -> None:
    process.write(line + "\r")


def _verify_cdp_9222() -> None:
    failures = []
    for host in ("127.0.0.1", "[::1]"):
        try:
            with urlopen(f"http://{host}:9222/json/version", timeout=3) as response:
                info = json.loads(response.read().decode("utf-8"))
            if info.get("webSocketDebuggerUrl") and "Browser" in info:
                return
            failures.append(f"{host}: response was not Chromium CDP")
        except Exception as exc:
            failures.append(f"{host}: {type(exc).__name__}")
    raise RuntimeError("Hermes connected, but Chrome CDP did not verify on port 9222 (" + "; ".join(failures) + ")")


def _wait_for(pump: OutputPump, process, marker: str, timeout: float,
              fail_markers: tuple[str, ...] = ()) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        pump.drain()
        if marker in pump.recent:
            return True
        for failure in fail_markers:
            if failure in pump.recent:
                raise RuntimeError(f"Hermes browser connection failed: {failure}")
        if not process.isalive():
            raise RuntimeError("Hermes CLI exited before completing the requested operation")
        time.sleep(0.2)
    return False


def run(request_path: Path, run_dir: Path, *, timeout: int = 3600) -> int:
    try:
        from winpty import PtyProcess
    except ImportError as exc:
        raise RuntimeError(
            f'YouTube Studio Shorts linking needs pywinpty in its runner Python. '
            f'Install with: "{sys.executable}" -m pip install pywinpty '
            f'(or point DRS_HERMES_PYTHON at a Python that already has it). '
            f'Existing Shorts upload receipts remain resumable.'
        ) from exc

    request = json.loads(request_path.read_text(encoding="utf-8"))
    if request.get("schema") != "drs.related_video_request.v1":
        raise ValueError("Unsupported related-video request schema")
    if not request.get("shorts") or not request.get("parent", {}).get("video_id"):
        raise ValueError("Request must contain at least one Short and a parent episode ID")

    hermes = find_hermes_cli()
    project_root = request_path.resolve().parents[3]
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env["TERM"] = env.get("TERM") or "xterm-256color"
    command = [
        os.environ.get("COMSPEC", "cmd.exe"), "/d", "/c",
        f"{hermes} chat --cli --source tool --skills {SKILL}",
    ]
    print("[HERMES] Starting hidden interactive CLI session", flush=True)
    print("[HERMES] Connecting browser through /browser connect (default CDP port 9222)", flush=True)
    proc = PtyProcess.spawn(command, cwd=str(project_root), env=env, dimensions=(40, 140))
    pump = OutputPump(proc)
    try:
        # Startup can include plugin/skill discovery, so wait before submitting the CLI command.
        time.sleep(5)
        pump.drain()
        _send(proc, "/browser connect")
        if not _wait_for(pump, proc, CONNECTED_MARKER, 90, CONNECT_FAILED_MARKERS):
            raise TimeoutError("Hermes did not confirm a CDP browser connection within 90 seconds")
        endpoint_match = re.search(r"Endpoint:\s*(https?://[^\s]+)", pump.recent)
        if not endpoint_match:
            raise RuntimeError("Hermes confirmed connection but did not report its CDP endpoint")
        port = urlsplit(endpoint_match.group(1)).port
        if port != 9222:
            raise RuntimeError(f"Hermes connected on port {port}, expected 9222")
        _verify_cdp_9222()
        print("[HERMES] Browser connected; invoking DRS related-episode skill", flush=True)

        result_path = run_dir / "result.json"
        result_path.unlink(missing_ok=True)
        _send(proc, build_task_message(request, result_path))
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            pump.drain()
            if result_path.is_file():
                result = json.loads(result_path.read_text(encoding="utf-8"))
                if result.get("schema") != "drs.related_video_result.v1":
                    raise RuntimeError("Hermes wrote an unsupported result receipt")
                if result.get("status") != "complete":
                    raise RuntimeError(f"Hermes did not verify the Related video links: {result.get('error', result.get('status'))}")
                print(f"[HERMES] Verified result receipt written: {result_path}", flush=True)
                return 0
            if not proc.isalive():
                raise RuntimeError("Hermes CLI exited without writing the verified result receipt")
            time.sleep(1)
        raise TimeoutError(f"Hermes did not finish Related video verification within {timeout} seconds")
    finally:
        if proc.isalive():
            try:
                _send(proc, "/exit")
                end_by = time.monotonic() + 12
                while proc.isalive() and time.monotonic() < end_by:
                    pump.drain()
                    time.sleep(0.2)
            finally:
                if proc.isalive():
                    proc.terminate(force=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", required=True, type=Path)
    parser.add_argument("--run-dir", required=True, type=Path)
    parser.add_argument("--timeout", type=int, default=3600)
    args = parser.parse_args()
    try:
        args.run_dir.mkdir(parents=True, exist_ok=True)
        return run(args.request, args.run_dir, timeout=args.timeout)
    except Exception as exc:
        print(f"[HERMES][FAIL] {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
