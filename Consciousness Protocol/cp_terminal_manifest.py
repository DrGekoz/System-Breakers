#!/usr/bin/env python3
"""
cp_terminal_manifest.py — builds the Remotion TerminalPromptVideo manifest
for CONSCIOUSNESS PROTOCOL brain-hack videos.

The manifest drives a black-screen terminal composition:
  - The ENTIRE spoken script types out in a terminal window in SYNC with
    the AI voice (word timings from faster-whisper on the voice track).
  - Green-on-black data visualisation panels (line/bar/pie/flow/gauge/
    scatter/radar/matrix) fill the rest of the screen. A RANDOM LAYOUT
    from a catalog (2/4/6/8 panels, mixed sizes) is chosen per video,
    and the WEALTH SIGNAL counter is always present.

Usage:
  python cp_terminal_manifest.py --idea <slug> --out manifest.json \
      --voice episodes/epN/audio/voice.wav [--width 2560 --height 1440 --fps 24]

Pipeline stages:
  1. Load the framework (episodes/epN/framework.json) for the title/hook.
  2. Gather the TTS paragraph clips (episodes/epN/tts/p*.wav) and map each
     paragraph text to its clip.
  3. faster-whisper the concatenated voice track for word timings.
  4. LLM designs the chart panel layout (8 panels, varied, topic-suited).
  5. Assemble the manifest JSON for Remotion TerminalPromptVideo.
"""
import argparse
import json
import os
import random
import re
import subprocess
import sys
import urllib.request
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent

sys.path.insert(0, str(PROJECT_DIR))
import consciousness_protocol as cp  # noqa: E402

LM_STUDIO_URL = "http://127.0.0.1:8081/v1/chat/completions"

# All :8081 traffic goes through the shared Bonsai queue (bonsai_queue.py) so
# concurrent pipelines and agents queue for the single slot instead of racing it.
# Non-Bonsai URLs and short liveness probes pass straight through untouched.
try:  # pragma: no cover - optional integration
    from bonsai_queue import queued_urlopen as _queued_urlopen
except Exception:  # queue unavailable: never block generation
    def _queued_urlopen(request, timeout=420.0, **kwargs):
        import urllib.request as _urllib
        return _urllib.urlopen(request, timeout=timeout)



# ---------------------------------------------------------------------------
# faster-whisper word timings (CUDA12 DLLs fix from memory)
# ---------------------------------------------------------------------------
def _whisper_words(wav_path: str, language: str = "en"):
    """Return [{word, start, end}] for the voice track."""
    nvidia_bins = []
    for base in [os.path.join(sys.prefix, "Lib", "site-packages", "nvidia")]:
        if os.path.isdir(base):
            for name in os.listdir(base):
                p = os.path.join(base, name, "bin")
                if os.path.isdir(p):
                    nvidia_bins.append(p)
    # Windows DLL lookup does not reliably honour PATH for extension modules.
    # Register the CUDA12 package directories explicitly before importing
    # faster-whisper/ctranslate2.  ctranslate2 4.x needs CUDA 12 DLLs even
    # when the installed torch stack uses CUDA 13.
    os.environ["PATH"] = os.pathsep.join(nvidia_bins + [os.environ.get("PATH", "")])
    if hasattr(os, "add_dll_directory"):
        for dll_dir in nvidia_bins:
            try:
                os.add_dll_directory(dll_dir)
            except OSError:
                pass

    from faster_whisper import WhisperModel

    # CUDA12 wheels are preferred, but CPU int8 is a reliable fallback on
    # Windows when another CUDA runtime prevents ctranslate2 loading.
    whisper_device = os.environ.get("CP_WHISPER_DEVICE", "cuda").strip().lower()
    compute_type = "float16" if whisper_device == "cuda" else "int8"
    model = WhisperModel("small", device=whisper_device, compute_type=compute_type)
    segments, info = model.transcribe(
        wav_path, language=language, vad_filter=False, beam_size=5,
        word_timestamps=True,
    )
    words = []
    try:
        from tqdm import tqdm as _tqdm
        _has_tqdm = True
    except ImportError:
        _has_tqdm = False
    seg_iter = _tqdm(segments, desc="whisper", unit="seg", leave=False,
                     smoothing=0.3, mininterval=2.0) if _has_tqdm else segments
    for seg in seg_iter:
        for w in (seg.words or []):
            words.append({
                "word": w.word.strip(),
                "start": round(float(w.start), 3),
                "end": round(float(w.end), 3),
            })
    if _has_tqdm and hasattr(seg_iter, "close"):
        seg_iter.close()
    return words


