"""Pre-render local Shorts while the parent episode transfers to YouTube.

Short metadata and upload remain gated on the parent upload receipt so the
related-video link is correct at first publication.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from threading import Event


def _queue_row(root: Path, episode_number: int) -> tuple[int, str]:
    status_path = root / "logs" / "queue_status.json"
    try:
        data = json.loads(status_path.read_text(encoding="utf-8"))
        row = (data.get("episodes") or {}).get(str(episode_number), {})
        return status_path.stat().st_mtime_ns, str(row.get("gpu") or "")
    except Exception:
        return 0, ""


def _final_video(episode_dir: Path) -> Path | None:
    try:
        manifest = json.loads((episode_dir / "render_manifest.json").read_text(encoding="utf-8"))
        raw = manifest.get("final_video")
        if not raw:
            return None
        path = Path(raw)
        if not path.is_absolute():
            path = (episode_dir / path).resolve()
        return path if path.is_file() and path.stat().st_size > 1_000_000 else None
    except Exception:
        return None


def _log_tail(path: Path, lines: int = 35) -> str:
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except Exception:
        return ""


def _run_visible_log(command: list[str], cwd: Path, log_path: Path, label: str,
                     state_path: Path | None = None, card_id: str = "") -> int:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    print(f"[SHORTS_PREBUILD] starting {label}", flush=True)
    with log_path.open("a", encoding="utf-8", errors="replace") as log:
        log.write(f"\n--- {label} | {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
        log.flush()
        proc = subprocess.Popen(command, cwd=str(cwd), stdout=log,
                                stderr=subprocess.STDOUT, text=True)
        previous = None
        while proc.poll() is None:
            if state_path and card_id:
                try:
                    state = json.loads(state_path.read_text(encoding="utf-8"))
                    row = state.get("cards", {}).get(card_id, state.get(card_id, {}))
                    current = str(row.get("stage") or row.get("status") or "")
                    if current and current != previous:
                        print(f"[SHORTS_PREBUILD] {card_id}: {current}", flush=True)
                        previous = current
                except Exception:
                    pass
            time.sleep(2)
        rc = int(proc.returncode or 0)
    print(f"[SHORTS_PREBUILD] {label} rc={rc}", flush=True)
    tail = _log_tail(log_path)
    if tail:
        print(tail, flush=True)
    return rc


def _write_result(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", newline="\n",
                                     prefix=path.name + f".{os.getpid()}.", suffix=".tmp",
                                     dir=str(path.parent), delete=False) as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
        tmp = Path(f.name)
    os.replace(tmp, path)


def prebuild_when_gpu_done(episode_dir: Path, episode_number: int,
                           baseline_mtime_ns: int, stop_event: Event) -> dict:
    """Wait for this run's successful GPU render, then build/render Shorts only."""
    episode_dir = Path(episode_dir).resolve()
    root = episode_dir.parents[1]
    result_path = episode_dir / "shorts_prebuild_result.json"
    log_path = episode_dir / "shorts_prebuild.log"
    result = {"episode": int(episode_number), "status": "waiting", "cards": [],
              "reason": "", "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    try:
        while not stop_event.is_set():
            mtime_ns, gpu = _queue_row(root, episode_number)
            if mtime_ns > baseline_mtime_ns and gpu == "done":
                break
            if mtime_ns > baseline_mtime_ns and gpu == "failed":
                result.update(status="not_started", reason="parent GPU render failed")
                _write_result(result_path, result)
                return result
            time.sleep(2)
        if stop_event.is_set():
            result.update(status="not_started", reason="queue ended before successful parent render")
            _write_result(result_path, result)
            return result

        video = _final_video(episode_dir)
        if video is None:
            result.update(status="not_started", reason="queue marked GPU done but validated final MP4 was absent")
            _write_result(result_path, result)
            return result

        shorts_dir = root / "shorts"
        builder = shorts_dir / "shorts_builder.py"
        runner = shorts_dir / "run_shorts_queue.py"
        command = [sys.executable, str(builder), "--episode-dir", str(episode_dir), "--prebuild"]
        rc = _run_visible_log(command, root, log_path, "build unpublished EP%03d Shorts queue" % episode_number)
        if rc:
            result.update(status="failed", reason="shorts_builder exited %d" % rc)
            _write_result(result_path, result)
            return result

        queue_path = shorts_dir / "queue.json"
        queue = json.loads(queue_path.read_text(encoding="utf-8"))
        cards = [c for c in queue.get("cards", [])
                 if Path(c.get("episode_dir", "")).resolve() == episode_dir]
        result["cards"] = [c.get("card_id", "") for c in cards]
        if not cards:
            result.update(status="no_eligible_stories", reason="no story met Shorts eligibility")
            _write_result(result_path, result)
            return result

        state_path = shorts_dir / "queue_state.json"
        rendered = []
        for card in cards:
            card_id = str(card.get("card_id") or "")
            if not card_id:
                continue
            command = [sys.executable, str(runner), "--card-id", card_id, "--through", "render"]
            rc = _run_visible_log(command, root, log_path,
                                  "render %s before parent upload completes" % card_id,
                                  state_path=state_path, card_id=card_id)
            if rc:
                result.update(status="failed", reason="Shorts render failed for %s (rc=%d)" % (card_id, rc),
                              rendered_cards=rendered)
                _write_result(result_path, result)
                return result
            rendered.append(card_id)
            result["rendered_cards"] = list(rendered)
            result["status"] = "rendering"
            _write_result(result_path, result)

        result.update(status="rendered_waiting_for_parent_upload", reason="all Shorts rendered; metadata/upload await parent video ID",
                      rendered_cards=rendered,
                      completed_at=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        _write_result(result_path, result)
        return result
    except Exception as exc:
        result.update(status="failed", reason=f"{type(exc).__name__}: {exc}")
        try:
            _write_result(result_path, result)
        except Exception:
            pass
        print(f"[SHORTS_PREBUILD][FAIL] {result['reason']}", flush=True)
        return result
