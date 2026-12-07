"""ACE-Step 1.5 HTTP client for original Deleted Reddit Stories music.

The ACE-Step API server is started separately by tools/DRS ACE-Step Music.bat.
This client submits one text-to-music job, polls it with visible progress, and
copies the returned WAV into the DRS music library. It never falls back to
legacy/downloaded music.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin
from urllib.request import Request, urlopen

DEFAULT_BASE_URL = os.getenv("ACESTEP_API_URL", "http://127.0.0.1:7860").rstrip("/")
DEFAULT_MODEL = os.getenv("ACESTEP_MODEL", "acestep-v15-base")
API_CANDIDATES = ("http://127.0.0.1:7860", "http://127.0.0.1:8321")


def _request(method: str, url: str, payload: dict | None = None, timeout: float = 30.0):
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = Request(url, data=data, headers=headers, method=method)
    with urlopen(req, timeout=timeout) as response:
        body = response.read()
        content_type = response.headers.get("Content-Type", "")
    if "json" in content_type or body[:1] in (b"{", b"["):
        return json.loads(body.decode("utf-8"))
    return body


def _unwrap(response):
    if not isinstance(response, dict):
        return response
    if response.get("code", 200) != 200:
        raise RuntimeError(response.get("error") or f"ACE-Step API error: {response}")
    return response.get("data", response)


def _resolve_base_url(explicit: str | None = None) -> str:
    """Prefer the unified Gradio UI+API, falling back to the legacy API if live."""
    if explicit:
        return explicit.rstrip("/")
    configured = os.getenv("ACESTEP_API_URL")
    if configured:
        return configured.rstrip("/")
    for candidate in API_CANDIDATES:
        try:
            health = _unwrap(_request("GET", f"{candidate}/health", timeout=2.0))
            if isinstance(health, dict) and health.get("status") == "ok":
                return candidate
        except Exception:
            continue
    return DEFAULT_BASE_URL


def _download(url: str, output: Path, timeout: float):
    output.parent.mkdir(parents=True, exist_ok=True)
    req = Request(url, headers={"Accept": "audio/wav,application/octet-stream"})
    with urlopen(req, timeout=timeout) as response, output.open("wb") as stream:
        while True:
            chunk = response.read(1024 * 1024)
            if not chunk:
                break
            stream.write(chunk)


def _result_file(result):
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except json.JSONDecodeError:
            return result if result else None
    if isinstance(result, list):
        return _result_file(result[0]) if result else None
    if isinstance(result, dict):
        if int(result.get("status", 1)) == 2:
            raise RuntimeError(result.get("error") or result.get("message") or str(result))
        return (result.get("url") or result.get("audio_url") or result.get("file") or result.get("path"))
    return None


def generate(
    prompt: str,
    duration: float,
    output: str,
    *,
    model: str = DEFAULT_MODEL,
    seed: int = -1,
    steps: int = 8,
    timeout: float = 3600,
    base_url: str | None = None,
) -> bool:
    """Generate one original WAV through ACE-Step 1.5 and return success."""
    base_url = _resolve_base_url(base_url)
    if duration < 10 or duration > 600:
        raise ValueError("ACE-Step duration must be between 10 and 600 seconds")
    payload = {
        "task_type": "text2music",
        "prompt": prompt,
        "lyrics": "",
        "thinking": False,
        "audio_format": "wav",
        "audio_duration": float(duration),
        "inference_steps": int(steps),
        "model": model,
        "batch_size": 1,
        "use_random_seed": seed < 0,
        "seed": int(seed),
        "use_cot_caption": False,
        "use_cot_language": False,
    }
    print(f"[ACE] submit duration={duration:g}s steps={steps} model={model}", flush=True)
    try:
        created = _unwrap(_request("POST", f"{base_url}/release_task", payload, timeout=30))
    except (HTTPError, URLError, TimeoutError) as exc:
        raise RuntimeError(f"ACE-Step server is unavailable at {base_url}: {exc}") from exc
    task_id = created.get("task_id") if isinstance(created, dict) else None
    if not task_id:
        raise RuntimeError(f"ACE-Step did not return a task_id: {created}")
    print(f"[ACE] task received: {task_id}", flush=True)

    deadline = time.monotonic() + timeout
    last_status = None
    while time.monotonic() < deadline:
        time.sleep(3)
        response = _unwrap(_request("POST", f"{base_url}/query_result", {"task_id_list": [task_id]}, timeout=300))
        item = response[0] if isinstance(response, list) and response else response
        status = int(item.get("status", 0)) if isinstance(item, dict) else 0
        if status != last_status:
            label = {0: "queued/running", 1: "succeeded", 2: "failed"}.get(status, str(status))
            print(f"[ACE] progress status={status} ({label})", flush=True)
            last_status = status
        if status == 2:
            raise RuntimeError(item.get("error") or item.get("message") or f"ACE-Step task failed: {item}")
        if status != 1:
            continue
        file_ref = _result_file(item.get("result") if isinstance(item, dict) else item)
        if not file_ref:
            raise RuntimeError(f"ACE-Step succeeded without an audio file: {item}")
        if file_ref.startswith("http://") or file_ref.startswith("https://"):
            audio_url = file_ref
        elif file_ref.startswith("/"):
            audio_url = f"{base_url}{file_ref}"
        else:
            audio_url = urljoin(f"{base_url}/", file_ref)
        target = Path(output)
        print(f"[ACE] downloading {audio_url}", flush=True)
        _download(audio_url, target, timeout=120)
        if target.stat().st_size < 10_000:
            raise RuntimeError(f"ACE-Step returned an unexpectedly small file: {target}")
        print(f"[ACE] wrote {target} ({target.stat().st_size:,} bytes)", flush=True)
        return True
    raise TimeoutError(f"ACE-Step task {task_id} exceeded {timeout:g}s")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("prompt")
    parser.add_argument("output", type=Path)
    parser.add_argument("--duration", type=float, default=30)
    parser.add_argument("--seed", type=int, default=-1)
    parser.add_argument("--steps", type=int, default=8)
    args = parser.parse_args()
    generate(args.prompt, args.duration, str(args.output), seed=args.seed, steps=args.steps)