# ---------------------------------------------------------------------------
# LLM chart layout design
# ---------------------------------------------------------------------------
CHART_LAYOUT_SYSTEM_PROMPT = (
    "You are the visual director of a Terminal Prompt Meditation video on "
    "CONSCIOUSNESS PROTOCOL. The video has a green terminal window on one "
    "side (the AI voice's script types there in sync) and green-on-black "
    "DATA PANELS filling the other side.\n\n"
    "PANEL SIZE CATEGORIES (pick from these; the layout engine places them):\n"
    "  LARGE  (big panels, ~half the chart area width, tall) - use for "
    "flow charts, line charts, comparison charts, area charts, matrix rain\n"
    "  MEDIUM (medium panels) - use for gauges, pie/donut, radar, scatter, "
    "progress bars, stat counters\n"
    "  SMALL  (small panels, ~1/3 width) - use for stat counters, small "
    "gauges, mini progress bars, sparkline data, geometric patterns\n\n"
    "You MUST select EXACTLY 4 LARGE, 4 MEDIUM, and 4 SMALL panels "
    "(12 total) - the layout engine will arrange them to fit. Each panel "
    "must be a DIFFERENT design where possible.\n\n"
    "AVAILABLE PANEL DESIGNS (pick cool ones, all green-on-black):\n"
    "  flow (steps), line (data), bar (data+labels), pie (labels+data), "
    "gauge (value+label), scatter (n, seed), radar (axes+values), "
    "matrix (hex lines), matrixRain (falling code, density), "
    "starfield (total stars), progressBars (bars: label+value 0-100), "
    "statCounter (label, value, prefix, suffix), comparison (seriesA+seriesB "
    "with labelA/labelB), area (data), geometric (rotating shapes)\n\n"
    "The data must fit the video theme (install confidence, wealth "
    "frequency, quantum field, etc).\n\n"
    "Also choose the TERMINAL SIDE:\n"
    "  \"terminalSide\": \"left\" or \"right\"\n\n"
    "Respond ONLY as JSON:\n"
    "{\"terminalSide\": \"left|right\", "
    "\"panels\": [{\"size\": \"LARGE|MEDIUM|SMALL\", "
    "\"type\": \"flow|line|bar|pie|gauge|scatter|radar|matrix|matrixRain|"
    "starfield|progressBars|statCounter|comparison|area|geometric\", "
    "\"title\": \"SHORT UPPERCASE TITLE\", "
    "\"data\": [<numbers>], \"labels\": [\"...\"], \"steps\": [\"...\"], "
    "\"value\": <0..1>, \"label\": \"...\", \"axes\": [\"...\"], "
    "\"values\": [<0..1>], \"n\": <int>, \"lines\": [\"...\"], "
    "\"bars\": [{\"label\":\"...\",\"value\":<0-100>}], "
    "\"prefix\": \"\", \"suffix\": \"%\", "
    "\"seriesA\": [<numbers>], \"seriesB\": [<numbers>], "
    "\"labelA\": \"\", \"labelB\": \"\"}]}\n"
    "No markdown, no extra text."
)


