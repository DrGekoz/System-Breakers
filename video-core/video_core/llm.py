"""LLM access for the pipelines.

GEKZ Radio, The Sauce and Iceberg do **all** LLM work through Hermes: the gateway's
OpenAI-compatible endpoint on 127.0.0.1:8642, authenticated with API_SERVER_KEY. Hermes owns model
selection and routing, so this module never pins a model in that mode.

`GEKZ_LLM_BACKEND=opencode` restores the old direct OpenCode Go pin. It exists only so an old
episode can be reproduced; the pipelines default to Hermes and there is no silent fallback between
the two - an unreachable backend raises.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path

BACKEND = os.environ.get("GEKZ_LLM_BACKEND", "driver").strip().lower()
HERMES_BASE = os.environ.get("GEKZ_HERMES_BASE", "http://127.0.0.1:8642/v1")
HERMES_MODEL = os.environ.get("GEKZ_HERMES_MODEL", "hermes-agent")
LEGACY_BASE = os.environ.get("GEKZ_LLM_BASE", "https://opencode.ai/zen/go/v1")
LEGACY_MODEL = "deepseek-v4.1-flash"

DEFAULT_BASE = HERMES_BASE if BACKEND == "hermes" else LEGACY_BASE
DEFAULT_MODEL = HERMES_MODEL if BACKEND == "hermes" else LEGACY_MODEL
SESSION = os.environ.get("GEKZ_LLM_SESSION", "gekz-video-pipeline")

_ENV_FILE = Path.home() / "AppData/Local/hermes/.env"


def _read_env(name: str) -> str | None:
    if os.environ.get(name):
        return os.environ[name]
    if not _ENV_FILE.is_file():
        return None
    for line in _ENV_FILE.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.strip()
        if line.startswith(f"{name}="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    return None


def api_key() -> str:
    names = (("API_SERVER_KEY", "HERMES_API_SERVER_KEY") if BACKEND == "hermes"
             else ("GEKZ_LLM_KEY", "OPENCODE_GO_API_KEY"))
    for name in names:
        key = _read_env(name)
        if key:
            return key
    raise RuntimeError(
        f"no LLM API key found for backend {BACKEND!r} (looked for {', '.join(names)})")


class LLMError(RuntimeError):
    pass


class DriverPending(BaseException):
    """A request is waiting for the driving session to author an answer.

    Deliberately NOT an Exception: driver mode is a suspend signal, not a failure. Retry loops and
    stage wrappers all catch Exception, and when this was an Exception the script stage burned three
    attempts (producing three temperature variants) and research recorded itself "done" with zero
    claims. Borrowing BaseException makes the run stop, keep its stage pending, and resume cleanly
    once the answers exist.
    """

    def __init__(self, key: str, request: Path, answer: Path) -> None:
        super().__init__(
            f"driver mode: no answer yet for {key}\n"
            f"  request: {request}\n  write the reply to: {answer}")
        self.key = key
        self.request = request
        self.answer = answer


def _driver_root() -> Path:
    root = os.environ.get("GEKZ_LLM_DIR")
    return Path(root) if root else Path.cwd()


def driver_chat(system: str, user: str, temperature: float, max_tokens: int) -> str:
    """Return the authored answer for this exact prompt, or record the request and stop."""
    key = hashlib.sha1(
        f"{system}\x00{user}\x00{temperature:g}\x00{max_tokens}".encode("utf-8")
    ).hexdigest()[:16]
    root = _driver_root()
    answers = root / ".llm-answers"
    requests = root / ".llm-requests"
    answer = answers / f"{key}.txt"
    if answer.is_file():
        return answer.read_text(encoding="utf-8").strip()
    requests.mkdir(parents=True, exist_ok=True)
    request = requests / f"{key}.json"
    if not request.is_file():
        request.write_text(json.dumps({
            "key": key, "system": system, "user": user,
            "temperature": temperature, "max_tokens": max_tokens,
        }, indent=2, ensure_ascii=False), encoding="utf-8")
    raise DriverPending(key, request, answer)


def _close_truncated(text: str) -> dict | None:
    """Parse a JSON reply that a token limit cut off mid-array.

    A reviewer asked for eight verdicts answers seven and a half: rfind('}') then lands
    on the last complete element and the object never closes, so json.loads fails and the
    whole chunk used to be dropped. Close the brackets the model left open, dropping only
    trailing partial elements, so the complete verdicts survive.
    """
    ends = [i for i, ch in enumerate(text) if ch == "}"]
    for candidate_end in [len(text)] + ends[::-1][:4]:
        body = text[:candidate_end]
        if not body:
            break
        stack: list[str] = []
        in_str = esc = False
        for ch in body:
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch in "{[":
                stack.append(ch)
            elif ch in "}]" and stack:
                stack.pop()
        if in_str:
            continue
        closer = "".join("}" if c == "{" else "]" for c in reversed(stack))
        try:
            parsed = json.loads(body + closer)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


class LLM:
    """Minimal chat client with retries and a hard token budget."""

    def __init__(self, base: str = DEFAULT_BASE, model: str = DEFAULT_MODEL,
                 temperature: float = 0.85, max_tokens: int = 8000) -> None:
        self.base = base.rstrip("/")
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        # Hermes chooses the model, so only the legacy pin is enforced.
        if BACKEND != "hermes" and model != DEFAULT_MODEL:
            raise LLMError(f'This pipeline requires {DEFAULT_MODEL}; received {model}')
        self._key = "" if BACKEND == "driver" else api_key()
        self.last_response_model: str | None = None

    def chat(self, system: str, user: str, temperature: float | None = None,
             max_tokens: int | None = None, retries: int = 3) -> str:
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": self.temperature if temperature is None else temperature,
            "max_tokens": max_tokens or self.max_tokens,
        }
        if BACKEND == "driver":
            return driver_chat(system, user,
                               self.temperature if temperature is None else temperature,
                               max_tokens or self.max_tokens)

        body = json.dumps(payload).encode()
        last = "unknown"

        for attempt in range(1, retries + 1):
            req = urllib.request.Request(
                f"{self.base}/chat/completions",
                data=body,
                headers={
                    "Authorization": f"Bearer {self._key}",
                    "Content-Type": "application/json",
                    # Cloudflare fronts the legacy endpoint and rejects urllib's default agent
                    # with 403 / error 1010 before the request is ever routed.
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                                  "Chrome/131.0 Safari/537.36",
                    "Accept": "application/json",
                    **({} if BACKEND == "hermes" else {"x-opencode-session": SESSION}),
                },
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=600) as r:
                    data = json.loads(r.read().decode("utf-8", "replace"))
                self.last_response_model = data.get('model')
                # Hermes reports the model it actually routed to, which is its choice to make.
                if BACKEND != "hermes" and self.last_response_model != self.model:
                    raise LLMError(f'Requested {self.model}, provider returned {self.last_response_model!r}')
                choices = data.get("choices") or []
                if not choices:
                    raise LLMError(f"no choices in response: {str(data)[:300]}")
                content = (choices[0].get("message") or {}).get("content") or ""
                if content.strip():
                    return content.strip()
                # Reasoning models can spend the whole budget thinking and emit no content.
                if attempt < retries:
                    payload["max_tokens"] = int(payload["max_tokens"] * 2)
                    body = json.dumps(payload).encode()
                last = "empty content (all tokens spent on reasoning)"
            except urllib.error.HTTPError as exc:
                detail = exc.read()[:300].decode("utf-8", "replace")
                last = f"HTTP {exc.code}: {detail}"
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
                last = str(exc)

            if attempt < retries:
                time.sleep(2 * attempt)

        raise LLMError(f"LLM call failed after {retries} attempts: {last}")

    def json_call(self, system: str, user: str, temperature: float = 0.6,
                  max_tokens: int | None = None, attempts: int = 2) -> dict:
        """Ask for JSON and parse it, retrying once with a repair instruction."""
        last_raw = ""
        for attempt in range(1, attempts + 1):
            prompt = user
            if attempt > 1:
                prompt = (
                    f"{user}\n\nYour previous reply could not be parsed as JSON. It began:\n"
                    f"{last_raw[:400]}\n\nReturn ONLY a single valid JSON object. Escape every "
                    "quote inside a string, no trailing commas, no commentary before or after."
                )
            raw = self.chat(system, prompt, temperature=temperature, max_tokens=max_tokens)
            last_raw = raw
            text = raw.strip()
            if text.startswith("```"):
                parts = text.split("```")
                if len(parts) >= 3:
                    text = parts[1]
                if text.lstrip().lower().startswith("json"):
                    text = text.lstrip()[4:]
            text = text.strip()
            start, end = text.find("{"), text.rfind("}")
            if start == -1 or end == -1 or end <= start:
                continue
            candidate = text[start : end + 1]
            try:
                return json.loads(candidate)
            except json.JSONDecodeError:
                # A single stray control character is the usual culprit; strip and retry.
                cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", candidate)
                try:
                    return json.loads(cleaned)
                except json.JSONDecodeError:
                    salvaged = _close_truncated(cleaned)
                    if salvaged is not None:
                        return salvaged
                    continue

        raise LLMError(f"could not parse JSON after {attempts} attempts: {last_raw[:400]}")
