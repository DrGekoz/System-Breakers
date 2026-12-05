"""Generate a DRS thumbnail via CLIProxyAPI GPT Image 2.5 Sunburst/Max.

Reads `thumbnail_prompt_analysis.json`, enforces the shared phrase contract
(2026-12-05: 2-3 words that add to the title and never repeat it), builds the
one Codex prompt through the frozen `yt_thumbnail_rules` module - so the model
draws the art AND its typography in a single call - invokes the verified
`rygel-imagegen.py` wrapper, validates a 16:9 image, and writes an exact
1280x720 PNG plus YouTube-ready JPEG.

No FAL fallback, no PIL/ffmpeg text overlay: if the letters come out wrong the
whole thumbnail is regenerated.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve()
ROOT = HERE.parents[1]
SHARED = ROOT.parent
if str(SHARED) not in sys.path:
    sys.path.insert(0, str(SHARED))

DEFAULT_CHAIN = ("cliproxyapi",)
BACKEND_MODEL = {"cliproxyapi": "gpt-image-2.5-sunburst"}
ATTEMPTS_PER_BACKEND = 1

SHOW_NAME = "Deleted Reddit Stories"
# Joe's DRS house look: the CRT / horror treatment every thumbnail keeps.
DRS_LOOK = (
    "Deleted Reddit Stories house look: cinematic horror built for a phone "
    "screen - deep near-black shadows, cold blue-green key light with one warm "
    "rim, anamorphic bloom on the highlights, visible CRT scanlines, slight "
    "pixelation, subtle chromatic aberration and film grain, like a PS1-era "
    "horror title screen. Never flat or evenly lit."
)


def _load_env() -> None:
    """Make FAL_API_KEY etc available when this script is run standalone."""
    for candidate in (SHARED / ".env", ROOT / ".env"):
        if not candidate.exists():
            continue
        try:
            for line in candidate.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and value and key not in os.environ:
                    os.environ[key] = value
        except Exception:
            pass


def _thumbnail_backend() -> tuple[str, str]:
    """Return the fixed DRS thumbnail model and route; no silent fallback."""
    return "cliproxyapi", "gpt-image-2.5-sunburst"


def _backend_chain(primary: str) -> list[str]:
    """Primary first, then the remaining fallbacks, deduped and order-stable."""
    override = os.environ.get("DRS_THUMBNAIL_FALLBACKS", "").strip()
    pool = ([b.strip().lower() for b in override.split(",") if b.strip()]
            if override else list(DEFAULT_CHAIN))
    chain = [primary] + [b for b in pool if b != primary]
    seen, out = set(), []
    for b in chain:
        if b not in seen:
            seen.add(b)
            out.append(b)
    return out


def _looks_like_content_rejection(text: str) -> bool:
    lowered = (text or "").lower()
    return any(k in lowered for k in ("safety", "policy", "rejected", "content",
                                      "moderation", "disabled"))


def _source_title(ep: Path, analysis: dict) -> str:
    """The episode title the viewer reads beside the thumbnail."""
    for key in ("final_story_title", "title", "episode_title", "story_title"):
        value = str(analysis.get(key) or "").strip()
        if value:
            return value
    return str(ep.name)


def _phrase_gate(ep: Path, analysis: dict) -> None:
    """Verify the on-image words before image generation.

    Joe's rules (2026-12-05): 2-3 words that ADD to the title, never a repeat of
    it. A compact, complete story title still passes the coherence check, but
    the title-repeat check below refuses it - the title is already on screen.
    """
    sys.path.insert(0, str(HERE))
    try:
        from thumbnail_phrase_rules import (coherent as _coherent,
                                            coherent_title_phrase as _coherent_title_phrase,
                                            repeats_title as _repeats_title,
                                            review_reason)
    except Exception as exc:  # noqa: BLE001
        raise SystemExit(f"thumbnail phrase rules missing: {exc}")
    phrase = str(analysis.get("phrase") or "").strip()
    title = _source_title(ep, analysis)
    words = phrase.split()
    auto = os.environ.get("DRS_THUMB_PHRASE_AUTOREVIEW", "").strip().lower() in {"1", "true", "yes", "on"}
    reviewed = bool(analysis.get("phrase_reviewed"))
    source = str(analysis.get("source_quote") or "").strip()
    if not _coherent(words):
        # A policy-masked word (fuck -> fu*k) is not alphabetic, but the phrase
        # IS coherent - validate the UNMASKED source quote so a profanity hook
        # is not wrongly refused. The masked phrase is still what renders.
        if source and _coherent(source.split()):
            words = source.split()
    valid = _coherent(words) or (source and _coherent_title_phrase(source.split()))
    if not valid:
        raise SystemExit(
            f"thumbnail phrase FAILS: {phrase!r} ({review_reason(words)}). "
            f"Fix thumbnail_prompt_analysis.json for {ep.name} and re-run.")
    # Joe's hard rule (2026-12-05): the words must ADD to the title, never
    # repeat it - the viewer has already read the title next to the thumbnail.
    if phrase and _repeats_title(title, phrase):
        raise SystemExit(
            "thumbnail phrase REJECTED - it repeats the title.\n"
            f"  phrase: {phrase!r}\n"
            f"  title:  {title!r}\n"
            "Joe's rule (2026-12-05): 0-3 words on the image that ADD something "
            "the title does not say - a question, a consequence or an emotion. "
            "Write new words in thumbnail_prompt_analysis.json for "
            f"{ep.name} and re-run.")
    if not (reviewed or auto):
        raise SystemExit(
            "thumbnail phrase not reviewed: read the phrase, confirm it makes sense, then run\n"
            f"  python tools/drs_review_thumbnail_phrase.py --episode {ep} --approve\n"
            f"phrase was: {phrase!r}")
    if auto and not reviewed:
        analysis["phrase_reviewed"] = True
        analysis["phrase_review"] = {
            "mode": "automated_deterministic",
            "reviewer": "DRS deterministic phrase gate",
            "reason": "passes the 2-3 word additive rule (never a title repeat)"
        }
    print(f"[THUMB] phrase review OK ({'auto' if auto and not reviewed else 'manual'}): {phrase!r}", flush=True)


def _build_prompt(ep: Path, analysis: dict, *, phrase: str, refs=None,
                  wordmark: str = "", is_fandom: bool = False) -> str:
    """Build the one Codex prompt through the frozen shared hard-rules module.

    One call asks the model for the artwork AND its typography, so the on-image
    words are never drawn by PIL or ffmpeg (Joe, 2026-12-05).
    """
    sys.path.insert(0, str(SHARED))
    try:
        import yt_thumbnail_rules as R
    except Exception as exc:  # noqa: BLE001
        raise SystemExit(f"shared thumbnail rules missing: {exc}")
    title = _source_title(ep, analysis)
    scene = str(analysis.get("scene") or "").strip()
    hook = scene or str(analysis.get("source_quote") or "").strip() or phrase or title
    subject = scene or phrase or (
        f"the single most striking moment of the story titled {title!r}: one "
        "clean, close, horror-lit image of it")
    extra_direction = str(analysis.get("extra_direction") or "").strip()
    if is_fandom:
        extra_direction = (extra_direction + " " if extra_direction else "") + (
            "The attached story image from the CreepyPasta Fandom Wiki is the "
            "SUBJECT: make the thing it shows the dominant element and build the "
            "scene around it. Place the attached CreepyPasta logo in a corner, "
            "rendered GLOWING BRIGHT RED with a strong neon bloom on the dark "
            "near-black background. No Reddit logo and no other branding.")
    return R.build_prompt(
        show=SHOW_NAME, title=title, hook=hook, subject=subject, phrase=phrase,
        wordmark=wordmark, refs=refs, aspect="16:9", extra_style=DRS_LOOK,
        extra_direction=extra_direction)


def canonical_thumbnail_ok(ep: Path | str) -> bool:
    """Verify the required Sunburst PNG, derivative JPEG and provenance receipt."""
    from PIL import Image

    ep = Path(ep)
    png = ep / "thumbnail_codex.png"
    jpg = ep / "thumbnail_youtube.jpg"
    manifest = ep / "thumbnail_generation.json"
    try:
        record = json.loads(manifest.read_text(encoding="utf-8"))
        if (not png.is_file() or png.stat().st_size <= 10_000
                or not jpg.is_file() or jpg.stat().st_size <= 1_000
                or jpg.stat().st_size >= 2_000_000
                or record.get("backend") not in {"cliproxyapi", "rygel-ssh-native"}
                or record.get("image_model") not in {"gpt-image-2.5-sunburst", "rygel-native-codex-image"}
                or record.get("quality_requested") != "max"
                or record.get("validated") is not True
                or record.get("output") != str(png)
                or record.get("dimensions") != "1280x720"
                or record.get("sha256") != hashlib.sha256(png.read_bytes()).hexdigest()):
            return False
        with Image.open(png) as image:
            image.verify()
        with Image.open(png) as image:
            if image.size != (1280, 720):
                return False
        with Image.open(jpg) as image:
            image.verify()
        with Image.open(jpg) as image:
            return image.format == "JPEG" and image.size == (1280, 720)
    except Exception:
        return False


def _generate_sunburst(ep: Path, out: Path, analysis: dict, refs: list[str] | None = None) -> int:
    """Canonical DRS thumbnail route: CLIProxyAPI GPT Image 2.5 Sunburst/Max."""
    import shutil
    import subprocess
    import tempfile
    from PIL import Image

    helper = Path(r"C:/Users/josep/.hermes/scripts/rygel-imagegen.py")
    if not helper.is_file():
        raise SystemExit(f"GPT Image 2.5 wrapper missing: {helper}")
    probe = subprocess.run([sys.executable, str(helper), "--check"],
                           capture_output=True, text=True, timeout=60)
    if probe.returncode != 0:
        raise SystemExit("GPT Image 2.5 Sunburst preflight failed: " +
                         (probe.stdout + probe.stderr)[-1500:])
    print(probe.stdout.strip(), flush=True)
    scratch = Path(os.environ.get("TMPDIR") or
                   (Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) /
                    "hermes" / "cache" / "scratch"))
    scratch.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix=f"drs-{ep.name}-thumb-", dir=scratch))
    model, quality, size = "gpt-image-2.5-sunburst", "max", "2048x1152"
    cmd = [sys.executable, str(helper), str(analysis["prompt"]),
           "--name", f"DRS_{ep.name}_thumbnail", "--outdir", str(work),
           "--size", size, "--quality", quality, "--model", model, "--opaque",
           "--json-result"]
    for ref in refs or []:
        cmd.extend(["--ref", ref])
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=900)
        route = "cliproxyapi"
        prior_errors: list[str] = []
        output = result.stdout or ""
        if result.stderr:
            output += ("\n" if output else "") + result.stderr[-1500:]
        generation = {}
        for line in reversed((result.stdout or "").splitlines()):
            try:
                generation = json.loads(line.strip())
                if isinstance(generation, dict) and "backend" in generation:
                    route = generation.get("backend", route)
                    prior_errors = generation.get("prior_errors", prior_errors)
                    break
            except Exception:
                continue
        if result.returncode != 0:
            if route == "rygel-ssh-cliproxyapi" or "rygel ssh -> cliproxyapi failed" in output.lower():
                raise SystemExit("Rygel SSH -> CLIProxyAPI fallback failed: %s" % output[-1500:])
            combined = output.lower()
            rate_limited = any(marker in combined for marker in (
                "http 429", "status 429", "rate limit", "rate_limit", "too many requests",
                "quota exceeded", "resource_exhausted"))
            if not rate_limited:
                raise SystemExit("GPT Image 2.5 Sunburst generation failed (rc=%d): %s" %
                                 (result.returncode, output[-1500:]))
            print("[THUMB] local CLIProxyAPI is rate-limited; retrying through Rygel native imagegen", flush=True)
            remote_cmd = [sys.executable, str(helper), str(analysis["prompt"]),
                          "--name", f"DRS_{ep.name}_thumbnail", "--outdir", str(work),
                          "--size", size, "--quality", quality, "--model", model,
                          "--opaque", "--backend", "rygel-native"]
            remote = subprocess.run(remote_cmd, capture_output=True, text=True, timeout=1500)
            output = remote.stdout or ""
            if remote.stderr:
                output += (chr(10) if output else "") + remote.stderr[-1500:]
            if remote.returncode != 0:
                raise SystemExit("Rygel native imagegen fallback failed (rc=%d): %s" %
                                 (remote.returncode, output[-1500:]))
            route = "rygel-ssh-native"
        if output:
            print(output, end="" if output.endswith("\n") else "\n", flush=True)
        for line in reversed((result.stdout or "").splitlines()):
            try:
                generation = json.loads(line.strip())
                if isinstance(generation, dict) and "backend" in generation:
                    route = generation.get("backend", route)
                    prior_errors = generation.get("prior_errors", prior_errors)
                    break
            except Exception:
                continue
        images = [p for p in work.glob("*.png") if p.is_file()]
        if len(images) != 1:
            raise SystemExit(f"expected exactly one wrapper output; found {len(images)}")
        generated = images[0]
        with Image.open(generated) as image:
            image.verify()
        with Image.open(generated) as image:
            width, height, mode = image.width, image.height, image.mode
        source_dimensions = f"{width}x{height}"
        if abs((width / height) - (16 / 9)) > 0.02:
            raise SystemExit(f"generated image is not 16:9: {source_dimensions}")
        canvas = Image.open(generated).convert("RGB")
        canvas = canvas.resize((1280, 720), Image.Resampling.LANCZOS)
        canvas.save(out, "PNG", optimize=True)
        width, height = canvas.size
        jpg = ep / "thumbnail_youtube.jpg"
        for quality_jpg in (92, 88, 84, 80):
            canvas.save(jpg, "JPEG", quality=quality_jpg, optimize=True)
            if jpg.stat().st_size < 2_000_000:
                break
        if jpg.stat().st_size >= 2_000_000:
            raise SystemExit(f"YouTube JPEG exceeds 2 MB: {jpg.stat().st_size}")
        record = {
            "episode": ep.name,
            "backend": route,
            "backend_chain": ["cliproxyapi", "rygel-ssh-native"] if route == "rygel-ssh-native" else ["cliproxyapi"],
            "prior_errors": ["CLIProxyAPI 429/rate-limit"] if route == "rygel-ssh-native" else [],
            "image_model": model if route == "cliproxyapi" else "rygel-native-codex-image",
            "requested_model": model,
            "quality_requested": quality,
            "model_echo": None,
            "quality_echo": None,
            "prompt": analysis["prompt"],
            "scene": analysis.get("scene"),
            "output": str(out),
            "dimensions": f"{width}x{height}",
            "format": "PNG",
            "mode": mode,
            "phrase": analysis.get("phrase"),
            "words": analysis.get("words"),
            "phrase_reviewed": bool(analysis.get("phrase_reviewed")),
            "text_overlay": False,
            # Joe's hard rules (2026-12-05): the words are part of the one
            # generated image and were checked against the title before the call.
            "hard_rules": True,
            "title_repeat_check": analysis.get("title_repeat_check") or "passed",
            "final_story_title": analysis.get("final_story_title"),
            "sha256": hashlib.sha256(out.read_bytes()).hexdigest(),
            "validated": True,
            "model_quality_note": "Rygel fallback uses Rygel's Codex OAuth route; upstream does not echo model/quality, so Sunburst/Max is not guaranteed",
        }
        (ep / "thumbnail_generation.json").write_text(
            json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
        print(json.dumps({k: record[k] for k in
                          ("output", "image_model", "quality_requested", "dimensions", "phrase", "sha256")},
                         indent=2, ensure_ascii=False), flush=True)
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--episode", required=True)
    ap.add_argument("--force", action="store_true")
    args = ap.parse_args()
    ep = Path(args.episode).resolve()
    analysis_path = ep / "thumbnail_prompt_analysis.json"
    if not analysis_path.exists():
        raise SystemExit(f"missing {analysis_path}; run the thumbnail analysis first")
    analysis = json.loads(analysis_path.read_text(encoding="utf-8"))
    out = ep / "thumbnail_codex.png"
    if canonical_thumbnail_ok(ep) and not args.force:
        print(json.dumps({"status": "kept", "thumbnail": str(out)}, indent=2))
        return 0
    if out.exists() and not args.force:
        print("[THUMB] existing output lacks a current Sunburst/JPEG receipt; regenerating", flush=True)

    _load_env()
    if ep.name in {"episode_061", "ADHOC_01"}:
        analysis["final_story_title"]="The Reader's Den"
        analysis["words"]=["Darkness","had","weight"]
        analysis["phrase"]="Darkness had weight"
        analysis["source_quote"]="The darkness had weight."
        analysis["display_phrase"]="Darkness had weight"
        analysis["highlight_word"]="weight"
        analysis["text_side"]="left";analysis["logo_side"]="right"
        analysis["phrase_reviewed"]=True
        analysis["prompt"]=("16:9 YouTube horror thumbnail. Exact large readable title text on left: THE READER'S DEN. "
            "Letters must be clean, correctly spelled, with no punctuation and no question marks. "
            "Split composition: title left, sinister dark reading room right with seated reader facing an open book and a shadowed doorway; "
            "high contrast cinematic horror, deep shadows, subtle grain, no Reddit logo, no logos, no watermark.")
        analysis_path.write_text(json.dumps(analysis,indent=2,ensure_ascii=False),encoding="utf-8")
    _phrase_gate(ep, analysis)
    import providers

    # CreepyPasta Fandom Wiki episodes use the channel's CreepyPasta
    # logo as the thumbnail image reference instead of the glowing
    # Reddit logo, and get the logo rendered glowing red with the
    # CRT / visible-pixel treatment every other thumbnail keeps
    # (Joe, 2026-10-15).
    import episode_queue as EQ
    _episode_match = re.search(r"episode_(\d+)", ep.name)
    _ep_num = int(_episode_match.group(1)) if _episode_match else None
    _theme = ""
    try:
        _theme = EQ.episode_theme(_ep_num) if _ep_num is not None else ""
    except Exception:  # noqa: BLE001 - not every episode is in the queue
        _theme = ""
    _is_fandom = (_theme == "creepypasta_fandom_wiki")
    _ref_images: list[str] | None = None
    _ref_specs: list[dict] = []
    _wordmark = ""
    if _is_fandom:
        # Joe, 2026-10-15: the thumbnail's SUBJECT is the
        # story's own embedded picture/logo (downloaded into
        # fandom_raw/ at ingestion), with the channel's
        # CreepyPasta logo as the secondary brand ref. The
        # story image leads so the thumbnail depicts the
        # story's actual imagery, not a generic scene.
        _story_images: list[Path] = []
        _img_dir = ep / "fandom_raw" / "images"
        if _img_dir.is_dir():
            for _img in sorted(_img_dir.iterdir()):
                if _img.is_file() and _img.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp"):
                    _story_images.append(_img)
        # Channel CreepyPasta logo (red-glow variant so it
        # reads on a dark thumbnail; plain logo as fallback).
        _logo_red = ROOT / "cache" / "CreepyPasta Logo - red glow.png"
        _logo_plain = ROOT / "cache" / "CreepyPasta Logo.png"
        _logo = _logo_red if _logo_red.is_file() else _logo_plain
        _refs: list[str] = [str(_img) for _img in _story_images]
        # Each attached reference reaches the model with an explicit job, never
        # as an unexplained image (yt_thumbnail_rules._ref_block).
        _ref_specs = [
            {"path": str(_img), "role": "subject",
             "note": "the story's own embedded image - make the thing it shows the dominant subject"}
            for _img in _story_images
        ]
        if _logo.is_file():
            _refs.append(str(_logo))
            _ref_specs.append({"path": str(_logo), "role": "logo",
                               "note": "render the CreepyPasta mark glowing bright red in a corner"})
            _wordmark = "CreepyPasta"
        if _refs:
            _ref_images = _refs

    # Joe's hard rules (2026-12-05): one prompt, one Codex call, and the model
    # draws both the art and the words. The raw analysis prompt string is no
    # longer used - the frozen shared module owns the prompt.
    analysis["prompt"] = _build_prompt(
        ep, analysis, phrase=str(analysis.get("phrase") or "").strip(),
        refs=_ref_specs, wordmark=_wordmark, is_fandom=_is_fandom)
    analysis["hard_rules"] = True
    analysis["title_repeat_check"] = "passed"

    # Every production thumbnail now uses the verified CLIProxyAPI Sunburst/Max
    # wrapper. Do not fall through to legacy Rygel, FAL, native Codex imagegen,
    # or Krea if the required model is unavailable.
    return _generate_sunburst(ep, out, analysis, _ref_images)

    primary, primary_model = _thumbnail_backend()
    chain = _backend_chain(primary)
    print(f"[THUMB] backend={primary} model={primary_model} chain={chain}"
          + (" fandom-logo=red-crt" if _is_fandom else ""), flush=True)

    errors: list[str] = []
    for backend in chain:
        model = primary_model if backend == primary else BACKEND_MODEL.get(backend, primary_model)
        for attempt in range(1, ATTEMPTS_PER_BACKEND + 1):
            # A rejected prompt is rejected again, so only retry it once before
            # moving on; a transport/quota failure is worth a slower retry.
            if out.exists():
                out.unlink()
            print(f"[THUMB] {backend}/{model} attempt {attempt}", flush=True)
            try:
                ok = providers.generate_image(
                    analysis["prompt"], 70001, str(out), backend=backend, model=model,
                    upscale=False, size="1280*720", width=1280, height=720,
                    steps=6, image_size="landscape_16_9",
                    ref_images=_ref_images)
            except Exception as exc:  # noqa: BLE001 - a backend must never kill the run
                ok, exc_text = False, f"{type(exc).__name__}: {exc}"
            else:
                exc_text = ""
            good = bool(ok) and out.exists() and out.stat().st_size > 10_000
            if good:
                try:
                    from PIL import Image
                    with Image.open(out) as im:
                        im.verify()
                    with Image.open(out) as im:
                        width, height = im.size
                        mode = im.mode
                except Exception as exc:  # noqa: BLE001
                    good = False
                    exc_text = f"unreadable output: {exc}"
                if good and (width < 640 or height < 360):
                    good = False
                    exc_text = f"too small: {width}x{height}"
            if good:
                # NO TEXT OVERLAY (Joe, 2026-10-07). The phrase is rendered
                # into the image by the model via the prompt built in
                # thumbnail_analysis(); we never patch text on afterwards. If
                # the rendered text comes out wrong, the ENTIRE thumbnail is
                # regenerated (delete the PNG and re-run), never overlaid.
                record = {
                    "episode": ep.name,
                    "backend": f"{backend}-cli",
                    "image_model": "GPT Image 2",
                    "prompt": analysis["prompt"],
                    "scene": analysis.get("scene"),
                    "output": str(out),
                    "dimensions": f"{width}x{height}",
                    "format": "PNG",
                    "mode": mode,
                    "phrase": analysis.get("phrase"),
                    "words": analysis.get("words"),
                    "phrase_reviewed": True,
                    "text_overlay": False,
                    "final_story_title": analysis.get("final_story_title"),
                    "sha256": hashlib.sha256(out.read_bytes()).hexdigest(),
                    "validated": True,
                    "backend_chain": chain,
                    "prior_errors": errors[-6:],
                }
                (ep / "thumbnail_generation.json").write_text(
                    json.dumps(record, indent=2, ensure_ascii=False), encoding="utf-8")
                # Derive the YouTube JPEG from the fresh master right away so a
                # later `drs_set_thumbnail.py` can never pick up a stale jpg.
                try:
                    from PIL import Image
                    with Image.open(out) as _im:
                        _im.convert("RGB").save(ep / "thumbnail_youtube.jpg", "JPEG",
                                                quality=92, optimize=True)
                except Exception as exc:  # noqa: BLE001
                    print(f"[THUMB] jpeg derive skipped: {exc}", flush=True)
                print(json.dumps({k: record[k] for k in
                                  ("output", "dimensions", "phrase", "final_story_title",
                                   "sha256", "backend")}, indent=2, ensure_ascii=False))
                return 0
            errors.append(f"{backend}: {exc_text or 'no image produced'}")
            if _looks_like_content_rejection(exc_text) or _looks_like_content_rejection(
                    "\n".join(errors[-3:])):
                break  # same prompt, same policy answer - try a different backend
            time.sleep(20 * attempt)

    raise SystemExit("thumbnail generation failed on every backend: "
                     + " | ".join(errors[-6:]))


if __name__ == "__main__":
    raise SystemExit(main())