def _llm_json(messages: list[dict], max_tokens: int = 2000) -> dict:
    raw = cp._llm_chat(messages, max_tokens=max_tokens, temp=0.7)
    raw = raw.strip()
    if raw.startswith("```"):
        raw = re.sub(r"^```[a-zA-Z]*\s*", "", raw)
        raw = re.sub(r"\s*```$", "", raw)
    m = re.search(r"\{.*\}", raw, re.DOTALL)
    if not m:
        return {}
    cand = re.sub(r",\s*([}\]])", r"\1", m.group(0))
    try:
        return json.loads(cand)
    except Exception:
        # truncation repair
        pos = cand.rfind(",")
        while pos > 0:
            prefix = cand[:pos]
            for closer in ("", "}"):
                try:
                    return json.loads(prefix + closer)
                except Exception:
                    continue
            pos = cand.rfind(",", 0, pos - 1)
        return {}


# ---------------------------------------------------------------------------
# LAYOUT CATALOG — every video randomly picks ONE layout (max 8 panels +
# the terminal window). Each layout is a 2-column stack template; each
# column is a list of size slots:
#   "L" = LARGE  (full column width, spans 2 grid rows)
#   "M" = MEDIUM (full column width, spans 1 grid row)
#   "S" = SMALL  (half column width, 1 grid row — must come in PAIRS so
#                 the two half-width panels share one row)
# Both columns must consume the SAME total row count (guaranteed fit).
# ---------------------------------------------------------------------------
LAYOUT_CATALOG = [
    {"name": "twin",          "cols": [["L"], ["L"]]},                                  # 2 panels
    {"name": "quad-large",    "cols": [["L", "L"], ["L", "L"]]},                        # 4 panels (all large)
    {"name": "quad-med",      "cols": [["M", "M"], ["M", "M"]]},                        # 4 panels (all medium)
    {"name": "six-2L4M",      "cols": [["L", "M", "M"], ["L", "M", "M"]]},              # 6 panels (2L + 4M)
    {"name": "six-2L2M4S",    "cols": [["L", "M", "S", "S"], ["L", "M", "S", "S"]]},    # 8 panels (2L + 2M + 4S)
    {"name": "eight-2L6M",    "cols": [["L", "M", "M", "M"], ["L", "M", "M", "M"]]},    # 8 panels (2L + 6M)
    {"name": "eight-8M",      "cols": [["M", "M", "M", "M"], ["M", "M", "M", "M"]]},    # 8 panels (all medium)
    {"name": "eight-4L4M",    "cols": [["L", "M", "L", "M"], ["L", "M", "L", "M"]]},    # 8 panels (4L + 4M)
    {"name": "eight-4L4S",    "cols": [["L", "L", "S", "S"], ["L", "L", "S", "S"]]},    # 8 panels (4L + 4S)
    {"name": "eight-4M4S",    "cols": [["M", "M", "S", "S"], ["M", "M", "S", "S"]]},    # 8 panels (4M + 4S)
]


