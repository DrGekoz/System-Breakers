"""Generate an original Split Node story with Codex, then hand it to the DRS pipeline.

The generated .txt is the source of truth. The DRS adapter wraps it in a clearly
marked synthetic r/nosleep post so the existing story pipeline can process it;
publication metadata identifies it as channel-original and suppresses source URLs.

Example:
  python python/original_story_codex.py --episode episodes/episode_original_20261012_a1b2c3 \
      --brief "A night-shift worker discovers ..." --target-minutes 60
  python python/original_story_codex.py --episode episodes/episode_original_test \
      --brief "..." --text-only
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
PY = ROOT / "python"
MODEL = "gpt-6-luna"
REASONING_EFFORT = "low"
WPM_ESTIMATE = 176.661  # measured from a DRS authoritative narration sample
PACKAGING_MINUTES = 2.0
FAKE_AUTHOR = "SplitNodeOriginal"
FAKE_SUBREDDIT = "nosleep"
SKILL_PATH = Path.home() / ".agents" / "skills" / "horror-writing" / "SKILL.md"
PYTHON311 = Path(r"C:/Users/josep/AppData/Local/Programs/Python/Python311/python.exe")
PIPELINE_PYTHON = PYTHON311 if PYTHON311.exists() else Path(sys.executable)


def _clean_model_output(text: str) -> str:
    text = text.strip().lstrip("\ufeff")
    if text.startswith("```"):
        text = re.sub(r"^```(?:text|markdown)?\s*\n", "", text, flags=re.I)
        text = re.sub(r"\n```\s*$", "", text)
    return text.strip()


def _parse_title_and_story(text: str, requested_title: str = "") -> tuple[str, str]:
    text = _clean_model_output(text)
    lines = text.splitlines()
    first = next((i for i, line in enumerate(lines) if line.strip()), None)
    if first is None:
        raise RuntimeError("Codex returned an empty story")
    first_line = lines[first].strip()
    if first_line.casefold().startswith("title:"):
        generated_title = first_line.split(":", 1)[1].strip().strip('"')
    else:
        generated_title = first_line.lstrip("# ").strip().strip('"')
    title = requested_title.strip() or generated_title
    if not title or len(title) > 140:
        raise RuntimeError(f"Codex did not return a valid first-line story title: {first_line!r}")
    if requested_title.strip() and generated_title.casefold() == requested_title.strip().casefold():
        body = "\n".join(lines[first + 1:]).strip()
    elif first_line.casefold().startswith("title:") or first_line.lstrip("# ").strip().casefold() == title.casefold():
        body = "\n".join(lines[first + 1:]).strip()
    else:
        # If a user-supplied title was specified but Codex did not repeat it,
        # the first line is still its own title and must not be spoken as prose.
        body = "\n".join(lines[first + 1:]).strip()
    body = re.sub(r"\n{3,}", "\n\n", body)
    if not body:
        raise RuntimeError("Codex returned a title but no story body")
    return title, body


def _codex_command(episode_dir: Path, output_path: Path, image_refs: list[Path]) -> list[str]:
    codex = shutil.which("codex") or shutil.which("codex.cmd") or shutil.which("codex.exe")
    if not codex:
        raise FileNotFoundError("Codex CLI was not found on PATH")
    command = [codex, "exec", "--model", MODEL, "--config", f"model_reasoning_effort={REASONING_EFFORT}",
               "--skip-git-repo-check", "--ephemeral", "--sandbox", "read-only", "--cd", str(episode_dir),
               "--output-last-message", str(output_path)]
    for ref in image_refs:
        command += ["--image", str(ref)]
    command.append("-")
    # Windows npm installs Codex as a .CMD shim; CreateProcess cannot launch
    # that shim directly with shell=False. Call it through cmd.exe using the
    # Windows command-line quoting routine, while keeping the prompt on stdin.
    if sys.platform == "win32" and codex.casefold().endswith((".cmd", ".bat")):
        return [os.environ.get("COMSPEC", r"C:\Windows\System32\cmd.exe"), "/d", "/s", "/c",
                "call " + subprocess.list2cmdline(command)]
    return command


def _codex_model_preflight(episode_dir: Path, timeout: int) -> None:
    """Fail fast if this Codex account cannot actually use the mandated model."""
    probe_path = episode_dir / "codex_model_preflight.txt"
    cmd = _codex_command(episode_dir, probe_path, [])
    try:
        proc = subprocess.run(
            cmd, input="Return exactly this text and nothing else: CODEX_MODEL_READY",
            text=True, capture_output=True, timeout=min(timeout, 180), cwd=str(episode_dir))
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Codex model preflight timed out for required model {MODEL}") from exc
    if proc.returncode != 0:
        details = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()[-3000:]
        (episode_dir / "codex_model_preflight.log").write_text(details, encoding="utf-8")
        if "not supported when using Codex with a ChatGPT account" in details:
            raise RuntimeError(
                f"Required model {MODEL} is not available to this Codex ChatGPT-account login. "
                "No fallback model was used; see codex_model_preflight.log.")
        raise RuntimeError(f"Codex CLI preflight failed for required model {MODEL}; see codex_model_preflight.log")
    response = probe_path.read_text(encoding="utf-8", errors="replace") if probe_path.exists() else proc.stdout
    probe_path.unlink(missing_ok=True)
    if "CODEX_MODEL_READY" not in response:
        raise RuntimeError(f"Codex model preflight did not return its verification token for {MODEL}")


def _build_prompt(brief: str, title: str, target_minutes: float,
                  text_references: list[tuple[Path, str]]) -> tuple[str, int]:
    story_minutes = max(1.0, float(target_minutes) - PACKAGING_MINUTES)
    target_words = max(500, round(story_minutes * WPM_ESTIMATE))
    lines = [
        "Use the globally installed $horror-writing skill before drafting. Its skill file is at:",
        str(SKILL_PATH),
        "Read and follow its general horror craft workflow; do not add any story-specific facts from that skill.",
        "",
        "Write one complete, original horror story for Split Node. This is not a real Reddit post and must not claim to be true, sourced, submitted, or linked from Reddit.",
        "A separate DRS adapter will display it as a synthetic u/SplitNodeOriginal post in r/nosleep. Do not include that fake username, subreddit metadata, a URL, Reddit UI, or author note in the story prose.",
        "Use the user's premise and references as source material; preserve their stated constraints and distinguish factual/canon references from invention. Use references for transferable craft, not copied wording or plot.",
        f"Target episode runtime: {float(target_minutes):g} minutes total, with about {story_minutes:g} minutes of story narration. Use approximately {target_words:,} words as a planning target at {WPM_ESTIMATE:g} measured DRS words per minute; prioritize coherent pacing over filler and finish the whole narrative.",
        "Narrate the entire story in first person, from the protagonist's own perspective. Keep first-person POV consistent throughout; do not switch to an outside narrator.\n"
        "Return plain text only. First line: the story title (no 'Title:' label, Markdown, or quotation marks). Then one blank line, then the complete story prose. No outline, preface, afterword, citations, or code fence.",
        "",
        "USER STORY BRIEF:",
        brief.strip(),
    ]
    if title.strip():
        lines[0:0] = [f"Use this exact title as the first line: {title.strip()}.", ""]
    for path, content in text_references:
        lines += ["", f"REFERENCE TEXT ({path.name}; guidance/source material only):", content]
    return "\n".join(lines), target_words


def generate_story(episode_dir: Path, brief: str, title: str = "",
                   target_minutes: float = 60.0, reference_text_paths: list[Path] | None = None,
                   reference_images: list[Path] | None = None, timeout: int = 3600,
                   force: bool = False) -> tuple[Path, str]:
    episode_dir.mkdir(parents=True, exist_ok=True)
    story_path = episode_dir / "original_story.txt"
    raw_path = episode_dir / "codex_story_response.txt"
    manifest_path = episode_dir / "original_story_generation.json"
    if story_path.exists() and not force:
        raise FileExistsError(f"Refusing to overwrite existing story: {story_path}; pass --force")
    if not SKILL_PATH.is_file():
        raise FileNotFoundError(f"Required global Codex skill is missing: {SKILL_PATH}")
    if not brief.strip():
        raise ValueError("A story premise or creative brief is required")
    if target_minutes <= 0:
        raise ValueError("--target-minutes must be greater than zero")

    refs: list[tuple[Path, str]] = []
    for path in reference_text_paths or []:
        p = path.expanduser().resolve()
        if not p.is_file():
            raise FileNotFoundError(f"Story reference not found: {p}")
        refs.append((p, p.read_text(encoding="utf-8", errors="replace")))
    images = [p.expanduser().resolve() for p in (reference_images or [])]
    for p in images:
        if not p.is_file():
            raise FileNotFoundError(f"Story reference image not found: {p}")

    prompt, target_words = _build_prompt(brief, title, target_minutes, refs)
    _codex_model_preflight(episode_dir, timeout)
    cmd = _codex_command(episode_dir, raw_path, images)
    print(f"[CODEX] model={MODEL} reasoning={REASONING_EFFORT} skill=horror-writing target_words≈{target_words:,}", flush=True)
    print("[CODEX] generating original story; output is captured to the episode folder", flush=True)
    try:
        proc = subprocess.run(cmd, input=prompt, text=True, capture_output=True,
                             timeout=timeout, cwd=str(episode_dir))
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Codex story generation timed out after {timeout}s; partial artifacts retained") from exc
    log_path = episode_dir / "codex_story_generation.log"
    log_path.write_text((proc.stdout or "") + ("\n[STDERR]\n" + proc.stderr if proc.stderr else ""),
                        encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        raise RuntimeError(f"Codex CLI failed with exit code {proc.returncode}; see {log_path}")
    if not raw_path.is_file():
        raise RuntimeError("Codex CLI returned success but did not write the requested story response")

    parsed_title, body = _parse_title_and_story(raw_path.read_text(encoding="utf-8", errors="replace"), title)
    words = len(re.findall(r"\b[\w’'-]+\b", body))
    first_person_tokens = re.findall(r"\b(?:i|i'm|i've|i'd|me|my|mine|we|we're|we've|we'd|us|our|ours)\b", body, re.I)
    min_first_person_tokens = max(3, words // 300)
    if len(first_person_tokens) < min_first_person_tokens:
        raise RuntimeError(
            f"Generated story does not show enough first-person narration markers "
            f"({len(first_person_tokens)} < {min_first_person_tokens}); refusing a POV mismatch")
    if words < 500:
        raise RuntimeError(f"Generated story is too short for the DRS pipeline ({words} words; minimum 500)")
    story_path.write_text(body.rstrip() + "\n", encoding="utf-8")
    (episode_dir / "story_title.txt").write_text(parsed_title + "\n", encoding="utf-8")
    manifest = {
        "source_mode": "original-drgekoz",
        "provenance": "original story generated for Split Node; not a Reddit source",
        "model": MODEL,
        "reasoning_effort": REASONING_EFFORT,
        "skill": "horror-writing",
        "skill_path": str(SKILL_PATH),
        "title": parsed_title,
        "fake_display_author": FAKE_AUTHOR,
        "fake_display_subreddit": FAKE_SUBREDDIT,
        "requested_episode_minutes": float(target_minutes),
        "estimated_story_minutes": round(words / WPM_ESTIMATE, 2),
        "target_story_words": target_words,
        "actual_story_words": words,
        "first_person_token_count": len(first_person_tokens),
        "first_person_pov_gate": True,
        "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "reference_text_files": [str(p) for p, _ in refs],
        "reference_images": [str(p) for p in images],
        "story_file": str(story_path),
        "codex_response_file": str(raw_path),
    }
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"[STORY] title={parsed_title} words={words:,} file={story_path}", flush=True)
    return story_path, parsed_title


def main() -> int:
    ap = argparse.ArgumentParser(description="Generate and process a Split Node original DRS story")
    ap.add_argument("--episode", required=True, type=Path, help="unique episode folder under episodes/")
    ap.add_argument("--brief", required=True, help="premise and story-specific constraints")
    ap.add_argument("--title", default="", help="optional exact title")
    ap.add_argument("--target-minutes", type=float, default=60.0)
    ap.add_argument("--reference-text", action="append", default=[], type=Path)
    ap.add_argument("--reference-image", action="append", default=[], type=Path)
    ap.add_argument("--text-only", action="store_true", help="write the .txt without running the DRS video pipeline")
    ap.add_argument("--through", choices=["scrape", "package", "prepare", "sound", "segments", "sfx-timeline", "thumbnail", "publish", "shorts"], default="shorts")
    ap.add_argument("--timeout", type=int, default=3600)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()

    episode_dir = args.episode.expanduser()
    if not episode_dir.is_absolute():
        episode_dir = (ROOT / episode_dir).resolve()
    else:
        episode_dir = episode_dir.resolve()
    try:
        episode_dir.relative_to((ROOT / "episodes").resolve())
    except ValueError as exc:
        raise SystemExit(f"Episode folder must be inside {ROOT / 'episodes'}: {episode_dir}") from exc

    story_path, story_title = generate_story(
        episode_dir, args.brief, args.title, args.target_minutes,
        args.reference_text, args.reference_image, args.timeout, args.force)
    if args.text_only:
        return 0
    command = [str(PIPELINE_PYTHON), str(PY / "run_episode.py"),
               "--episode", str(episode_dir), "--source-file", str(story_path),
               "--story-title", story_title, "--story-author", FAKE_AUTHOR,
               "--story-subreddit", FAKE_SUBREDDIT, "--original-drgekoz",
               "--through", args.through]
    print("[DRS] handing synthetic r/nosleep source to normal episode pipeline", flush=True)
    proc = subprocess.run(command, cwd=str(ROOT))
    return int(proc.returncode)


if __name__ == "__main__":
    raise SystemExit(main())
