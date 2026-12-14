"""Pastes.io integration for Split Node research bundles."""
from __future__ import annotations
import os
import subprocess
from pathlib import Path


def publish_research_bundle(content: str, title: str, output_dir: str | Path) -> str:
    """Publish a research bundle through the pastes CLI and return its URL.

    Requires either `pastes login` or PASTES_API_KEY. Fail-open for local
    production: callers can continue without a paste URL if publishing is not
    configured, but must log the failure and keep the local Markdown bundle.
    """
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    local = out / "research_bundle.md"
    local.write_text(content, encoding="utf-8")
    cmd = ["pastes", str(local), "--title", title, "--syntax", "markdown", "--no-copy", "--quiet"]
    env = os.environ.copy()
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=45, env=env)
    except Exception as exc:
        print(f"  [PASTES] unavailable: {exc}")
        return ""
    if p.returncode != 0:
        err = (p.stderr or p.stdout or "").strip().replace("\n", " ")[:300]
        print(f"  [PASTES] upload failed: {err}")
        return ""
    url = (p.stdout or "").strip().splitlines()[-1].strip()
    if not url.startswith(("https://pastes.io/", "http://pastes.io/")):
        print("  [PASTES] CLI returned no valid paste URL")
        return ""
    (out / "research_bundle_url.txt").write_text(url + "\n", encoding="utf-8")
    print(f"  [PASTES] research bundle: {url}")
    return url