def _design_charts(fw: dict, n_paras: int, layout_override: str | None = None) -> tuple:
    """Randomly design chart panels + terminal side for this video.

    Returns (terminal_side, panels): terminal_side is 'left'|'right',
    panels is a list of dicts with 'size' (LARGE|MEDIUM|SMALL) + 'type',
    one panel per layout slot (SMALL slots emit two half-width panels).
    RANDOMIZED per video (not LLM-picked) so every episode looks different.
    layout_override forces a specific catalog layout by name (test tooling).
    """
    # panel design pool by size category (green-on-black terminal aesthetic)
    pool = {
        "LARGE": [
            {"type": "flow", "title": "PROTOCOL SEQUENCE",
             "steps": ["INITIALIZE", "SCAN", "LOAD", "INSTALL", "VERIFY", "COMPLETE"]},
            {"type": "line", "title": "SIGNAL INTEGRITY",
             "data": [20, 35, 30, 55, 48, 70, 66, 85, 92],
             "labels": ["t1", "t2", "t3", "t4", "t5", "t6", "t7", "t8", "t9"]},
            {"type": "comparison", "title": "OLD VS NEW BELIEF",
             "seriesA": [20, 30, 25, 45, 40, 60, 55, 75, 70, 90],
             "seriesB": [80, 70, 75, 55, 60, 40, 45, 25, 30, 10],
             "labelA": "NEW", "labelB": "OLD"},
            {"type": "area", "title": "NEURAL ACTIVITY",
             "data": [10, 25, 18, 40, 35, 60, 55, 80, 70, 95]},
            {"type": "matrixRain", "title": "CODE STREAM", "density": 1},
            {"type": "starfield", "title": "QUANTUM FIELD", "total": 60},
            {"type": "bar", "title": "SYSTEM LOAD",
             "data": [40, 65, 30, 80, 55, 70, 45, 90],
             "labels": ["C1", "C2", "C3", "C4", "C5", "C6", "C7", "C8"]},
            {"type": "geometric", "title": "SIGNAL GEOMETRY"},
        ],
        "MEDIUM": [
            {"type": "gauge", "title": "INSTALL PROGRESS",
             "value": 0.72, "label": "SKILL PACKAGE"},
            {"type": "pie", "title": "SUBCONSCIOUS ALLOCATION",
             "data": [40, 25, 20, 15],
             "labels": ["BELIEF", "HABIT", "FOCUS", "CALM"]},
            {"type": "radar", "title": "SKILL MATRIX",
             "axes": ["CONFIDENCE", "FOCUS", "CALM", "DRIVE", "EASE"],
             "values": [0.85, 0.7, 0.9, 0.65, 0.8]},
            {"type": "scatter", "title": "QUANTUM STATE FIELD",
             "n": 45, "seed": 7},
            {"type": "progressBars", "title": "INSTALL COMPONENTS",
             "bars": [{"label": "CONFIDENCE", "value": 88},
                      {"label": "FOCUS", "value": 75},
                      {"label": "CALM", "value": 92},
                      {"label": "DRIVE", "value": 64}]},
            {"type": "wealthCounter", "title": "WEALTH SIGNAL",
             "value": 1000000000, "prefix": "$", "suffix": ""},
            {"type": "line", "title": "FREQUENCY TRACK",
             "data": [30, 45, 40, 60, 55, 75, 70, 88, 82, 95],
             "labels": ["t1", "t2", "t3", "t4", "t5", "t6", "t7", "t8", "t9", "t10"]},
            {"type": "area", "title": "MOMENTUM",
             "data": [5, 15, 12, 25, 22, 35, 30, 45, 40, 55]},
        ],
        "SMALL": [
            {"type": "statCounter", "title": "CONFIDENCE",
             "value": 99, "prefix": "", "suffix": "%"},
            {"type": "statCounter", "title": "FOCUS LOCK",
             "value": 88, "prefix": "", "suffix": "%"},
            {"type": "gauge", "title": "CALM", "value": 0.8, "label": ""},
            {"type": "progressBars", "title": "CORE",
             "bars": [{"label": "CORE", "value": 92}]},
            {"type": "geometric", "title": "PATTERN"},
            {"type": "matrix", "title": "HEX",
             "lines": ["0x7F3A", "0x9B21", "0x00FF", "0xA11C", "0xC0DE"]},
            {"type": "scatter", "title": "PARTICLES", "n": 20, "seed": 3},
            {"type": "bar", "title": "LOAD",
             "data": [30, 60, 45, 80], "labels": ["1", "2", "3", "4"]},
        ],
    }

    terminal_side = random.choice(["left", "right"])

    # pick the layout (random, or forced for testing)
    if layout_override is not None:
        layout = next((l for l in LAYOUT_CATALOG if l["name"] == layout_override), None)
        if layout is None:
            raise ValueError(f"unknown layout: {layout_override}")
    else:
        layout = random.choice(LAYOUT_CATALOG)

    panels = []
    size_key = {"L": "LARGE", "M": "MEDIUM", "S": "SMALL"}
    # ONE shared shuffled pool across both columns -> no design repeats
    avail = {k: [dict(c) for c in v] for k, v in pool.items()}
    for k in avail:
        random.shuffle(avail[k])
    for col_slots in layout["cols"]:
        i = 0
        while i < len(col_slots):
            size = size_key[col_slots[i]]
            if size == "SMALL":
                # SMALL always comes in pairs -> two half-width panels
                s1 = avail["SMALL"].pop() if avail["SMALL"] else dict(random.choice(pool["SMALL"]))
                s1["size"] = "SMALL"
                s2 = avail["SMALL"].pop() if avail["SMALL"] else dict(random.choice(pool["SMALL"]))
                s2["size"] = "SMALL"
                panels.append(s1)
                panels.append(s2)
                i += 2
            else:
                c = avail[size].pop() if avail[size] else dict(random.choice(pool[size]))
                c["size"] = size
                panels.append(c)
                i += 1

    # tag each panel with its column + row index so the layout engine can
    # place them without re-walking size categories (SMALL pairs share a row)
    col_ctx = []
    for ci, col_slots in enumerate(layout["cols"]):
        row = 0
        i = 0
        while i < len(col_slots):
            size = size_key[col_slots[i]]
            if size == "SMALL":
                col_ctx.append({"col": ci, "row": row, "sub": 0})
                col_ctx.append({"col": ci, "row": row, "sub": 1})
                row += 1
                i += 2
            else:
                col_ctx.append({"col": ci, "row": row, "sub": 0})
                row += 2 if size == "LARGE" else 1
                i += 1
    for p, ctx in zip(panels, col_ctx):
        p["_col"] = ctx["col"]
        p["_row"] = ctx["row"]
        p["_sub"] = ctx["sub"]

    # WEALTH SIGNAL is the anchor panel of wealth/brain-hack videos:
    # always include exactly one, replacing a random slot (any size).
    if not any(p.get("type") == "wealthCounter" for p in panels):
        idx = random.randrange(len(panels))
        # keep the replaced panel's slot tags so the layout still fits
        ctx = {k: panels[idx][k] for k in ("_col", "_row", "_sub")}
        size = panels[idx]["size"]
        panels[idx] = {
            "type": "wealthCounter", "title": "WEALTH SIGNAL",
            "value": 1000000000, "prefix": "$", "suffix": "", "size": size,
            **ctx,
        }
    return terminal_side, panels


