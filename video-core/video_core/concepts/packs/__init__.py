"""Per-show concept packs.

A pack is everything a show needs that another show must not inherit: its label, its copy rules,
and its spine. The engine stays shared; changing one show's pack cannot change another's pictures.

A show with no pack keeps the existing plate engine, so migration is per show and reversible.
"""
from __future__ import annotations

from typing import Any


def pack_for(show: str) -> Any | None:
    """The concept pack for a show, or None when that show has not been migrated yet."""
    if show == "sauce":
        from . import sauce
        return sauce.PACK
    return None


def available() -> list[str]:
    return ["sauce"]
