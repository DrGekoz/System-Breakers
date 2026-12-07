"""Canonical episode-kind and provenance checks for DRS pipelines."""
import json
from pathlib import Path


ORIGINAL_KINDS = {"original_fiction", "original_drgekoz"}


def is_original_drgekoz_episode(episode_dir: str | Path) -> bool:
    """Prefer the explicit episode-kind receipt over mutable packaging metadata.

    Packaging metadata can be regenerated or temporarily stale during a resumed
    run. Once episode_kind.json contains a non-empty kind, it is the authoritative
    discriminator. Older episodes without that receipt retain the legacy fallback.
    """
    episode = Path(episode_dir)
    kind_path = episode / "episode_kind.json"
    try:
        kind = str(json.loads(kind_path.read_text(encoding="utf-8")).get("kind") or "").casefold()
        if kind:
            return kind in ORIGINAL_KINDS
    except (OSError, ValueError, TypeError):
        pass
    try:
        meta = json.loads((episode / "description_meta.json").read_text(encoding="utf-8"))
        return meta.get("source_mode") == "original-drgekoz"
    except (OSError, ValueError, TypeError):
        return False