# --- layout engine: place panels by size category into the chart area ---
# Chart area = the side opposite the terminal (the screen minus the 780px
# terminal column). GUARANTEED-FIT template: 2 columns x 12 rows.
#   LARGE  = 1 col x 2 rows (tall, 540w x 2*rowH)
#   MEDIUM = 1 col x 1 row  (540w x rowH)
#   SMALL  = half col x 1 row (270w x rowH, 2 per row)
# With 4 LARGE + 4 MEDIUM + 4 SMALL:
#   LARGE x4  -> rows 1-8  (2 per column, 2 rows each)
#   MEDIUM x4 -> rows 9-10 (1 per column per row)
#   SMALL x4  -> row 11    (2 per column, 4 total)
# Total = 11 rows of 12 -> ALWAYS fits, never overflows, never overlaps.
def _layout_panels(terminal_side: str, panels: list,
                   screen_w: int = 1920, screen_h: int = 1080,
                   margin: int = 12) -> list:
    """Assign x/y/w/h to each panel from its _col/_row/_sub tags.

    Chart area = the side opposite the terminal (the screen minus the 780px
    terminal column). Two columns. Each panel's row-span (L=2, M=1, S=1)
    comes from its size, and its y is computed from the running row count
    per column (the same way the manifest tags were assigned), so the
    layout always fills the chart area exactly — no overflow, no overlap.
    """
    term_w = 780
    term_margin = 24
    if terminal_side == "left":
        chart_x0 = term_margin + term_w + margin
        chart_x1 = screen_w - margin
    else:
        chart_x0 = margin
        chart_x1 = screen_w - term_margin - term_w - margin
    chart_w = chart_x1 - chart_x0
    top = 24
    bottom = screen_h - 24
    chart_h = bottom - top
    gap = 12

    col_w = (chart_w - gap) / 2          # 2 columns
    col_x = [chart_x0, chart_x0 + col_w + gap]

    # per-column total rows = max row count of the two columns (they are
    # designed equal, but guard anyway)
    total_rows = 0
    for p in panels:
        rows = (p["_row"] + (2 if p["size"] == "LARGE" else 1))
        total_rows = max(total_rows, rows)
    row_h = (chart_h - (total_rows - 1) * gap) / total_rows

    placed = []
    for p in panels:
        col = p["_col"]
        row = p["_row"]
        sub = p.get("_sub", 0)
        if p["size"] == "LARGE":
            w = col_w
            h = row_h * 2 + gap
        elif p["size"] == "SMALL":
            w = (col_w - gap) / 2
            h = row_h
        else:
            w = col_w
            h = row_h
        x = col_x[col] + (sub * (w + gap) if sub else 0)
        y = top + row * (row_h + gap)
        placed.append({**p, "x": round(x), "y": round(y),
                       "w": round(w), "h": round(h)})
    return placed


