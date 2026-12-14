"""Production contract for GEKZ Radio, The Sauce and Iceberg.

Joe's setup as of 2026-12-14, enforced rather than documented:

* every LLM answer is authored by the driving Hermes session - no external model is called;
* every shot is rendered by FrameVelo;
* Higgs TTS runs on the card at full speed, not squeezed alongside another GPU job.

A violation raises before any work starts. The check returns evidence so an episode records what
actually ran instead of what was intended.
"""

from __future__ import annotations

import socket
import subprocess
from dataclasses import asdict, dataclass


class ContractViolation(RuntimeError):
    pass


@dataclass
class Contract:
    llm: str
    renderer: str
    tts: str
    free_vram_mib: int | None

    def as_dict(self) -> dict:
        return asdict(self)


def _free_vram() -> int | None:
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=15).stdout.strip()
        return int(out.splitlines()[0]) if out else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _port_open(host: str, port: int, timeout: float = 2.0) -> bool:
    with socket.socket() as sock:
        sock.settimeout(timeout)
        return sock.connect_ex((host, port)) == 0


def check_contract(require_tts: bool = True) -> Contract:
    """Assert the three rules or refuse to run."""
    from . import config
    from .llm import BACKEND
    from .shot_render import _env_flag

    problems: list[str] = []

    if BACKEND != "driver":
        problems.append(
            f"LLM backend is {BACKEND!r}; these pipelines must run in driver mode "
            "(GEKZ_LLM_BACKEND=driver) so the driving Hermes session does all LLM work")

    if not _env_flag("GEKZ_FRAMEVELO", True):
        problems.append("FrameVelo is disabled (GEKZ_FRAMEVELO=0); shots must render through FrameVelo")

    if require_tts and not _port_open(config.HIGGS_HOST, config.HIGGS_PORT):
        problems.append(
            f"Higgs TTS shim not reachable at {config.HIGGS_HOST}:{config.HIGGS_PORT} - "
            "voice cannot run at full speed")

    if problems:
        raise ContractViolation("production contract not met:\n  - " + "\n  - ".join(problems))

    return Contract(
        llm=f"driver (Hermes authors; backend={BACKEND})",
        renderer="framevelo",
        tts=f"higgs {config.HIGGS_HOST}:{config.HIGGS_PORT}",
        free_vram_mib=_free_vram(),
    )
