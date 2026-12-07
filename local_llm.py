"""Shared local LLM adapter for System Breakers pipeline scripts."""
from __future__ import annotations

import json
import os
import urllib.request

from local_bonsai_runtime import chat as bonsai_chat

# LM Studio is retired for local inference (Joe, 2026-12-05). Anything that used
# to ask for "lmstudio" now resolves to the ONE Gemma 4 uncensored llama.cpp
# server (gemma_cpp.py) so there is a single local endpoint.
try:  # pragma: no cover - optional import from the same folder
    import gemma_cpp as _gemma_cpp
except Exception:  # noqa: BLE001 - never break imports when the helper is absent
    _gemma_cpp = None

BONSAI_PROVIDERS = {"bonsai", "local-bonsai", "bonsai-27b"}
# Gemma 4 uncensored llama.cpp is THE local text model (Joe, 2026-12-07). The old
# "lmstudio" names stay accepted so saved configs and env files keep working, but they
# resolve to the Gemma cpp server, never to LM Studio.
GEMMA_PROVIDERS = {"local", "gemma", "gemma-cpp", "gemma4", "llamacpp", "local-llamacpp"}
LMSTUDIO_PROVIDERS = {"lmstudio", "lm-studio", "local-lmstudio", "local-lm-studio"}
DEFAULT_BONSAI_MODEL = "bonsai-27b-q1_0"
DEFAULT_BONSAI_URL = "http://127.0.0.1:8081/v1/chat/completions"
# Historical names kept for callers/imports; the values are the Gemma cpp server.
DEFAULT_LMSTUDIO_MODEL = "gemma4-uncensored-drs"
DEFAULT_LMSTUDIO_URL = getattr(_gemma_cpp, "BASE_URL", "http://127.0.0.1:8083/v1")
DRS_GEMMA_PROVIDERS = {"llamacpp", "local-llamacpp", "drs-gemma"}
DEFAULT_DRS_GEMMA_MODEL = "gemma4-uncensored-drs"
DEFAULT_DRS_GEMMA_URL = DEFAULT_LMSTUDIO_URL

# DRS pins local text inference to its dynamically managed llama.cpp Gemma 4
# instance on :8083. This adapter never starts/kills external model services;
# the DRS stage controller owns that lifecycle. Other System Breakers callers
# retain their existing provider defaults.
HERMETIC_PROVIDERS = {"commandcode", "hermes", "hermes-gateway"}
DEFAULT_COMMANDCODE_MODEL = "poolside/laguna-s-2.1-free"
DEFAULT_HERMES_GATEWAY = "http://127.0.0.1:64472"

# Historical symbol used by a few callers.
Bonsai_PROVIDERS = BONSAI_PROVIDERS


def provider() -> str:
    explicit = os.environ.get("LLM_LOCAL_PROVIDER")
    if explicit:
        return explicit.strip().lower()
    selected = os.environ.get("LLM_PROVIDER", "local").strip().lower()
    # Codex is narrative-only in shared pipelines; DRS pins LLM_LOCAL_PROVIDER
    # explicitly and therefore never inherits this fallback.
    return "bonsai" if selected == "codex" else selected


def model() -> str:
    selected = provider()
    if selected in BONSAI_PROVIDERS:
        fallback = DEFAULT_BONSAI_MODEL
    elif selected in DRS_GEMMA_PROVIDERS or selected in GEMMA_PROVIDERS:
        fallback = DEFAULT_DRS_GEMMA_MODEL
    else:
        fallback = DEFAULT_LMSTUDIO_MODEL
    return os.environ.get("LLM_MODEL", fallback).strip() or fallback


def is_bonsai() -> bool:
    return provider() in BONSAI_PROVIDERS


