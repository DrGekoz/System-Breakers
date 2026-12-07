"""Legacy entry point for the generalized manual card renderer.

No rendering occurs at import time. Supply --episode and --part explicitly.
"""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
if str(TOOLS) not in sys.path:
    sys.path.insert(0, str(TOOLS))

if __name__ == "__main__":
    from render_fixed_card import main
    raise SystemExit(main())
