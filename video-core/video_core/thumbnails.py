"""Thumbnails: one image-model call, no composition stage.

Every thumbnail in this package is produced by :mod:`yt_thumbnail_rules` (repo
root), which owns the hard rules, the prompt and the Codex Image Gen route.

The pipeline's only jobs here are judgement calls:

* which approved reference photo matches the episode's emotional argument -
  that photo is attached to the image model as an IDENTITY reference, never cut
  out and pasted;
* 0-3 on-image words that ADD to the title (or no words at all);
* one sentence naming the single most striking moment to depict.

Typography is drawn by the image model inside the same prompt. There is no PIL
text, no scrim, no person paste, and nothing is patched afterwards: a wrong
thumbnail is regenerated whole. ``compose_thumbnail`` survives only to raise a
clear error for any stale caller.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, Callable

# ---------------------------------------------------------------------------
# shared contract: F:/aaaaaVIBECODING/System Breakers/yt_thumbnail_rules.py
# ---------------------------------------------------------------------------

_REPO_ROOT = Path(__file__).resolve().parents[2]  # video-core/video_core/x.py -> repo root


def _import_rules():
    """Import the shared rules module wherever this package is run from."""
    try:
        import yt_thumbnail_rules as rules  # type: ignore
        return rules
    except ModuleNotFoundError:
        pass
    for candidate in (_REPO_ROOT, *Path(__file__).resolve().parents):
        if (candidate / "yt_thumbnail_rules.py").is_file() and str(candidate) not in sys.path:
            sys.path.insert(0, str(candidate))
            break
    import yt_thumbnail_rules as rules  # type: ignore
    return rules


R = _import_rules()

REFS_DIR = Path("F:/aaaaaVIBECODING/System Breakers/DrGekoz Joe Thumbnail Refs/refs_whitebg")

ACCENT = {
    "radio": ("#FF4A1C", "signal red"),
    "sauce": ("#FFB020", "amber gold"),
    "iceberg": ("#22D3EE", "glacier cyan"),
}
GRAPHIC = {
    "radio": "bold broadcast news graphic, angled colour slabs, subtle scanlines",
    "sauce": "glossy dark channel graphic, soft amber glow, clean geometric slabs",
    "iceberg": "deep documentary graphic, layered ice-blue strata, faint grid",
}

MAX_WORDS = 3
ASPECT = "16:9"

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
_WORD_STRIP = re.compile(r"[^\w\s'&%$!?.\-]")


# ---------------------------------------------------------------------------
# references
# ---------------------------------------------------------------------------

def load_refs() -> list[dict]:
    manifest = REFS_DIR / "manifest.json"
    if not manifest.is_file():
        return []
    return json.loads(manifest.read_text(encoding="utf-8")).get("refs", [])


def _ref_catalogue(refs: list[dict]) -> str:
    lines = []
    for r in refs:
        lines.append(
            f"- {r.get('file', '?')}: {r.get('expression', '?')} / {r.get('outfit', '?')} / "
            f"{r.get('pose', '?')} - {r.get('use_when', '')}".rstrip(" -")
        )
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# text helpers
# ---------------------------------------------------------------------------

def _title_from_hook(hook: str, limit: int = 90) -> str:
    """Derive the title the thumbnail must not repeat when none is passed in.

    ``episode.py`` hands ``make_thumbnail`` only the episode hook, so the first
    sentence of it is the closest thing to a title we have. Kept short so the
    "do not repeat the title" overlap check stays meaningful.
    """
    text = " ".join(str(hook or "").split())
    if not text:
        return ""
    first = _SENTENCE_SPLIT.split(text)[0].strip()
    if len(first) > limit:
        cut = first[:limit]
        if " " in cut:
            cut = cut.rsplit(" ", 1)[0]
        first = cut.rstrip(" ,;:-")
    return first


def _first_sentence(hook: str, limit: int = 180) -> str:
    text = " ".join(str(hook or "").split())
    if not text:
        return ""
    first = _SENTENCE_SPLIT.split(text)[0].strip() or text
    return first if len(first) <= limit else first[:limit].rsplit(" ", 1)[0]


def _graphic_language(show: str) -> str:
    key = str(show or "").strip().lower()
    base = GRAPHIC.get(key) or GRAPHIC.get(key.split(" ")[0]) or (
        f"dark, high-contrast technology documentary graphic for {show or 'the channel'}"
    )
    accent_name = ACCENT.get(key, ACCENT.get(key.split(" ")[0], (None, "")))[1]
    return f"{base}, {accent_name} accent lighting" if accent_name else base


def _validated_words(title: str, raw: Any, hook: str, subject: str) -> str:
    """Clean the model's words, enforce the hard rules, fall back deterministically."""
    words = _WORD_STRIP.sub("", str(raw or "")).strip().strip('"').strip("'")
    words = " ".join(words.split())
    if not words or words.upper() in {"NONE", "NO TEXT", "-"}:
        return ""
    try:
        return R.check_phrase(title, words, max_words=MAX_WORDS) or ""
    except R.PhraseRejected:
        pass
    try:
        return R.check_phrase(title, R.derive_phrase(title, hook, subject,
                                                     max_words=MAX_WORDS),
                              max_words=MAX_WORDS) or ""
    except R.PhraseRejected:
        return ""


