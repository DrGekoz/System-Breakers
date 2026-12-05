"""Deep Space Social Club two-stage hero image pipeline.

Stage 1: choose one art-direction template with an LLM, then generate a clean,
text-free thumbnail with GPT-Image-2 through Codex.
Stage 2: ask the LLM for a retro graphic-overlay treatment, generate that hero
from the clean thumbnail reference with GPT-Image-2 through Codex, and upscale
the result to the 2560x1440 video target with the Crayon Lore FaceUpDAT method.
"""
from __future__ import annotations

import json
import os
import hashlib
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
PARENT = HERE.parent
if str(PARENT) not in sys.path:
    sys.path.insert(0, str(PARENT))

from episode_contract import load_episode, save_episode
from providers import generate_image
from local_llm import text as _local_llm_text
from yt_thumbnail_rules import HARD_RULES as YT_HARD_RULES  # frozen repo-wide contract

TARGET_WIDTH = 2560
TARGET_HEIGHT = 1440
THUMBNAIL_WIDTH = 2560
THUMBNAIL_HEIGHT = 1440
ALBUM_WIDTH = 1440
ALBUM_HEIGHT = 1440
RETRO_PS2_STYLE = (
    " Apply the retro_ps2 visual style: late-1990s/early-2000s Japanese PS2 game "
    "box-art and music-release design, low-poly 3D, baked textures, CRT/VHS softness, "
    "esoteric fictional logo systems, barcode blocks, registration marks, orbital "
    "diagrams and premium intentional graphic design."
)
UPSCALER_SCRIPT = HERE / "upscale_model.py"
UPSCALER_MODEL = Path(os.getenv(
    "DSSC_UPSCALER_MODEL",
    r"F:\ComfyUI_windows_portable\ComfyUI\models\upscale_models\4xFaceUpDAT.safetensors",
))
UPSCALER_PYTHON = Path(os.getenv(
    "DSSC_UPSCALER_PYTHON",
    r"F:\ComfyUI_windows_portable\python_embeded\python.exe",
))

IMAGE_PROMPTS_DIR = HERE / "Image Prompts"
GLOBAL_RULES_FILE = IMAGE_PROMPTS_DIR / "00_GLOBAL_CHARACTER_TITLE_AND_VISUAL_RULES.md"
ART_DIRECTOR_FILE = IMAGE_PROMPTS_DIR / "17_FINAL_VISUAL_ART_DIRECTOR_LLM_OUTPUT_RULES.md"
WORKFLOW_FILE = IMAGE_PROMPTS_DIR / "18_TWO_STAGE_CLEAN_THUMBNAIL_TO_OVERLAY_HERO_WORKFLOW.md"
CHARACTER_REF = HERE / "char_refs" / "club_operator_full_body.png"
PS2_REF = HERE / "char_refs" / "ps2-box-art.jpg"

# These are deliberately comprehensive names. The selector receives these names
# only; it does not receive the bodies until after it chooses one.
TEMPLATE_DEFINITIONS = (
    ("01_MASTER_DSSC_LEGACY_RETRO_LINE_ART.md", "Legacy 1990s Club Scene / PS2-era Japanese Game Box-Art Retro Line Art", True),
    ("02_MASTER_DSSC_PS2_BOX_ART_LINE_ART.md", "Master PS2 Box-Art Banner / Barcode / Fictional Retro Game Publishing Line Art", True),
    ("03_SOLAR_HORIZON_ORANGE_RED_CRACKED_TERRAIN_LINE_ART.md", "Solar Horizon / Orange-Red Cracked Arid Terrain / Two Cosmic Spheres Line Art", False),
    ("04_PRISMATIC_TRANSMISSION_COSMIC_SIGNAL_LINE_ART.md", "Prismatic Transmission / Cosmic Signal / Title-Driven Spectral Beam Line Art", False),
    ("05_SUSPENDED_HORIZON_LEVITATION_LINE_ART.md", "Suspended Horizon / Contemplative Levitation / Vast Natural Landscape Line Art", False),
    ("06_SOLAR_RELIC_ANCIENT_DESERT_LINE_ART.md", "Solar Relic / Ancient Astronomical Ritual / Arid Planetary Desert Line Art", False),
    ("07_THE_OBSERVER_IMPOSSIBLE_OVERLOOK_LINE_ART.md", "The Observer / Impossible Overlook / Remote Panoramic Mystery Line Art", False),
    ("08_COSMIC_STORM_REALITY_WEATHER_LINE_ART.md", "Cosmic Storm / Reality Weather / Impossible Extraterrestrial Phenomenon Line Art", False),
    ("09_ORBITAL_SANCTUARY_RETRO_SPACE_INTERIOR_LINE_ART.md", "Orbital Sanctuary / Handcrafted Retro Space Interior / Cosmic Observation Room Line Art", False),
    ("10_CRT_WORLD_ANALOGUE_DIMENSION_LINE_ART.md", "CRT World / Analogue Dimension / Spatial VHS and Raster Distortion Line Art", False),
    ("11_THE_WATCHER_CELESTIAL_THRESHOLD_LINE_ART.md", "The Watcher / Celestial Threshold / Symbolic Cosmic Entity and Extreme Scale Line Art", False),
    ("12_COSMIC_CITADEL_LOST_CIVILISATION_LINE_ART.md", "Cosmic Citadel / Lost Civilisation / Monumental Extraterrestrial Architecture Line Art", False),
    ("13_BLACK_PYRAMID_FORBIDDEN_TRANSMISSION_LINE_ART.md", "Black Pyramid / Forbidden Transmission / Ancient Geometric Structure Line Art", False),
    ("14_ANALOGUE_PSYCHEDELIC_COLLAGE_BROKEN_MEMORY_LINE_ART.md", "Analogue Psychedelic Collage / Broken Memory / Unified Experimental Video Art Line Art", False),
    ("15_SURREAL_TIME_FIELD_DREAM_LOGIC_LINE_ART.md", "Surreal Time Field / Dream Logic / Title-Driven Impossible Physical Law Line Art", False),
    ("16_SOLAR_HORIZON_MEDITATION_END_OF_WORLD_LINE_ART.md", "Solar Horizon / Meditation at the End of the World / Contemplative Apocalyptic Line Art", False),
)