# ---------------------------------------------------------------------------
# manifest build
# ---------------------------------------------------------------------------
def _split_sentences(text: str) -> list:
    """Split text into sentences at . ! ? boundaries, keeping punctuation.
    Returns the EXACT sentence strings (used verbatim as terminal lines)."""
    if not text:
        return []
    parts = re.findall(r"[^.!?]+[.!?]*", text)
    out = [p.strip() for p in parts if p.strip()]
    # if nothing matched (no punctuation), return the whole text
    return out if out else [text.strip()]


def _chunk_long_sentences(sentences: list, max_words: int = 8) -> list:
    """Split any sentence longer than max_words into shorter chunks."""
    out = []
    for sent in sentences:
        words = sent.split()
        if len(words) <= max_words:
            out.append(sent)
            continue
        for i in range(0, len(words), max_words):
            out.append(" ".join(words[i:i + max_words]))
    return out


def _format_terminal_line(text: str) -> str:
    """Format a sentence for clean terminal display.

    Title-case the first letter and ensure a sentence-ending punctuation.
    Does NOT truncate — the caller (_chunk_long_sentences) already caps each
    chunk to <= max_words words, so the word count here must match the
    whisper word timings exactly (truncation would break word-by-word
    reveal sync).
    """
    text = (text or "").strip()
    if not text:
        return ""
    text = re.sub(r"\s+", " ", text)
    text = text[0].upper() + text[1:]
    if text[-1] not in ".!?":
        text += "."
    return text


def _load_episode_counter() -> int:
    """Load starting episode number from .episode_counter file."""
    try:
        val = int(EPISODE_COUNTER_FILE.read_text().strip())
        return val
    except Exception:
        return 0


def _save_episode_counter(ep_num: int) -> None:
    """Persist the starting episode number so next run continues."""
    EPISODE_COUNTER_FILE.write_text(str(int(ep_num)))


# Path to the episode counter file (next to this script)
EPISODE_COUNTER_FILE = Path(__file__).resolve().parent / ".episode_counter"