def _llm_call(llm) -> Callable[..., str] | None:
    """Adapt the pipeline LLM to ``llm_call(messages, max_tokens=, temperature=)``."""
    if llm is None:
        return None

    def call(messages, max_tokens: int = 32, temperature: float = 0.7) -> str:
        system = "\n".join(str(m.get("content", "")) for m in messages
                           if m.get("role") == "system")
        user = "\n".join(str(m.get("content", "")) for m in messages
                         if m.get("role") != "system")
        chat = getattr(llm, "chat", None)
        if chat is None:
            return ""
        try:
            return chat(system, user, temperature=temperature,
                        max_tokens=max_tokens) or ""
        except Exception:  # noqa: BLE001 - the rules module treats "" as "no text"
            return ""

    return call


# ---------------------------------------------------------------------------
# creative direction (LLM)
# ---------------------------------------------------------------------------

def select_creative(llm, show: str, hook: str, refs: list[dict]) -> dict:
    """Pick the reference photo, the 0-3 on-image words, and the single subject.

    Returning keys: ``ref`` (file name), ``text`` (validated words or "" for no
    text), ``subject`` (one sentence, the one moment to depict) and
    ``background`` (the show's graphic language, kept for older callers).
    """
    title = _title_from_hook(hook) or show or "this episode"
    catalogue = _ref_catalogue(refs)
    fallback_subject = _first_sentence(hook) or f"one striking moment from {show or 'the episode'}"

    try:
        data = llm.json_call(
            "You art-direct YouTube thumbnails. Reply with JSON only, no commentary.",
            f"Channel: {show}\n"
            f"Video title (already shown beside the thumbnail): {title}\n"
            f"Episode hook:\n{hook}\n\n"
            f"Available reference photos of the host:\n{catalogue}\n\n"
            "Three decisions:\n"
            '1. "ref": the exact file name whose expression, outfit and pose best match '
            "this episode's emotional argument.\n"
            '2. "text": 0 to 3 words to render inside the image that ADD something the title '
            "does not say - a question, an emotion or an outcome. Never a word or phrase "
            "already in the title, never a description of what is literally in the picture. "
            "Reply with the single word NONE if the picture should carry no text at all.\n"
            '3. "subject": one sentence naming the single most striking visual moment to '
            "depict - one idea, one subject that fills at least half the frame.\n\n"
            'Return JSON: {"ref": "<exact file name from the list>", "text": "<words or NONE>", '
            '"subject": "<one sentence>"}',
            temperature=0.5,
            max_tokens=400,
        )
    except Exception:  # noqa: BLE001 - deterministic direction beats a lost thumbnail
        data = {}
    if not isinstance(data, dict):
        data = {}

    chosen = str(data.get("ref") or "").strip()
    valid = {str(r.get("file")) for r in refs}
    if chosen not in valid:
        chosen = str(refs[0].get("file")) if refs else ""

    subject = " ".join(str(data.get("subject") or "").split()).strip()
    if not subject:
        subject = fallback_subject

    words = _validated_words(title, data.get("text"), hook, subject)
    return {
        "ref": chosen,
        "text": words,
        "subject": subject,
        "background": _graphic_language(show),
    }


