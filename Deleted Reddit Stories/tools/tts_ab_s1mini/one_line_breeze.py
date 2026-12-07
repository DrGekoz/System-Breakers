"""Render a single A/B line through Breeze (used by the resilient bash driver)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_breeze as rb  # noqa: E402


def main() -> int:
    line_id = sys.argv[1]
    spec = json.loads((rb.ROOT / "lines.json").read_text(encoding="utf-8"))
    item = next(x for x in spec["lines"] if x["id"] == line_id)
    voice = Path(spec["breeze_ref"])
    out = rb.OUT / f"line_{line_id}.wav"
    rb.OUT.mkdir(parents=True, exist_ok=True)
    if out.exists() and out.stat().st_size > 10000:
        print(f"skip {line_id} (exists) {rb.probe(out):.2f}s")
        return 0
    print(f"[breeze {line_id}] {item['label']} ...", flush=True)
    gen = rb.synth(item["breeze_text"], voice, item.get("breeze_instruction"),
                   out, float(spec["breeze_cfg"]), int(spec["breeze_seed"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