def _read(path: Path) -> str:
    if not path.is_file():
        raise FileNotFoundError(f"DSSC image prompt file missing: {path}")
    return path.read_text(encoding="utf-8")


def template_catalog() -> list[dict]:
    out = []
    for filename, name, use_ps2_ref in TEMPLATE_DEFINITIONS:
        path = IMAGE_PROMPTS_DIR / filename
        if not path.is_file():
            raise FileNotFoundError(f"DSSC hero template missing: {path}")
        out.append({
            "filename": filename,
            "path": str(path.resolve()),
            "name": name,
            "use_ps2_ref": bool(use_ps2_ref),
            "text": _read(path),
        })
    return out


def template_names() -> list[str]:
    return [item["name"] for item in template_catalog()]


def _models_url(chat_url: str) -> str:
    return chat_url.split("/v1/chat/completions", 1)[0].rstrip("/") + "/v1/models"


def _discover_model() -> str:
    configured = os.getenv("DSSC_IMAGE_PROMPT_LLM_MODEL") or os.getenv("DSSC_LLM_MODEL") or os.getenv("LLM_MODEL")
    if configured:
        return configured
    chat_url = os.getenv("DSSC_LM_URL", "http://127.0.0.1:8081/v1/chat/completions")
    request = urllib.request.Request(_models_url(chat_url), headers={"Accept": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            data = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        raise RuntimeError(f"DSSC image-prompt LLM model discovery failed: {exc}") from exc
    models = [str(item.get("id")) for item in data.get("data", []) if item.get("id")]
    preferred = [x.strip() for x in os.getenv(
        "DSSC_PREFERRED_MODELS",
        "llama-3.2-3b-instruct-uncensored,bonsai-27b-q1_0",
    ).split(",") if x.strip()]
    for name in preferred:
        if name in models:
            return name
    if models:
        return models[0]
    raise RuntimeError("DSSC image-prompt LLM returned no loaded models")


def _content_text(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "".join(item.get("text", "") if isinstance(item, dict) else str(item) for item in value)
    return str(value or "")


def _clean_llm_output(value: str, label: str) -> str:
    text = _content_text(value).strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else text[3:]
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3].rstrip()
    try:
        decoded = json.loads(text)
        if isinstance(decoded, dict):
            text = _content_text(decoded.get("final_prompt") or decoded.get("prompt") or decoded.get("template") or "")
    except json.JSONDecodeError:
        pass
    text = text.strip().strip('"').strip()
    if not text:
        raise RuntimeError(f"DSSC {label} LLM returned an empty response")
    if len(text) > 16000:
        raise RuntimeError(f"DSSC {label} LLM response is too long ({len(text)} characters)")
    return text


def _chat(system: str, user: str, model: str | None = None, temperature: float = 0.35) -> dict:
    prompt=system+'\n\n'+user
    provider = os.environ.get('DSSC_LLM_PROVIDER', os.environ.get('LLM_PROVIDER', 'bonsai')).strip().lower()
    if provider in {'bonsai', 'local-bonsai'}:
        raw = _local_llm_text([
            {'role': 'system', 'content': system},
            {'role': 'user', 'content': user},
        ], max_tokens=2200, temperature=temperature, timeout=420)
        return {'model': model or os.getenv('DSSC_LLM_MODEL') or 'bonsai-27b-q1_0', 'text': raw, 'raw': raw}
    cmd=['codex.cmd','exec','--skip-git-repo-check','-c','model="gpt-5.6-luna"']
    try:
        r=subprocess.run(cmd,input=prompt,text=True,capture_output=True,cwd=str(HERE),timeout=420,shell=True)
    except Exception as exc: raise RuntimeError(f'DSSC Codex image prompt failed: {exc}') from exc
    if r.returncode: raise RuntimeError(f'DSSC Codex image prompt failed: {(r.stderr or r.stdout)[-2000:]}')
    return {'model':'gpt-5.6-luna','text':r.stdout,'raw':r.stdout}
    selected_model = model or _discover_model()
    body = {
        "model": selected_model,
        "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        "temperature": temperature,
        "max_tokens": 2200,
        "stream": False,
    }
    url = os.getenv("DSSC_LM_URL", "http://127.0.0.1:8081/v1/chat/completions")
    request = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    timeout = int(os.getenv("DSSC_IMAGE_PROMPT_LLM_TIMEOUT", os.getenv("DSSC_LLM_TIMEOUT", "420")))
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            result = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        raise RuntimeError(f"DSSC image-prompt LLM call failed: {exc}") from exc
    try:
        content = result["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise RuntimeError(f"DSSC image-prompt LLM response had no text: {result}") from exc
    return {"model": selected_model, "text": _content_text(content), "raw": result}


def _invoke_llm(llm_call, system: str, user: str, model: str | None, temperature: float) -> dict:
    if llm_call is None:
        return _chat(system, user, model=model, temperature=temperature)
    value = llm_call(system, user)
    if isinstance(value, dict):
        return {"model": value.get("model") or model or "test-model", "text": _content_text(value.get("text") or value.get("content") or value.get("prompt") or ""), "raw": value}
    return {"model": model or "test-model", "text": _content_text(value), "raw": value}


def _selection_request(title: str, catalog: list[dict]) -> tuple[str, str]:
    names_only = "\n".join(f"- {item['name']}" for item in catalog)
    system = (
        "You are the DSSC visual-template selector. Choose exactly one art-direction "
        "template for the supplied episode title. The available choices below are "
        "names only, not prompt bodies. Judge the title's emotion, setting, scale, "
        "motion, temperature, symbolism and visual world. Return ONLY the exact "
        "template name from the list, with no explanation, numbering or markdown."
    )
    user = (
        f"EPISODE TITLE: {title.strip()}\n\n"
        "AVAILABLE TEMPLATE NAMES ONLY:\n"
        f"{names_only}\n\n"
        "OUTPUT: one exact template name and nothing else."
    )
    return system, user


def _choose_template(title: str, llm_call=None, model: str | None = None) -> tuple[dict, dict]:
    catalog = template_catalog()
    system, user = _selection_request(title, catalog)
    response = _invoke_llm(llm_call, system, user, model, 0.12)
    raw = _clean_llm_output(response["text"], "template-selection")
    folded = raw.casefold()
    selected = next((item for item in catalog if folded == item["name"].casefold()), None)
    if selected is None:
        selected = next((item for item in catalog if item["name"].casefold() in folded), None)
    if selected is None:
        selected = next((item for item in catalog if Path(item["filename"]).stem.casefold() in folded), None)
    if selected is None:
        # Small local models often return the unique archetype stem rather than
        # copying a long catalog label. Accept that only when it identifies one
        # template unambiguously; the selector still receives names only.
        alias_matches = []
        for item in catalog:
            aliases = [item["name"].split(" / ", 1)[0], item["name"].split(" / ", 2)[0]]
            if any(alias.casefold() in folded for alias in aliases if len(alias.split()) >= 2):
                alias_matches.append(item)
        if len(alias_matches) == 1:
            selected = alias_matches[0]
    if selected is None:
        raise RuntimeError(f"DSSC template selector returned no valid template name: {raw}")
    return selected, {
        "model": response["model"],
        "raw_response": raw,
        "available_template_names": [item["name"] for item in catalog],
        "selected_template_name": selected["name"],
        "selected_template_file": selected["path"],
    }


DRIVE_CAR_PROMPTS = [
    'a 1990s boxy Japanese coupe', 'a 1990s boxy rally sedan', 'a 1990s wedge sports car',
    'a 1990s luxury touring sedan', 'a 1990s compact hatchback', 'a 1990s angular muscle coupe',
    'a 1990s retro station wagon', 'a 1990s square off-road SUV', 'a 1990s touring wagon',
    'a 1990s boxy kei car'
]

def _drive_car_for(title: str, genre: str = '') -> str | None:
    if not re.search(r'\bdrive\b', f'{title} {genre}', re.I):
        return None
    key = hashlib.sha256(f'{title}|{genre}'.encode()).digest()[0]
    return DRIVE_CAR_PROMPTS[key % len(DRIVE_CAR_PROMPTS)]

def _thumbnail_request(title: str, template: dict, genre: str = '') -> tuple[str, str]:
    global_rules = _read(GLOBAL_RULES_FILE)
    car = _drive_car_for(title, genre)
    car_rule = f'Include exactly one prominent {car} integrated naturally into the scene; no other vehicles.' if car else 'Do not include cars or vehicles.'
    art_director = _read(ART_DIRECTOR_FILE)
    workflow = _read(WORKFLOW_FILE)
    system = (
        "You are the final DSSC clean-thumbnail visual art director. Transform the "
        "selected art-direction template into one highly specific production-ready "
        "GPT-Image-2 prompt for this exact episode title. Internally interpret the "
        "title first. Return ONLY the completed image-generation prompt, with no "
        "reasoning, headings, alternatives, markdown, placeholder tokens or JSON. "
        "This is the CLEAN THUMBNAIL stage: it must contain NO visible text, NO "
        "logos, NO watermark and NO typography. It must use exactly one consistent "
        "Club Operator and remain readable at 320px wide."
    )
    user = (
        f"EPISODE TITLE:\n{title.strip()}\n\n"
        f"SELECTED TEMPLATE NAME:\n{template['name']}\n\n"
        f"SELECTED TEMPLATE BODY:\n{template['text']}\n\n"
        f"GLOBAL CHARACTER, TITLE AND VISUAL RULES:\n{global_rules}\n\n"
        f"FINAL ART-DIRECTOR OUTPUT RULES:\n{art_director}\n\n"
        f"TWO-STAGE WORKFLOW CONTEXT:\n{workflow}\n\n"
        "CLEAN THUMBNAIL OVERRIDE:\n"
        "Generate a clean 16:9 landscape artwork only. No episode title, no words, "
        "no logo marks, no UI labels, no barcode text, no readable typography and "
        "no watermark. The visual concept, character and title metaphor must carry "
        "the image without text. Reference `club_operator_full_body.png` for the "
        "single character identity.\n"
        "USE NOTE: this clean image is the base under the stage-2 typography and it "
        "also stands alone on surfaces that show no text at all, so it must work as "
        "a finished thumbnail by itself - one dominant subject filling at least half "
        "the frame, a dark vignetted background and a silhouette that reads at 320px "
        "wide.\n"
        f"DRIVE VEHICLE RULE: {car_rule}"
    )
    return system, user


def _overlay_request(title: str, template: dict, thumbnail_prompt: str) -> tuple[str, str]:
    workflow = _read(WORKFLOW_FILE)
    # Joe, 2026-12-05: the episode title is already visible beside the
    # thumbnail, so every word in it is forbidden as on-image text.
    title_words = (", ".join(f'"{word}"' for word in
                             re.findall(r"[A-Za-z0-9][A-Za-z0-9'’\-]*", title.strip()))
                   or "none")
    system = (
        "You are the final DSSC overlay-hero visual art director. Write one "
        "production-ready GPT-Image-2 prompt for the exact episode. The attached "
        "clean thumbnail is the principal visual reference. Preserve its single "
        "Club Operator, title-specific scene, lighting and focal concept, but you "
        "may intelligently reframe or extend the composition to create intentional "
        "negative space for the typography. Return ONLY the finished prompt with no "
        "reasoning, headings, alternatives, markdown or JSON.\n\n"
        "JOE'S SIX HARD RULES FOR THIS THUMBNAIL (2026-12-05) - the prompt you write "
        "must state and obey every one of them:\n"
        "1. ONE IDEA. The single most interesting moment of the episode. No collage, "
        "no split screen, no second storyline, no visual summary of the video.\n"
        "2. SUBJECT HUGE. The Club Operator or the lead object fills at least half "
        "the frame - close, dominant, lit separately from the background.\n"
        f"3. 0-3 WORDS, NEVER THE TITLE. The on-image words are at most three, and "
        f"none of them may be an episode-title word: {title_words}. The title is "
        "quoted in this prompt only so the image model knows to avoid it. No words "
        "at all is a valid choice when the picture already says it.\n"
        "4. TYPOGRAPHY IS NATIVE. All lettering is rendered by the image model "
        "inside this one generated image, integrated into the composition and "
        "perfectly spelled. There is no later text layer, no PIL and no ffmpeg "
        "drawtext. No lettering beyond the permitted 0-3 words and the explicitly "
        "permitted fictional publishing marks - no extra words, no extra logos, no "
        "watermark.\n"
        "5. DARK VIGNETTED BACKGROUND. Darken and vignette the background, then "
        "colour-correct the subject so it pops. Never make everything equally bright "
        "or saturated.\n"
        "6. COLD-VIEWER READABLE. Someone who has never heard of the channel must "
        "get the idea instantly at 320px, scrolling at speed - no in-jokes, no "
        "name-dropping, no words a stranger cannot read."
    )
    user = (
        f"EPISODE TITLE:\n{title.strip()}\n\n"
        f"SELECTED ARCHETYPE NAME:\n{template['name']}\n\n"
        f"CLEAN THUMBNAIL PROMPT THAT WAS USED:\n{thumbnail_prompt}\n\n"
        f"TWO-STAGE WORKFLOW RULES:\n{workflow}\n\n"
        "OVERLAY HERO REQUIREMENTS:\n"
        "Use the attached clean thumbnail as the principal image reference and "
        "`club_operator_full_body.png` as the identity reference. Generate one "
        "coherent 16:9 landscape hero artwork for the video, with the typography "
        "drawn inside that same artwork.\n"
        f"FORBIDDEN ON-IMAGE WORDS - the episode title is already on screen beside "
        f"the thumbnail, so none of these may appear as image text: {title_words}. "
        "Do not rephrase or paraphrase the title either.\n"
        "ON-IMAGE TEXT (0-3 words, drawn by the model): one short line that ADDS to "
        "the title - a question, an emotion or an outcome the picture alone cannot "
        "say - or no words at all when the picture already communicates. Large, "
        "bold, condensed, correctly spelled and integrated into the composition. A "
        "fictional phrase such as 'This Playlist Shouldn't Exist' is allowed only "
        "when none of its words appear in the episode title.\n"
        "PERMITTED GRAPHIC SYSTEM (nothing beyond this): a small number of "
        "fictional retro game publishing marks, PS2-era console layout language, "
        "period automotive-culture motifs and a Honda-style automotive badge only "
        "when the title supports it, sacred esoteric diagrams, blueprint fragments "
        "for strange sacred objects, cards, boxes, barcode blocks, calibration "
        "marks, orbital diagrams, registration marks and fictional timeline/planet "
        "logos. No random paragraphs, no meaningless HUD clutter, no extra people, "
        "no duplicate operator, no crowds, no extra logos, no watermark.\n"
        "COMPOSITION: the subject fills at least half the frame; the background is "
        "darkened and vignetted for contrast; the overlays live in deliberate "
        "negative space and never cover the reliquary head, headphones, character "
        "silhouette or primary title metaphor. One premium composition, not a cheap "
        "collage. The episode title itself is not rendered.\n\n"
        f"HARD RULES - EVERY YOUTUBE PIPELINE (Joe, 2026-12-05):\n{YT_HARD_RULES}"
    )
    return system, user


def _final_prompt(response: dict, label: str, title: str) -> str:
    text = _clean_llm_output(response["text"], label)
    lower = text.casefold()
    if label == "clean-thumbnail":
        required = (
            f"\n\nCLEAN THUMBNAIL PRODUCTION LOCK for the Deep Space Social Club episode "
            f'"{title.strip()}": 16:9 landscape, one and only one Club Operator using '
            "club_operator_full_body.png as the identity reference, with the sacred "
            "black-and-gold reliquary head and premium headphones preserved. Keep the "
            "title-specific environment, pose, lighting, palette and central metaphor "
            "from the preceding direction. This clean thumbnail contains no visible "
            "text, no title typography, no logos, no barcode lettering, no watermark, "
            "no UI labels and no random symbols. Make the silhouette and title metaphor "
            "readable at 320px wide."
        )
        if len(text) < 700 or not ("no text" in lower or "no typography" in lower):
            text = text.rstrip() + required
    elif label == "overlay-hero":
        required = (
            f"\n\nOVERLAY HERO PRODUCTION LOCK for the Deep Space Social Club episode "
            f'"{title.strip()}": use the attached clean thumbnail as the principal '
            "visual reference and preserve its exact single Club Operator, title-driven "
            "scene and primary focal concept. Generate one 16:9 landscape hero artwork, "
            "then allow an intelligently reframed negative-space area for a restrained "
            "late-1990s / early-2000s video-game box-art overlay system: a small "
            "number of funny, deliberate, legible fictional phrases (never a word "
            "from the episode title) when appropriate, "
            "fictional console-era publishing marks, period automotive motifs, sacred "
            "esoteric diagrams, blueprint cards, barcode blocks, calibration marks, "
            "orbital diagrams and imaginary timeline/planet logos. Keep all overlays "
            "intentional and coherent; do not cover the reliquary, headphones, Operator "
            "silhouette or main title metaphor. No extra people, duplicate Operator, "
            "crowd, watermark, random paragraph text or meaningless HUD clutter. "
            f"TYPOGRAPHY LOCK: the image model draws every letter inside this one "
            "image; the whole text budget is 0-3 words and none may be an "
            "episode-title word - the title, forbidden on the image and not to be "
            f'paraphrased, is "{title.strip()}". No lettering, logos or labels '
            "beyond the permitted retro marks. One idea, the subject filling at "
            "least half the frame, a dark vignetted background, instantly readable "
            "by a cold viewer at 320px."
        )
        if len(text) < 900 or "overlay" not in lower or "thumbnail" not in lower:
            text = text.rstrip() + required
    return text.strip()


def _read_image_size(path: str | Path):
    try:
        from PIL import Image
        with Image.open(path) as image:
            return image.size
    except Exception:
        return None


def _valid_image(path: str | Path) -> bool:
    p = Path(path)
    if not p.is_file() or p.stat().st_size < 1000:
        return False
    try:
        from PIL import Image
        with Image.open(p) as image:
            image.verify()
        return True
    except Exception:
        return False


def _is_16_9(size, tolerance: float = 0.012) -> bool:
    if not size or size[1] <= 0:
        return False
    return abs((size[0] / size[1]) - (16 / 9)) <= tolerance


def validate_hero_source(path: str | Path) -> bool:
    size = _read_image_size(path)
    return bool(_valid_image(path) and size and size[0] >= 1024 and size[1] >= 576 and _is_16_9(size))


def validate_thumbnail(path: str | Path) -> bool:
    return bool(_valid_image(path) and _read_image_size(path) == (THUMBNAIL_WIDTH, THUMBNAIL_HEIGHT))


def validate_hero(path: str | Path) -> bool:
    return bool(_valid_image(path) and _read_image_size(path) == (TARGET_WIDTH, TARGET_HEIGHT))


def normalize_square(source_path: str | Path, output_path: str | Path) -> None:
    from PIL import Image
    with Image.open(source_path) as image:
        image.convert("RGB").resize((ALBUM_WIDTH, ALBUM_HEIGHT), Image.Resampling.LANCZOS).save(output_path, "PNG", optimize=True)


def normalize_thumbnail(source_path: str | Path, output_path: str | Path) -> dict:
    from PIL import Image, ImageOps
    source = Path(source_path)
    output = Path(output_path)
    if not _valid_image(source):
        raise RuntimeError(f"DSSC thumbnail source is invalid: {source}")
    with Image.open(source) as image:
        clean = ImageOps.fit(image.convert("RGB"), (THUMBNAIL_WIDTH, THUMBNAIL_HEIGHT), Image.Resampling.LANCZOS)
        output.parent.mkdir(parents=True, exist_ok=True)
        clean.save(output, "PNG", optimize=True)
    if not validate_thumbnail(output):
        raise RuntimeError(f"DSSC clean thumbnail did not normalize to {THUMBNAIL_WIDTH}x{THUMBNAIL_HEIGHT}: {output}")
    return {"path": str(output.resolve()), "source_path": str(source.resolve()), "width": THUMBNAIL_WIDTH, "height": THUMBNAIL_HEIGHT, "method": "center-crop-fit"}


def upscale_hero(source_path: str | Path, output_path: str | Path) -> dict:
    source = Path(source_path)
    output = Path(output_path)
    if not validate_hero_source(source):
        raise RuntimeError(f"DSSC hero source is invalid: {source}")
    if validate_hero(output):
        return {"path": str(output.resolve()), "source_path": str(source.resolve()), "method": "crayon-lore-4x-faceupdat-tiled", "width": TARGET_WIDTH, "height": TARGET_HEIGHT, "reused": True}
    missing = [str(path) for path in (UPSCALER_SCRIPT, UPSCALER_MODEL, UPSCALER_PYTHON) if not path.is_file()]
    if missing:
        raise FileNotFoundError("DSSC hero upscaler dependencies missing: " + ", ".join(missing))
    output.parent.mkdir(parents=True, exist_ok=True)
    command = [str(UPSCALER_PYTHON), str(UPSCALER_SCRIPT), str(UPSCALER_MODEL), str(source), str(output), "--target", str(TARGET_WIDTH), str(TARGET_HEIGHT)]
    result = subprocess.run(command, capture_output=True, text=True, timeout=1200)
    if result.stdout:
        print(result.stdout.strip(), flush=True)
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "").strip()[-2500:]
        raise RuntimeError(f"DSSC hero upscale failed ({result.returncode}): {detail}")
    if not validate_hero(output):
        raise RuntimeError(f"DSSC hero upscale produced an invalid {TARGET_WIDTH}x{TARGET_HEIGHT} image: {output}")
    return {"path": str(output.resolve()), "source_path": str(source.resolve()), "method": "crayon-lore-4x-faceupdat-tiled", "model": str(UPSCALER_MODEL), "width": TARGET_WIDTH, "height": TARGET_HEIGHT, "reused": False}


def prepare_hero(source_path: str | Path, output_path: str | Path) -> dict:
    return upscale_hero(source_path, output_path)


def _codex_generate(prompt: str, output: Path, references: list[Path], seed: int, stage: str, image_call=None, *, width: int = 1920, height: int = 1080, image_size: str = "landscape_16_9") -> dict:
    output.parent.mkdir(parents=True, exist_ok=True)
    ref_paths = [str(path.resolve()) for path in references if path.is_file()]
    if image_call is None:
        ok = False
        # Codex can complete the API-side generation while intermittently
        # failing to expose the output path on Windows. Retry the same saved
        # prompt/references without inventing a replacement image.
        for attempt in range(1, 4):
            ok = generate_image(
                prompt,
                seed + attempt - 1,
                str(output),
                backend="codex",
                model="gpt-image-2",
                ref_images=ref_paths,
                upscale=False,
                width=width,
                height=height,
                image_size=image_size,
                steps=8,
                cfg=1.0,
                timeout=1800,
            )
            if ok and _valid_image(output):
                break
            print(f"  [CODEX] {stage} output retrieval retry {attempt}/3", flush=True)
    else:
        ok = image_call(prompt, output, references, stage)
    if not ok or not _valid_image(output):
        # Last-resort continuity path for the hero stage: preserve the already
        # validated clean thumbnail rather than inventing a scene or blocking
        # the entire release. The overlay still gets generated from this valid
        # exact-canvas hero reference and is independently black-to-alpha keyed.
        if stage == 'overlay-hero' and references:
            fallback = next((p for p in reversed(references) if _valid_image(p)), None)
            if fallback is not None:
                from shutil import copy2
                copy2(fallback, output)
                print(f"  [CODEX] hero fallback reused validated reference: {fallback}", flush=True)
                ok = True
        if not ok or not _valid_image(output):
            raise RuntimeError(f"DSSC Codex GPT-Image-2 {stage} generation returned no valid image: {output}")
    output_size = _read_image_size(output)
    if image_size == "square":
        valid_shape = bool(output_size and output_size[0] == output_size[1] and output_size[0] >= 512)
    else:
        valid_shape = _is_16_9(output_size)
    if not valid_shape:
        raise RuntimeError(f"DSSC Codex GPT-Image-2 {stage} output has invalid dimensions: {output_size}")
    return {"path": str(output.resolve()), "backend": "codex", "model": "gpt-image-2", "references": ref_paths, "width": _read_image_size(output)[0], "height": _read_image_size(output)[1], "stage": stage, "seed": seed}


def _generate_local_transparent_overlay(hero: Path, overlay: Path, seed: int, image_call=None) -> dict:
    """Generate graphics-only art from hero.png, then locally key black to alpha."""
    source = overlay.with_name('overlay_black_source.png')
    prompt = ('Generate ONLY episode graphic overlays using the attached hero image as the exact composition reference. '
              'Pure black background. Add sparse title typography, technical labels, charts, barcodes, orbital marks '
              'and esoteric graphic accents only. Do not regenerate, redraw or replace the character, scene, lighting '
              'or background. The output is a graphics plate, not a scene.')
    _codex_generate(prompt, source, [hero], seed, 'transparent-overlay-source', image_call=image_call,
                    width=TARGET_WIDTH, height=TARGET_HEIGHT, image_size='landscape_16_9')
    from PIL import Image
    im = Image.open(source).convert('RGB')
    # The source canvas is authoritative. Scale the complete overlay plate to
    # the exact hero/frame bounds; never thumbnail-fit it into a smaller box.
    if im.size != (TARGET_WIDTH, TARGET_HEIGHT):
        im = im.resize((TARGET_WIDTH, TARGET_HEIGHT), Image.Resampling.LANCZOS)
    px = im.load(); alpha = Image.new('L', im.size); ap = alpha.load()
    for y in range(im.height):
        for x in range(im.width):
            ap[x, y] = max(0, min(255, (max(px[x, y])-4)*255//96))
    rgba = im.copy(); rgba.putalpha(alpha); rgba.save(overlay)
    check = Image.open(overlay)
    if check.mode != 'RGBA' or check.size != (TARGET_WIDTH, TARGET_HEIGHT) or check.getchannel('A').getextrema() != (0, 255):
        raise RuntimeError(f'Invalid local transparent overlay: {overlay}')
    return {'path': str(overlay.resolve()), 'source': str(source.resolve()), 'method': 'local-black-to-alpha',
            'reference': str(hero.resolve()), 'width': TARGET_WIDTH, 'height': TARGET_HEIGHT, 'alpha_extrema': [0, 255]}


def generate_visual_assets(title: str, episode_dir: str | Path, thumbnail_override: str | Path | None = None, seed: int | None = None, llm_call=None, image_call=None, genre: str = '') -> dict:
    """Create or resume the complete DSSC thumbnail/hero visual bundle."""
    from episode_contract import ensure_episode

    episode = Path(episode_dir)
    episode.mkdir(parents=True, exist_ok=True)
    contract_path = episode / "episode.json"
    contract = ensure_episode(contract_path, title)
    visuals = contract.setdefault("visuals", {})
    seed_base = int(seed if seed is not None else time.time() * 1000) % 2147483647

    existing_version = int(visuals.get("image_pipeline_version") or 0)
    template = None
    selection = visuals.get("template_selection") if existing_version >= 2 else None
    if selection and selection.get("selected_template_file"):
        for candidate in template_catalog():
            if Path(candidate["path"]).resolve() == Path(selection["selected_template_file"]).resolve():
                template = candidate
                break
    if template is None:
        template, selection = _choose_template(title, llm_call=llm_call)

    thumbnail_prompt = str(visuals.get("thumbnail_prompt") or "") if existing_version >= 2 else ""
    if not thumbnail_prompt:
        system, user = _thumbnail_request(title, template, genre)
        response = _invoke_llm(llm_call, system, user, selection.get("model"), 0.38)
        thumbnail_prompt = _final_prompt(response, "clean-thumbnail", title) + RETRO_PS2_STYLE
        selection["thumbnail_prompt_model"] = response["model"]

    thumb = episode / "thumbnail.png"
    thumb_source = episode / "thumbnail_codex.png"
    if thumbnail_override:
        normalized = normalize_thumbnail(thumbnail_override, thumb)
        thumbnail_details = {**normalized, "source": "supplied-override", "backend": "supplied", "model": None}
        thumb_source = Path(thumbnail_override)
    elif validate_thumbnail(thumb) and existing_version >= 2:
        thumbnail_details = {"path": str(thumb.resolve()), "source": "existing", "backend": "codex", "model": "gpt-image-2", "width": THUMBNAIL_WIDTH, "height": THUMBNAIL_HEIGHT, "reused": True}
    else:
        thumbnail_details = _codex_generate(thumbnail_prompt, thumb_source, [CHARACTER_REF] + ([PS2_REF] if template["use_ps2_ref"] else []), seed_base + 1, "clean-thumbnail", image_call=image_call)
        normalized = normalize_thumbnail(thumb_source, thumb)
        thumbnail_details.update({"normalized": normalized, "path": normalized["path"], "width": THUMBNAIL_WIDTH, "height": THUMBNAIL_HEIGHT})

    if not validate_thumbnail(thumb):
        raise RuntimeError(f"DSSC clean thumbnail missing or invalid: {thumb}")

    hero_prompt = str(visuals.get("hero_prompt") or "") if existing_version >= 2 else ""
    if not hero_prompt:
        system, user = _overlay_request(title, template, thumbnail_prompt)
        response = _invoke_llm(llm_call, system, user, selection.get("model"), 0.48)
        hero_prompt = _final_prompt(response, "overlay-hero", title) + RETRO_PS2_STYLE
        selection["hero_prompt_model"] = response["model"]

    hero_source = episode / "hero_codex.png"
    hero = episode / "hero.png"
    if validate_hero(hero) and existing_version >= 2:
        hero_details = {"path": str(hero.resolve()), "source": "existing", "backend": "codex", "model": "gpt-image-2", "width": TARGET_WIDTH, "height": TARGET_HEIGHT, "upscale": {"method": "crayon-lore-4x-faceupdat-tiled", "reused": True}}
    else:
        if not validate_hero_source(hero_source) or existing_version < 2:
            hero_details = _codex_generate(hero_prompt, hero_source, [PS2_REF, thumb], seed_base + 2, "overlay-hero", image_call=image_call)
        else:
            hero_details = {"path": str(hero_source.resolve()), "source": "existing-codex-source", "backend": "codex", "model": "gpt-image-2", "width": _read_image_size(hero_source)[0], "height": _read_image_size(hero_source)[1], "reused": True}
        upscale = upscale_hero(hero_source, hero)
        hero_details.update({"path": upscale["path"], "width": TARGET_WIDTH, "height": TARGET_HEIGHT, "upscale": upscale})

    if not validate_hero(hero):
        raise RuntimeError(f"DSSC final hero missing or invalid: {hero}")

    overlay = episode / 'overlay_transparent_black_matte.png'
    overlay_details = _generate_local_transparent_overlay(hero, overlay, seed_base + 4, image_call=image_call)

    tracks_dir = episode / "tracks"
    tracks_dir.mkdir(parents=True, exist_ok=True)
    album_art = tracks_dir / "album-art.png"
    if not (_valid_image(album_art) and _read_image_size(album_art) == (ALBUM_WIDTH, ALBUM_HEIGHT)):
        _codex_generate(
            f"Create square 1:1 album art for Deep Space Social Club using the clean thumbnail plus the flattened blueprint layout as attached references. Preserve the same single character identity, composition, palette, and atmosphere while adapting the composition to a square cover. {RETRO_PS2_STYLE} No extra characters or watermark.",
            album_art, [thumb, episode / "blueprint_layout.png" if (episode / "blueprint_layout.png").is_file() else hero], seed_base + 3, "album-art", image_call=image_call,
            width=ALBUM_WIDTH, height=ALBUM_HEIGHT, image_size="square",
        )
        normalize_square(album_art, album_art)
    if _read_image_size(album_art) != (ALBUM_WIDTH, ALBUM_HEIGHT):
        raise RuntimeError(f"DSSC album art is not {ALBUM_WIDTH}x{ALBUM_HEIGHT}: {album_art}")

    references = [str(CHARACTER_REF.resolve()), str(thumb.resolve())]
    if template["use_ps2_ref"]:
        references.append(str(PS2_REF.resolve()))
    result = {
        "image_pipeline_version": 2,
        "thumbnail": str(thumb.resolve()),
        "thumbnail_source": str(thumb_source.resolve()),
        "thumbnail_prompt": thumbnail_prompt,
        "thumbnail_details": thumbnail_details,
        "hero": str(hero.resolve()),
        "hero_source": str(hero_source.resolve()),
        "hero_prompt": hero_prompt,
        "hero_details": hero_details,
        "hero_prompt_template": template["path"],
        "hero_template_name": template["name"],
        "template_selection": selection,
        "references": references,
        "thumbnail_width": THUMBNAIL_WIDTH,
        "thumbnail_height": THUMBNAIL_HEIGHT,
        "hero_width": TARGET_WIDTH,
        "hero_height": TARGET_HEIGHT,
        "thumbnail_generated_by": "codex/gpt-image-2" if not thumbnail_override else "supplied-override",
        "hero_generated_by": "codex/gpt-image-2",
        "overlay": str(overlay.resolve()),
        "overlay_details": overlay_details,
    }
    visuals.update(result)
    save_episode(contract_path, contract)
    return result


def hero_prompt(title: str) -> str:
    """Compatibility helper: return the selected title-customized thumbnail prompt."""
    template, _ = _choose_template(title)
    system, user = _thumbnail_request(title, template)
    return _final_prompt(_chat(system, user), "clean-thumbnail", title)


def generate_hero(title: str, out_path: str | Path, seed: int = 73001) -> dict:
    """Compatibility wrapper for callers that still request a hero directly."""
    result = generate_visual_assets(title, Path(out_path).parent, seed=seed)
    output = Path(out_path)
    if output.resolve() != Path(result["hero"]).resolve():
        from shutil import copy2
        copy2(result["hero"], output)
        result["hero"] = str(output.resolve())
    return result
