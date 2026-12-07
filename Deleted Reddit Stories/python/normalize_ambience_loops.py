"""Normalize existing ambience cache assets; never recreate deleted files."""
from __future__ import annotations
import sfx_mix


def main() -> int:
    summary = sfx_mix.normalize_ambience_cache()
    print(f"[DONE] normalized={summary['normalized']} rewritten={summary['rewritten']} "
          f"loop_normalized={summary['loop_normalized']} "
          f"loop_rewritten={summary['loop_rewritten']} "
          f"target={summary['target_lufs']} LUFS, "
          f"mix={summary['target_mix_db']} dB, duck={summary['target_duck_db']} dB")
    if summary.get("missing_index_files"):
        raise RuntimeError("missing indexed ambience assets; deleted files were not restored")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
