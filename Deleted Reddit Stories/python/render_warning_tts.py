"""Legacy CLI entry point; standalone warning TTS is not part of DRS rendering."""
from __future__ import annotations
import argparse
import sys


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Legacy, disabled standalone TTS entry point")
    parser.add_argument("--episode")
    parser.add_argument("--text")
    parser.add_argument("--output")
    parser.add_argument("--voice")
    parser.parse_known_args(argv)
    print("Standalone warning TTS is not supported by the episode pipeline.", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