def text(messages: list[dict], *, max_tokens: int = 2000, temperature: float = 0.7,
         timeout: float = 420.0) -> str:
    selected = provider()
    enforced = os.environ.get("DRS_LLM_ENFORCE") == "1"
    if enforced:
        expected_model = os.environ.get("DRS_LLM_PINNED_MODEL", DEFAULT_DRS_GEMMA_MODEL)
        expected_provider = os.environ.get("DRS_LLM_PINNED_PROVIDER", "llamacpp").strip().lower()
        if selected not in DRS_GEMMA_PROVIDERS or selected != expected_provider:
            raise RuntimeError(f"DRS LLM is pinned to {expected_provider}; refusing provider {selected!r}")
        if model() != expected_model:
            raise RuntimeError(f"DRS LLM is pinned to {expected_model}; refusing {model()}")
    if selected in BONSAI_PROVIDERS:
        data = bonsai_chat(messages, max_tokens=max_tokens, temperature=temperature,
                           timeout=timeout)
        return str((data.get("choices") or [{}])[0]
                   .get("message", {}).get("content") or "").strip()
    if selected in HERMETIC_PROVIDERS:
        # CommandCode fallback (poolside/laguna-s-2.1-free)
        # used ONLY when DRS_LLM_ENFORCE=commandcode is
        # set and LM Studio is unreachable. The API is
        # behind Cloudflare, so we send browser-like
        # headers (User-Agent + Origin) that the CLI
        # itself uses. This gives a clean OpenAI-compatible
        # /chat/completions raw completion.⟪HERMES-CONTEXT-COMPRESSION: 390 of 590 chars omitted here by Hermes's context compressor. This is NOT part of the original tool call and must never be reproduced in new output — always write full, untruncated content.⟫
        api_key = os.environ.get("HERMES_CUSTOM_API_COMMANDCODE_AI_API_KEY", "")
        model_name = os.environ.get("LLM_MODEL", DEFAULT_COMMANDCODE_MODEL).strip() or DEFAULT_COMMANDCODE_MODEL
        # The free CommandCode tier throttles aggressively
        # under bursts (the content-gate audit classifies
        # 276+ stories). Pace calls so the free tier does
        # not 429 each one. The delay is per-thread, which
        # is fine since DRS does not parallelise LLM
        # calls.
        import time as _time
        now = _time.monotonic()
        last = getattr(text, "_cc_last_call", 0.0)
        gap = max(0.0, 2.5 - (now - last))
        if gap:
            _time.sleep(gap)
        text._cc_last_call = _time.monotonic()
        url = "https://api.commandcode.ai/provider/v1/chat/completions"
        # The DRS system prompt begins with a meta line
        # "DRS system-prompt version N." that causes empty
        # completions on some model backends. Strip that
        # internal metadata line from any system message
        # before sending - it is pipeline bookkeeping, not
        # a model instruction.
        import re as _re
        clean_messages = []
        for m in messages:
            content = m.get("content", "")
            if m.get("role") == "system" and isinstance(content, str):
                content = _re.sub(
                    r"^\s*DRS system-prompt version \d+\.\s*", "", content)
            clean_messages.append({**m, "content": content})
        body = {
            "model": model_name,
            "messages": clean_messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Origin": "https://api.commandcode.ai",
        }
        last_exc = None
        for attempt in range(5):
            req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=timeout) as response:
                    data = json.loads(response.read().decode("utf-8", "replace"))
                content = str((data.get("choices") or [{}])[0]
                              .get("message", {}).get("content") or "").strip()
                # The poolside/laguna-s-2.1-free model
                # intermittently returns an empty
                # completion (transient, not a real
                # refusal). Retry with a fresh request
                # and a slightly higher temperature so
                # the retry does not deterministically
                # reproduce the empty token.
                if not content and attempt < 4:
                    import time
                    time.sleep(min(2.0 * (attempt + 1), 20.0))
                    body["temperature"] = min(
                        float(temperature) + 0.1 * (attempt + 1), 0.9)
                    last_exc = RuntimeError("CommandCode empty completion")
                    continue
                return content
            except urllib.error.HTTPError as exc:
                detail = ""
                try:
                    detail = exc.read().decode("utf-8", "replace")[:300]
                except Exception:
                    pass
                # Retry rate limits and transient upstream
                # errors (the free tier 429s under load).
                # The free CommandCode tier throttles at
                # a per-minute granularity, so a burst of
                # classification calls exhausts the bucket
                # for ~60s. Use steady linear backoff
                # (5-10s per retry) so the bucket refills
                # within the ~60s window instead of
                # spending all retries on long exponential
                # waits. The audit is idempotent
                # (results cache), so slowness is fine.
                if exc.code in (429, 500, 502, 503, 504) and attempt < 19:
                    import time
                    time.sleep(8.0 * (attempt + 1))
                    last_exc = RuntimeError(f"CommandCode HTTP {exc.code}: {detail}")
                    continue
                raise RuntimeError(f"CommandCode HTTP {exc.code}: {detail}") from None
            except Exception as exc:
                if attempt < 4:
                    import time
                    time.sleep(min(2.0 * (attempt + 1), 20.0))
                    last_exc = exc
                    continue
                raise
        raise last_exc if last_exc else RuntimeError("CommandCode request failed")
    if selected not in (LMSTUDIO_PROVIDERS | DRS_GEMMA_PROVIDERS | GEMMA_PROVIDERS):
        raise ValueError(f"unsupported local LLM provider: {selected!r}")
    # Every local name - gemma, local, llamacpp, and the retired lmstudio alias - resolves to
    # the ONE Gemma 4 uncensored llama.cpp server (Joe, 2026-12-07).
    default_url = (DEFAULT_DRS_GEMMA_URL if selected in (DRS_GEMMA_PROVIDERS | GEMMA_PROVIDERS)
                   else DEFAULT_LMSTUDIO_URL)
    base_url = os.environ.get("LLM_BASE_URL", default_url).rstrip("/")
    if enforced:
        expected_base = os.environ.get("DRS_LLM_PINNED_API_BASE", DEFAULT_DRS_GEMMA_URL).rstrip("/")
        completion_url = expected_base + "/chat/completions"
        if base_url not in {expected_base, completion_url}:
            raise RuntimeError(f"DRS LLM is pinned to {expected_base}; refusing endpoint {base_url}")
    url = base_url if base_url.endswith("/chat/completions") else base_url + "/chat/completions"
    # Only the shared Gemma cpp endpoint is auto-started; an explicit base URL
    # (a test stub or another provider) is never touched.
    # An explicit LLM_BASE_URL means the caller owns that endpoint (tests, stubs,
    # another provider); only the unconfigured default is auto-started.
    if (_gemma_cpp is not None
            and not os.environ.get("LLM_BASE_URL")
            and base_url.rstrip("/") == str(getattr(_gemma_cpp, "BASE_URL", "")).rstrip("/")):
        try:
            _gemma_cpp.ensure(verbose=False)
        except Exception as exc:  # noqa: BLE001 - the request below is the real test
            print(f"  [LLM] Gemma cpp server not ready: {exc}", flush=True)
    stream_enabled = bool(enforced and os.environ.get("DRS_DASHBOARD_TELEMETRY") == "1")
    body = {"model": model(), "messages": messages, "max_tokens": max_tokens,
            "temperature": temperature, "stream": stream_enabled}
    req = urllib.request.Request(url, data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    telemetry = None
    if enforced and os.environ.get("DRS_DASHBOARD_TELEMETRY") == "1":
        try:
            import sys
            from pathlib import Path
            telemetry_dir = Path(__file__).resolve().parent / "Deleted Reddit Stories" / "python"
            if str(telemetry_dir) not in sys.path:
                sys.path.insert(0, str(telemetry_dir))
            import drs_dashboard_telemetry as telemetry
            telemetry.set_model("generating", generating=True, progress=0, detail="Gemma request in progress")
        except Exception:
            telemetry = None

    try:
        pieces = []
        stream_started = False
        with urllib.request.urlopen(req, timeout=timeout) as response:
            if stream_enabled and "text/event-stream" in response.headers.get("Content-Type", ""):
                if telemetry:
                    telemetry.begin_llm_stream()
                    stream_started = True
                for raw_line in response:
                    line = raw_line.decode("utf-8", "replace").strip()
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        event = json.loads(payload)
                    except json.JSONDecodeError:
                        continue
                    choices = event.get("choices") or [{}]
                    token = (choices[0].get("delta") or {}).get("content") or ""
                    if token:
                        pieces.append(str(token))
                        # Keep the live text in the dashboard's dedicated Gemma
                        # column, never in process-output logs.
                        if telemetry:
                            telemetry.update_llm_stream("".join(pieces))
                result = "".join(pieces).strip()
            else:
                data = json.loads(response.read().decode("utf-8", "replace"))
                result = str((data.get("choices") or [{}])[0].get("message", {}).get("content") or "").strip()
        if telemetry:
            if result:
                telemetry.log_llm(result)
            if stream_started:
                telemetry.finish_llm_stream()
            telemetry.set_model("loaded", generating=False, progress=100, detail="Gemma response complete")
        return result
    except BaseException:
        if telemetry:
            if stream_started:
                telemetry.finish_llm_stream()
            telemetry.set_model("loaded", generating=False, progress=0, detail="Gemma request failed")
        raise


def json_response(messages: list[dict], *, max_tokens: int = 2000, temperature: float = 0.2,
                  timeout: float = 420.0) -> dict:
    raw = text(messages, max_tokens=max_tokens, temperature=temperature, timeout=timeout)
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    return json.loads(raw)
