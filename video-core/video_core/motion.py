"""The single motion seam: pick a move, render it, audit it.

Motion-director (MIT, sharbelxyz) is used as an installed skill, never vendored. This module
adds the three things a pipeline needs that the skill's own CLI does not:

  * a Windows-safe child environment (npm/npx are .cmd shims; MSYS PATH entries are
    unusable by native node, so PATH is converted before every spawn),
  * audit-by-default (a render is not accepted until ffprobe agrees with the request),
  * beat -> move selection with the four-second spacing rule.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from . import config

SKILL_DIR = Path(
    os.environ.get(
        "MOTION_DIRECTOR_SKILL",
        str(Path.home() / "AppData/Local/hermes/skills/creative/motion-director"),
    )
)
BRAND_ROOT = config.VIDEO_CORE / "video_core" / "brand"

MIN_MOVE_SPACING_SEC = 4.0

# Catalogue categories, mapped to the kind of thing being said.
CATEGORY_HINTS: dict[str, tuple[str, ...]] = {
    "data": ("number", "count", "percent", "stat", "ranking", "compare", "chart", "growth"),
    "dev": ("repo", "code", "pull request", "deploy", "api", "terminal", "log", "commit"),
    "ai": ("model", "agent", "prompt", "token", "inference", "fine-tune", "benchmark"),
    "explain": ("step", "framework", "pros", "cons", "verdict", "list", "parts", "reveal"),
    "system": ("notification", "setting", "shortcut", "window", "os", "desktop", "phone"),
    "productivity": ("doc", "email", "calendar", "task", "file", "meeting", "search"),
    "business": ("price", "invoice", "payment", "deal", "cart", "order", "hire"),
    "social": ("post", "comment", "dm", "follow", "story", "poll", "reaction"),
    "creator": ("video", "channel", "caption", "thumbnail", "chapter", "podcast"),
    "paper": ("paper", "document", "letter", "receipt", "certificate", "book"),
}


def _win_path(path_value: str) -> str:
    """Convert MSYS-style PATH entries (/c/Users/...) to Windows form (C:/Users/...)."""
    out: list[str] = []
    for part in path_value.split(os.pathsep):
        if not part:
            continue
        m = re.match(r"^/([a-zA-Z])/(.*)$", part)
        out.append(f"{m.group(1).upper()}:/{m.group(2)}" if m else part)
    return os.pathsep.join(out)


def child_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ)
    env["PATH"] = _win_path(env.get("PATH", ""))
    # motion-director strips these itself; belt and braces.
    for key in ("GEMINI_API_KEY", "HEY_API_KEY"):
        env.pop(key, None)
    if extra:
        env.update(extra)
    return env


def run_md(script: str, args: list[str], timeout: int = 1800, cwd: Path | None = None) -> subprocess.CompletedProcess:
    script_path = SKILL_DIR / "scripts" / script
    if not script_path.is_file():
        raise FileNotFoundError(f"motion-director script missing: {script_path}")
    return subprocess.run(
        ["node", str(script_path), *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        env=child_env(),
        cwd=str(cwd or SKILL_DIR),
    )


# --------------------------------------------------------------------------- data


@dataclass(frozen=True)
class Move:
    id: str
    category: str
    uses: tuple[str, ...]
    alpha: bool
    formats: tuple[str, ...]
    duration_sec: float
    when: str
    var_keys: tuple[str, ...] = ()
    defaults: dict = field(default_factory=dict)

    @property
    def is_overlay(self) -> bool:
        return self.alpha


@dataclass(frozen=True)
class Placement:
    """One scheduled move, bound to a moment in the episode."""

    move_id: str
    at_sec: float
    duration_sec: float
    vars: dict
    overlay: bool
    reason: str = ""


class MotionDirector:
    def __init__(self, skill_dir: Path | None = None, brand_root: Path | None = None) -> None:
        self.skill_dir = Path(skill_dir or SKILL_DIR)
        self.brand_root = Path(brand_root or BRAND_ROOT)
        self._moves: dict[str, Move] | None = None

    # -- setup -----------------------------------------------------------

    def check_setup(self, fix: bool = False) -> tuple[bool, str]:
        args = ["--fix"] if fix else []
        try:
            r = run_md("check-setup.mjs", args, timeout=1800 if fix else 240)
        except FileNotFoundError as exc:
            return False, str(exc)
        text = (r.stdout or "") + (r.stderr or "")
        return r.returncode == 0, text

    def brand(self, show: str) -> Path:
        slug = {"radio": "gekz-radio", "sauce": "the-sauce", "iceberg": "iceberg-videos"}.get(show, show)
        path = self.brand_root / slug
        if not (path / "brand.json").is_file():
            raise FileNotFoundError(
                f"no brand.json for {show!r} at {path}; run video_core/brand/build_brands.py"
            )
        return path

    # -- library ---------------------------------------------------------

    def moves(self) -> dict[str, Move]:
        if self._moves is not None:
            return self._moves
        root = self.skill_dir / "templates" / "moves"
        found: dict[str, Move] = {}
        if root.is_dir():
            for move_json in root.glob("*/move.json"):
                try:
                    data = json.loads(move_json.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                mid = data.get("id") or move_json.parent.name
                var_specs: list[dict] = []
                index_html = move_json.parent / "index.html"
                if index_html.is_file():
                    try:
                        html = index_html.read_text(encoding="utf-8", errors="replace")
                        # Each move declares its variables in a data-composition-variables
                        # JSON array; filling those (via brand examples) is how episode
                        # content reaches the graphic. Anything else gets its default.
                        m = re.search(
                            r"data-composition-variables='(\[.*?\])'", html, re.S
                        )
                        if m:
                            var_specs = json.loads(m.group(1))
                    except (OSError, json.JSONDecodeError):
                        var_specs = []
                defaults = {
                    str(v.get("id")): v.get("default")
                    for v in var_specs
                    if v.get("id")
                }
                found[mid] = Move(
                    id=mid,
                    category=str(data.get("category") or move_json.parent.parent.name),
                    uses=tuple(data.get("uses") or ()),
                    alpha=bool(data.get("alpha")),
                    formats=tuple(data.get("formats") or ("16:9",)),
                    duration_sec=float(data.get("duration") or data.get("durationSec") or 4.0),
                    when=str(data.get("whenToUse") or data.get("when") or ""),
                    var_keys=tuple(defaults),
                    defaults=defaults,
                )
        self._moves = found
        return found

    def episode_brand(self, show: str, episode_id: str, examples: dict[str, dict]) -> Path:
        """A per-episode copy of the show brand with this episode's content injected.

        Moves read their content from ``examples[<move id>]`` in brand.json, so this is how
        an episode's real numbers and names reach the graphics without editing the library.
        """
        import shutil

        source = self.brand(show)
        dest = self.brand_root / "_episodes" / show / episode_id
        if dest.exists():
            shutil.rmtree(dest)
        shutil.copytree(source, dest)
        brand_file = dest / "brand.json"
        data = json.loads(brand_file.read_text(encoding="utf-8"))
        merged = dict(data.get("examples") or {})
        for move_id, vars_ in examples.items():
            merged.setdefault(move_id, {}).update(vars_)
        data["examples"] = merged
        brand_file.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        return dest

    def pick_category(self, text: str) -> str:
        low = (text or "").lower()
        best, best_score = "explain", 0
        for category, hints in CATEGORY_HINTS.items():
            score = sum(1 for h in hints if h in low)
            if score > best_score:
                best, best_score = category, score
        return best

    # -- selection -------------------------------------------------------

    def choose_moves(
        self,
        beats: list[dict],
        text_key: str = "text",
        time_key: str = "at_sec",
        max_moves: int = 40,
        min_spacing: float = MIN_MOVE_SPACING_SEC,
    ) -> list[Placement]:
        """Bind moves to beats, honouring the catalogue's spacing rule."""
        library = self.moves()
        if not library:
            return []

        by_category: dict[str, list[Move]] = {}
        for move in library.values():
            if "16:9" not in move.formats:
                continue
            by_category.setdefault(move.category, []).append(move)
        for bucket in by_category.values():
            bucket.sort(key=lambda m: m.id)

        placements: list[Placement] = []
        last_at = -1e9
        used: dict[str, int] = {}

        for beat in beats:
            at = float(beat.get(time_key, 0.0))
            if at - last_at < min_spacing:
                continue
            if len(placements) >= max_moves:
                break
            text = str(beat.get(text_key, ""))
            if len(text) < 12:
                continue

            category = self.pick_category(text)
            bucket = by_category.get(category) or by_category.get("explain")
            if not bucket:
                continue

            # Round-robin inside the category so the same move never repeats back-to-back.
            idx = used.get(category, 0) % len(bucket)
            move = bucket[idx]
            used[category] = used.get(category, 0) + 1

            placements.append(
                Placement(
                    move_id=move.id,
                    at_sec=round(at, 3),
                    duration_sec=move.duration_sec,
                    # Vars are filled by the LLM stage, which is given var_keys + defaults:
                    # move-render reads them from --vars, and each move declares its own.
                    vars={},
                    overlay=move.is_overlay,
                    reason=f"category={category}",
                )
            )
            last_at = at

        return placements

    def prompt_payload(self, placements: list[Placement]) -> list[dict]:
        """What the LLM needs to fill each chosen move's variables."""
        library = self.moves()
        out: list[dict] = []
        for p in placements:
            move = library.get(p.move_id)
            if not move:
                continue
            out.append(
                {
                    "move_id": move.id,
                    "at_sec": p.at_sec,
                    "overlay": p.overlay,
                    "variables": {
                        k: {"default": v, "type": "string" if isinstance(v, str) else "number"}
                        for k, v in move.defaults.items()
                    },
                }
            )
        return out

    # -- rendering -------------------------------------------------------

    def render_move(
        self,
        move_id: str,
        out_path: Path,
        show: str = "radio",
        aspect: str = "16:9",
        vars: dict | None = None,
        overlay: bool = False,
        quality: str = "delivery",
        timeout: int = 1800,
        brand_dir: Path | None = None,
    ) -> Path:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if overlay:
            if out_path.suffix.lower() not in {".mov", ".webm", ".gif"}:
                out_path = out_path.with_suffix(".mov")
            fmt = "mov" if out_path.suffix.lower() == ".mov" else "webm"
            bg = "none"
        else:
            if out_path.suffix.lower() not in {".mp4", ".mov", ".webm"}:
                out_path = out_path.with_suffix(".mp4")
            fmt = out_path.suffix.lower().lstrip(".")
            bg = "look"

        args = [
            "--move", move_id,
            "--brand", str(brand_dir or self.brand(show)),
            "--aspect", aspect,
            "--format", fmt,
            "--bg", bg,
            "--quality", quality,
            "--out", str(out_path),
        ]
        if vars:
            args += ["--vars", json.dumps(vars)]

        r = run_md("move-render.mjs", args, timeout=timeout)
        if r.returncode != 0 or not out_path.is_file():
            detail = ((r.stderr or "") + (r.stdout or ""))[-900:]
            raise RuntimeError(f"move-render failed for {move_id}: {detail}")

        audit = self.audit(out_path, expect_alpha=overlay)
        if not audit["ok"]:
            raise RuntimeError(f"move-render audit failed for {move_id}: {audit['problems']}")
        return out_path

    # -- audit -----------------------------------------------------------

    def audit(self, path: Path, expect_alpha: bool = False) -> dict:
        """ffprobe + alpha inspection. A render is not accepted on exit code alone."""
        path = Path(path)
        problems: list[str] = []
        info: dict = {"path": str(path), "ok": False, "problems": problems}

        if not path.is_file() or path.stat().st_size < 2000:
            problems.append("missing or empty output")
            return info

        proc = subprocess.run(
            ["ffprobe", "-v", "error", "-print_format", "json",
             "-show_format", "-show_streams", str(path)],
            capture_output=True, text=True, timeout=120,
        )
        if proc.returncode != 0:
            problems.append("ffprobe could not read the file")
            return info
        try:
            data = json.loads(proc.stdout or "{}")
        except json.JSONDecodeError:
            problems.append("ffprobe returned unreadable json")
            return info

        streams = data.get("streams") or []
        video = next((s for s in streams if s.get("codec_type") == "video"), None)
        if video is None:
            problems.append("no video stream")
            return info

        info["width"] = int(video.get("width") or 0)
        info["height"] = int(video.get("height") or 0)
        info["pix_fmt"] = video.get("pix_fmt")
        info["duration_sec"] = float((data.get("format") or {}).get("duration") or 0)
        info["size_bytes"] = path.stat().st_size

        if info["width"] < 320 or info["height"] < 180:
            problems.append(f"implausible dimensions {info['width']}x{info['height']}")
        if info["duration_sec"] <= 0.2:
            problems.append("duration too short")

        if expect_alpha:
            pix = str(info["pix_fmt"] or "")
            if not pix.startswith("yuva") and "a" not in pix and "rgba" not in pix:
                # ProRes 4444 reports yuva444p10le; anything opaque is a failed overlay.
                problems.append(f"expected alpha, got pix_fmt {pix}")

        info["ok"] = not problems
        return info


def _short_title(text: str, limit: int = 28) -> str:
    clean = re.sub(r"<\|[^|]*\|>", "", text or "")
    clean = " ".join(clean.split())
    if len(clean) <= limit:
        return clean
    cut = clean[:limit]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut + "…"
