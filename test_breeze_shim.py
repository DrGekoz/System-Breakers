#!/usr/bin/env python
"""Smoke test for the Breeze shim: cfg routing, voice-id reuse, timings.

Usage: python test_breeze_shim.py

Sends three requests and prints what the shim did:
  1. unlabelled voice  -> chat register, expects cfg 1.0
  2. explicit story    -> expects cfg 3.0 and the same cached voice id reused
  3. short text        -> same voice id again, no re-registration
"""
from __future__ import annotations

import io
import json
import shutil
import sys
import time
import urllib.request
import wave
from pathlib import Path

SHIM = "http://127.0.0.1:8769"
REF_CANDIDATES = [
    Path(r"F:/aaaaaVIBECODING/System Breakers/voice_refs/split_node_joe_williams.wav"),
    Path(r"F:/aaaaaVIBECODING/System Breakers/voice_refs/qwen/joe_williams_10s_downward.wav"),
]
REF = next((p for p in REF_CANDIDATES if p.exists()), REF_CANDIDATES[0])

TEXT = ("I still think about that night. It was three seventeen in the morning when the "
        "footsteps stopped outside my bedroom door. I was alone in the house, and I told "
        "myself it was the pipes, right up until the handle started to turn.")


def post(text: str, voice_label: str, extra: dict | None = None) -> tuple[bytes, float]:
    boundary = "----shimtest"
    buf = io.BytesIO()

    def field(name: str, value: str) -> None:
        buf.write(f"--{boundary}\r\n".encode())
        buf.write(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        buf.write(str(value).encode() + b"\r\n")

    field("text", text)
    for k, v in (extra or {}).items():
        field(k, v)
    buf.write(f"--{boundary}\r\n".encode())
    buf.write(f'Content-Disposition: form-data; name="voice_wav"; '
              f'filename="{voice_label}"\r\n'.encode())
    buf.write(b"Content-Type: audio/wav\r\n\r\n")
    buf.write(REF.read_bytes() + b"\r\n")
    buf.write(f"--{boundary}--\r\n".encode())
    body = buf.getvalue()

    req = urllib.request.Request(
        SHIM + "/tts", data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST")
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=1800) as resp:
        data = resp.read()
    return data, time.time() - t0


def clip_seconds(data: bytes) -> float:
    with wave.open(io.BytesIO(data), "rb") as w:
        return w.getnframes() / float(w.getframerate())


def health() -> dict:
    with urllib.request.urlopen(SHIM + "/health", timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> int:
    if not REF.exists():
        print(f"FAIL: reference missing: {REF}")
        return 1
    h = health()
    print(f"health      : status={h.get('status')} engine={h.get('engine')} "
          f"instances={h.get('instances')} up={h.get('instances_up')}")
    print(f"cfg         : default={h.get('cfg_scale')} story={h.get('cfg_scale_story')} "
          f"chat={h.get('cfg_scale_chat')} max_new={h.get('max_new_tokens')}")
    print(f"backends_ok : {h.get('backends_ok')}")

    # copy so the uploaded filename does not match a register mapping -> chat
    plain = Path(sys.argv[0]).with_name("_chat_ref.wav")
    shutil.copy(REF, plain)
    data, wall = post(TEXT, plain.name)
    print(f"[chat ] wall {wall:.1f}s | clip {clip_seconds(data):.1f}s | {len(data)} bytes")

    data, wall = post(TEXT, REF.name, {"emotion_style": "story"})
    print(f"[story] wall {wall:.1f}s | clip {clip_seconds(data):.1f}s | {len(data)} bytes")

    data, wall = post("Short follow up for the cache check.", REF.name,
                      {"emotion_style": "story"})
    print(f"[again] wall {wall:.1f}s | clip {clip_seconds(data):.1f}s | {len(data)} bytes")

    print("done - check the shim log for the cfg value and the voice registration line")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