def build_terminal_manifest(fw: dict, voice_wav: str, out_path: str,
                            width: int = 2560, height: int = 1440,
                            fps: int = 24, theme: str | None = None,
                            episode_override: int | None = None) -> dict:
    """Build the Remotion terminal manifest.

    theme: terminal color theme name (see terminal_themes.ts). If None,
    prompts interactively with live hex previews (see
    terminal_theme_selector.py). Pass a name to skip the prompt.

    episode_override: explicit starting episode number (for UX prompt path).
    Falls back to fw['episode_num'], then auto-increment.
    """
    slug = fw.get("slug", "untitled")
    ep_num = episode_override or fw.get("episode_num")
    if ep_num is not None:
        paras_dir = cp._episode_dir(ep_num) / "paragraphs"
        ep_dir = cp._ep_tts_dir(ep_num)
    else:
        ep_num = _load_episode_counter() or _next_ep_num(fw)
        fw["episode_num"] = ep_num
        paras_dir = PROJECT_DIR / "ideas" / slug / "paragraphs"
        ep_dir = PROJECT_DIR / "tts_temp" / slug

    # actual voice track duration (caps line windows)
    voice_dur = float(cp._get_audio_duration(voice_wav) or 0.0)

    para_files = sorted(paras_dir.glob("p*.txt"),
                        key=lambda p: int(re.search(r"\d+", p.stem).group()))
    line_texts = []
    for p in para_files:
        line_texts.extend(_chunk_long_sentences(_split_sentences(p.read_text(encoding="utf-8").strip()), 8))
    if not line_texts:
        line_texts = ["..."]

    # Use the actual sentence clips first (p####_##.wav), then legacy clips.
    wavs = sorted(ep_dir.glob("p*_*.wav"),
                  key=lambda p: tuple(int(x) for x in re.findall(r"\d+", p.stem)))
    wavs += sorted([p for p in ep_dir.glob("p*.wav") if "_" not in p.stem],
                   key=lambda p: tuple(int(x) for x in re.findall(r"\d+", p.stem)))
    clip_durs = [float(cp._get_audio_duration(str(w)) or 2.0) for w in wavs]
    if not clip_durs:
        clip_durs = [max(voice_dur / max(len(line_texts), 1), 1.5)] * len(line_texts)

    print(f"[whisper] transcribing voice track ({os.path.getsize(voice_wav)//1024}KB)...")
    words = _whisper_words(voice_wav)
    print(f"[whisper] {len(words)} words")

    # Use the actual concat timeline to define every line window.  The old
    # implementation consumed a fixed number of Whisper words per line. That
    # drifts whenever PocketTTS expands numbers (e.g. "432" becomes several
    # spoken words), because those extra transcript words were assigned to the
    # following line. The audio clips are the source of truth: each line maps
    # to exactly one p####_##.wav and its measured position in concat_*.txt.
    clip_timeline = []
    concat_files = sorted((Path(voice_wav).parent).glob("concat_*.txt"),
                          key=lambda p: p.stat().st_mtime, reverse=True)
    if concat_files:
        for raw in concat_files[0].read_text(encoding="utf-8").splitlines():
            m = re.search(r"file ['\\\"](.+?)['\\\"]", raw)
            if not m:
                continue
            fp = Path(m.group(1))
            dur = float(cp._get_audio_duration(str(fp)) or 0.0)
            if dur > 0:
                clip_timeline.append((fp.name, dur))
    speech_timeline = []
    _timeline_cursor = 0.0
    for _name, _dur in clip_timeline:
        if re.match(r"p\d+_\d+\.wav$", _name):
            speech_timeline.append((_name, _timeline_cursor, _dur))
        _timeline_cursor += _dur
    lines = []
    cursor = 0.0
    timeline_i = 0
    for i, text in enumerate(line_texts):
        d = clip_durs[i] if i < len(clip_durs) else (clip_durs[-1] if clip_durs else 2.0)
        if timeline_i < len(speech_timeline):
            # Recalculate the start from the complete concat sequence,
            # including the exact generated silence files.
            start_t = speech_timeline[timeline_i][1]
            speech_d = speech_timeline[timeline_i][2]
            end_t = start_t + speech_d
            timeline_i += 1
            # Whisper words are restricted to this clip's measured window.
            actual = [w for w in words if start_t - 0.05 <= w["start"] < end_t + 0.05]
        else:
            start_t = cursor
            end_t = min(cursor + d, voice_dur) if voice_dur else cursor + d
            actual = [w for w in words if start_t <= w["start"] < end_t]
        wc = max(1, len(text.split()))
        # Map the measured spoken words onto the displayed words. This keeps
        # number-expansion words inside their own line without shifting later
        # lines. One timing is emitted per displayed word for the TS renderer.
        rel_words = []
        if actual:
            for j in range(wc):
                k = min(len(actual) - 1, round(j * (len(actual) - 1) / max(wc - 1, 1)))
                wd = actual[k]
                rel_words.append({"w": text.split()[j],
                                  "t": round(max(0.0, wd["end"] - start_t), 3)})
        formatted_display = _format_terminal_line(text)
        lines.append({
            "text": text,
            "displayText": formatted_display,
            "start": round(start_t, 2),
            "end": round(max(start_t + 0.6, end_t), 2),
            "prompt": ">>", "kind": "output", "words": rel_words,
        })
        # If the concat list was unavailable, retain the safe fallback cursor.
        if not clip_timeline:
            cursor = end_t + 0.8

    # 4) RANDOM chart layout (per-video variation) + terminal side
    print("[charts] randomizing panel layout...")
    terminal_side, chart_specs = _design_charts(fw, len(lines))
    charts = _layout_panels(terminal_side, chart_specs, width, height)
    print(f"  [charts] terminal={terminal_side}, {len(charts)} panels")

    # 4b) terminal color theme (interactive picker with live hex previews)
    from terminal_theme_selector import pick_terminal_theme
    if theme is None:
        theme = os.environ.get("CP_TERMINAL_THEME")
    theme_name = pick_terminal_theme(theme)
    print(f"  [theme] {theme_name}")

    # Persist episode number
    _save_episode_counter(ep_num)
    if ep_num is not None and "episode_num" not in fw:
        fw["episode_num"] = ep_num

    manifest = {
        "width": width,
        "height": height,
        "fps": fps,
        "audioMix": f"audio/{slug}_voice.m4a",
        "voiceOnly": f"audio/{slug}_voice.m4a",
        "terminalSide": terminal_side,
        "theme": theme_name,
        "terminal": {
            "lines": lines,
            "cursorBlink": True,
            "title": f"CONSCIOUSNESS_PROTOCOL.exe  //  EPI-{int(ep_num)}",
        },
        "charts": charts,
    }
    Path(out_path).write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"[OK] terminal manifest -> {out_path} "
          f"({len(lines)} lines, {len(charts)} charts)")
    return manifest