def _normalise_creative(creative: dict | None, show: str, hook: str,
                        refs: list[dict]) -> dict:
    """Accept a fresh choice or a cached/older plan and make every key safe.

    ``episode.py`` caches ``select_creative`` output in ``thumbnail-plan.json``
    keyed by script hash, so plans written before this module existed can show
    up without ``subject`` (and with words that pre-date the rules).
    """
    choice = dict(creative or {})
    title = _title_from_hook(hook) or show or "this episode"

    chosen = str(choice.get("ref") or "").strip()
    valid = {str(r.get("file")) for r in refs}
    if chosen not in valid:
        chosen = str(refs[0].get("file")) if refs else ""

    subject = " ".join(str(choice.get("subject") or "").split()).strip()
    if not subject:
        subject = _first_sentence(hook) or f"one striking moment from {show or 'the episode'}"

    words = choice.get("text", choice.get("phrase"))
    validated = _validated_words(title, words, hook, subject) if words else ""

    return {
        "ref": chosen,
        "text": validated,
        "subject": subject,
        "background": str(choice.get("background") or _graphic_language(show)),
    }


# ---------------------------------------------------------------------------
# composition is the image model's job now
# ---------------------------------------------------------------------------

def compose_thumbnail(*_args, **_kwargs) -> Path:
    """Removed: PIL composition is banned for thumbnails.

    Kept only so an out-of-tree caller fails loudly instead of silently
    producing a scrim + pasted face + drawn-on caption.
    """
    raise RuntimeError(
        "compose_thumbnail no longer exists: thumbnails are rendered whole by the image "
        "model through yt_thumbnail_rules.make(). PIL text, scrims, person pastes and any "
        "post-hoc overlay are banned - call make_thumbnail() instead."
    )


# ---------------------------------------------------------------------------
# the pipeline entry point
# ---------------------------------------------------------------------------

def make_thumbnail(llm, show: str, hook: str, out_dir: Path, episode_slug: str,
                   creative: dict | None = None) -> Path:
    """One Codex image call produces the finished 1280x720 thumbnail.

    The chosen reference photo rides along as an IDENTITY reference; the words
    and the subject come from :func:`select_creative` (or ``creative``), and
    ``yt_thumbnail_rules`` renders art + typography together.
    """
    refs = load_refs()
    if not refs:
        raise RuntimeError(f"no thumbnail references in {REFS_DIR}")

    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    choice = (creative if creative is not None
              else select_creative(llm, show, hook, refs))
    choice = _normalise_creative(choice, show, hook, refs)

    ref_meta = next((r for r in refs if str(r.get("file")) == choice["ref"]), refs[0])
    ref_path = Path(str(ref_meta.get("path"))).resolve()
    if not ref_path.is_file():
        raise RuntimeError(f"thumbnail reference missing on disk: {ref_path}")

    title = _title_from_hook(hook) or show or "this episode"
    subject = choice["subject"]
    phrase = choice["text"]

    identity_ref = {
        "path": str(ref_path),
        "role": "identity",
        "note": (
            "This is the host's face - reproduce this exact person exactly (same face, "
            "hair, beard and build). Match the expression "
            f"({ref_meta.get('expression', 'neutral')}) and wardrobe "
            f"({ref_meta.get('outfit', 'as shown')}). Ignore its plain white studio "
            "background and framing; build the scene from this prompt."
        ),
    }

    out_path = out_dir / f"{episode_slug}_thumb.png"
    info = R.make(
        show=show,
        title=title,
        hook=" ".join(str(hook or "").split())[:1200],
        subject=subject,
        out_path=out_path,
        phrase=phrase or None,  # None lets the rules ask the model once more (may answer NONE)
        refs=[identity_ref],
        aspect=ASPECT,
        extra_style=_graphic_language(show),
        llm_call=_llm_call(llm),
        max_words=MAX_WORDS,
    ) or {}

    # yt_thumbnail_rules.normalize() writes PNG + a JPEG sibling; publishers
    # (publish.py) upload with image/jpeg, so hand them the JPEG when it landed.
    produced = Path(str(info.get("path") or out_path))
    jpeg = produced.with_suffix(".jpg")
    path = jpeg if jpeg.is_file() else produced

    prompt_path = out_dir / f"{episode_slug}_thumb_prompt.txt"
    sidecar = {
        "choice": choice,
        "ref": ref_meta,
        "ref_used": str(ref_path),
        "title": title,
        "subject": subject,
        "phrase": info.get("phrase") or phrase or "",
        "prompt": str(prompt_path),
        "prompt_path": str(prompt_path),
        "thumbnail": str(path),
        "png": str(produced),
        "model": info.get("model"),
        "quality": info.get("quality"),
        "seconds": info.get("seconds"),
    }
    (out_dir / f"{episode_slug}_thumb.json").write_text(
        json.dumps(sidecar, indent=2, ensure_ascii=False), encoding="utf-8")
    return path
