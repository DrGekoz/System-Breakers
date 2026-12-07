"""Authoritative DRS LLM routing to the DRS-owned llama.cpp Gemma server."""
from __future__ import annotations

import os
from collections.abc import MutableMapping

DRS_LLM_PROVIDER = "llamacpp"
DRS_LLM_MODEL = "gemma4-uncensored-drs"
DRS_LLM_CONTEXT = 16384
DRS_LLM_PORT = 8083
DRS_LLM_API_BASE = f"http://127.0.0.1:{DRS_LLM_PORT}/v1"
DRS_LLM_BASE_URL = DRS_LLM_API_BASE + "/chat/completions"


def configure_drs_llm(environ: MutableMapping[str, str] | None = None) -> dict[str, str]:
    """Pin all DRS child processes to the dedicated custom Gemma server.

    This only sets routing. The episode runtime owns model start/stop around
    stage transitions; importing a production helper never starts a server.
    There is deliberately no LM Studio, Bonsai, or cloud fallback.
    """
    env = os.environ if environ is None else environ
    env["LLM_PROVIDER"] = DRS_LLM_PROVIDER
    env["LLM_LOCAL_PROVIDER"] = DRS_LLM_PROVIDER
    env["LLM_MODEL"] = DRS_LLM_MODEL
    env["LLM_BASE_URL"] = DRS_LLM_API_BASE
    env["DRS_LLM_PROVIDER"] = DRS_LLM_PROVIDER
    env["DRS_LLM_MODEL"] = DRS_LLM_MODEL
    env["DRS_LLM_API_BASE"] = DRS_LLM_API_BASE
    env["DRS_LLM_BASE_URL"] = DRS_LLM_BASE_URL
    env["DRS_LLM_CONTEXT"] = str(DRS_LLM_CONTEXT)
    env["DRS_LLM_ENFORCE"] = "1"
    env["DRS_LLM_PINNED_MODEL"] = DRS_LLM_MODEL
    env["DRS_LLM_PINNED_PROVIDER"] = DRS_LLM_PROVIDER
    env["DRS_LLM_PINNED_API_BASE"] = DRS_LLM_API_BASE
    env["DRS_SAFETY_MODEL"] = DRS_LLM_MODEL
    env["DRS_SAFETY_LM_URL"] = DRS_LLM_BASE_URL
    env["BREEZE_EMOTION_MODEL"] = DRS_LLM_MODEL
    env["BREEZE_EMOTION_URL"] = DRS_LLM_BASE_URL
    env.pop("Bonsai_PIPELINE_CONTEXT", None)
    env.pop("Bonsai_PIPELINE_MODEL", None)
    env.pop("DRS_LLM_ENFORCE_FALLBACK", None)
    return {
        "provider": DRS_LLM_PROVIDER,
        "model": DRS_LLM_MODEL,
        "base_url": DRS_LLM_API_BASE,
        "completion_url": DRS_LLM_BASE_URL,
        "context": str(DRS_LLM_CONTEXT),
    }


def verify_loaded_model(timeout: float = 5.0) -> dict:
    """Verify the DRS-owned llama.cpp server exposes the pinned Gemma alias."""
    import json
    import urllib.request

    url = DRS_LLM_API_BASE + "/models"
    with urllib.request.urlopen(url, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8", "replace"))
    rows = payload.get("data") or []
    selected = next((row for row in rows if row.get("id") == DRS_LLM_MODEL), None)
    if selected is None:
        models = [str(row.get("id") or "") for row in rows if isinstance(row, dict)]
        raise RuntimeError(
            f"required DRS Gemma model is not loaded at {DRS_LLM_API_BASE}: "
            f"expected {DRS_LLM_MODEL}, got {models}")
    return {"provider": DRS_LLM_PROVIDER, "model": selected["id"],
            "state": "loaded", "base_url": DRS_LLM_BASE_URL}