def _next_ep_num(fw: dict) -> int:
    """Compute next episode number from existing episodes dir."""
    highest = _load_episode_counter()
    if PROJECT_DIR.exists():
        for d in (PROJECT_DIR / "episodes").glob("ep*"):
            m = re.search(r"ep(\d+)", d.name)
            if m:
                highest = max(highest, int(m.group(1)))
    return highest + 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--idea", required=True, help="idea slug or framework path")
    ap.add_argument("--out", default="terminal_manifest.json")
    ap.add_argument("--voice", default="", help="voice track wav (default music/<slug>_voice.wav)")
    ap.add_argument("--width", type=int, default=2560)
    ap.add_argument("--height", type=int, default=1440)
    ap.add_argument("--fps", type=int, default=24)
    ap.add_argument("--theme", default=None,
                    help="terminal color theme name (skip interactive picker)")
    ap.add_argument("--episode", type=int, default=None,
                    help="episode number (starts internal counter here)")
    args = ap.parse_args()

    fw = cp._load_idea(args.idea)
    slug = fw.get("slug", "untitled")
    ep_num = fw.get("episode_num") or args.episode
    if args.voice:
        voice = args.voice
    elif ep_num is not None:
        voice = str(cp._ep_audio_dir(ep_num) / "voice.wav")
    else:
        voice = str(cp.MUSIC_DIR / f"{slug}_voice.wav")
    if not Path(voice).is_file():
        print(f"[FAIL] voice track missing: {voice}")
        return 1

    # UX: if no episode was given, ask the user now
    if ep_num is None:
        saved = _load_episode_counter()
        next_ep = _next_ep_num(fw)
        print(f"\n[EPISODE NUMBER]")
        print(f"  Saved counter: {saved} | Next available: {next_ep}")
        val = input("  Enter episode number (Enter = auto): ").strip()
        if val:
            try:
                ep_num = int(val)
            except ValueError:
                print(f"  Invalid — using auto: {next_ep}")
                ep_num = next_ep
        else:
            ep_num = next_ep

    build_terminal_manifest(fw, voice, args.out, args.width, args.height,
                            args.fps, args.theme, episode_override=ep_num)
    return 0


if __name__ == "__main__":
    sys.exit(main())
